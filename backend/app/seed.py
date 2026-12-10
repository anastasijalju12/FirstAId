"""Synthetic demo data (NOT real data from any institution).

    python -m app.seed            # refuses if the database already has data
    python -m app.seed --reset    # TRUNCATE all tables, then seed

Opening state: the database is empty on OPENING_DAY (today - HISTORY_DAYS). Everything after that is produced by a
day-by-day simulation that calls the real services (receipts, purchase orders, delivery receipts, transfers,
consumption, order requests, recommendation decisions) with back-dated timestamps. Balances are therefore exactly the
sum of stock_movements, which the script verifies at the end.

The story is built so that every feature has one clear example and the alert list stays short:
- Central Pharmacy Warehouse buys from suppliers and tops up the two ward stores (Monday and Thursday). The wards keep
  enough stock for the planning horizon, so most pairs need no action.
- Amoxicillin is delivered straight to the Emergency Department. The winter season raises demand and the last order
  was not placed: the ML service should propose a PURCHASE and raise a shortage alert.
- Ceftriaxone at the Surgery Ward is kept at a small par level: the ML service should propose a TRANSFER from central.
- Rule alerts: one expired batch (to try "Write off"), one batch expiring soon, one delayed delivery.
- History: an earlier ML purchase that was accepted and received (COMPLETED), an ML transfer that was rejected, three
  order requests (approved and received, rejected, waiting), one expired batch written off, a stock count correction,
  a partially received purchase order and deliveries in transit.

Forecasts and recommendations are not invented here: they come from the configured ML service (the real model by
default), at past cutoffs for the history and through the normal daily refresh at the end. If the ML service cannot be
reached, or ML_CLIENT=mock, the seed makes none and says so; the daily refresh (or "Refresh all recommendations")
makes them later. Demo users (and the order requests and the attribution of consumption to them) need
SEED_DEMO_ADMIN_PASSWORD and SEED_DEMO_LOCAL_PASSWORD.
"""

import argparse
import asyncio
import math
import random
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.core.context import current_user_id
from app.core.database import Base, get_sessionmaker
from app.models import (
    Alert, InventoryBalance, Location, Notification, OptimizationRun, Organization, PlanningPolicy, PurchaseOrder,
    PurchaseRequest, Recommendation, Resource, User,
)
from app.models.enums import (
    AlertStatus, ConsumptionSource, Criticality, DeliveryStatus, LeadTimeSource, LocationType, RecommendationType,
    ResourceCategory, UserRole,
)
from app.schemas.inventory import AdjustmentCreate, ConsumptionCreate, ReceiptCreate, TransferCreate
from app.schemas.procurement import DeliveryReceive, DeliveryUpdate
from app.schemas.recommendations import OptimizeRequest, RecommendationDecision
from app.schemas.requests import PurchaseRequestApprove, PurchaseRequestCreate, PurchaseRequestReject
from app.schemas.resources import EquipmentDetails, MedicineDetails, ResourceCreate
from app.schemas.suppliers import OfferCreate, SupplierCreate
from app.services import (
    alert_service,
    inventory_service,
    procurement_service,
    recommendation_service,
    request_service,
    resource_service,
)

HISTORY_DAYS = 210  # at least 180 completed days per pair, so the ML calibration has enough windows
RNG = random.Random(20261210)


@dataclass
class ItemSpec:
    code: str
    name: str
    unit: str
    category: ResourceCategory
    details: dict
    ward_rates: dict[str, float]  # average daily consumption per ward key
    offers: list[tuple[str, str, int, int]]  # (supplier key, unit price, lead days, MOQ)
    seasonal: bool = False  # winter respiratory season: demand rises over the last six weeks
    via_central: bool = True  # False: the supplier delivers straight to the ward (no central stock)


SUPPLIERS = {
    "alpha": SupplierCreate(name="Alpha Med Supply (synthetic)", tax_id="900000001", email="orders@alpha.example",
                            phone="+381 11 000 0001", address="1 Example Street, Belgrade"),
    "beta": SupplierCreate(name="Beta Pharm Distribution (synthetic)", tax_id="900000002",
                           email="sales@beta.example", phone="+381 21 000 0002", address="2 Example Road, Novi Sad"),
    "gamma": SupplierCreate(name="Gamma Medical Devices (synthetic)", tax_id="900000003",
                            email="info@gamma.example", phone="+381 18 000 0003", address="3 Example Avenue, Nis"),
}

M, E = ResourceCategory.MEDICINE, ResourceCategory.MEDICAL_EQUIPMENT
# Alpha: faster and dearer. Beta: cheaper and slower. Gamma: devices.
ITEMS = [
    ItemSpec("MED-PARA-500", "Paracetamol 500 mg tablets", "packages", M,
             dict(active_ingredient="Paracetamol", strength="500 mg", pharmaceutical_form="Tablet", atc_code="N02BE01"),
             {"er": 9, "sur": 5}, [("alpha", "120.00", 3, 10), ("beta", "110.00", 7, 20)], seasonal=True),
    ItemSpec("MED-IBU-400", "Ibuprofen 400 mg tablets", "packages", M,
             dict(active_ingredient="Ibuprofen", strength="400 mg", pharmaceutical_form="Tablet", atc_code="M01AE01"),
             {"er": 6, "sur": 3}, [("alpha", "185.00", 3, 10), ("beta", "172.50", 6, 20)]),
    ItemSpec("MED-AMOX-500", "Amoxicillin 500 mg capsules", "packages", M,
             dict(active_ingredient="Amoxicillin", strength="500 mg", pharmaceutical_form="Capsule", atc_code="J01CA04"),
             {"er": 6}, [("beta", "310.00", 5, 10)], seasonal=True, via_central=False),
    ItemSpec("MED-CEF-1G", "Ceftriaxone 1 g powder for injection", "vials", M,
             dict(active_ingredient="Ceftriaxone", strength="1 g", pharmaceutical_form="Powder for injection",
                  atc_code="J01DD04"),
             {"er": 3, "sur": 6}, [("alpha", "420.00", 4, 20), ("beta", "395.00", 8, 50)]),
    ItemSpec("MED-NACL-500", "Sodium chloride 0.9% 500 ml infusion", "bottles", M,
             dict(active_ingredient="Sodium chloride", strength="0.9%", pharmaceutical_form="Solution for infusion",
                  atc_code="B05BB01"),
             {"er": 14, "sur": 10}, [("alpha", "95.00", 2, 50), ("beta", "89.00", 5, 100)]),
    ItemSpec("MED-ENOX-40", "Enoxaparin 40 mg pre-filled syringes", "syringes", M,
             dict(active_ingredient="Enoxaparin sodium", strength="40 mg/0.4 ml",
                  pharmaceutical_form="Solution for injection", atc_code="B01AB05"),
             {"sur": 5}, [("beta", "640.00", 6, 10)]),
    ItemSpec("MED-SALB-100", "Salbutamol 100 mcg inhaler", "inhalers", M,
             dict(active_ingredient="Salbutamol", strength="100 mcg/dose", pharmaceutical_form="Pressurised inhalation",
                  atc_code="R03AC02"),
             {"er": 3, "sur": 1}, [("alpha", "540.00", 4, 10), ("beta", "505.00", 7, 20)], seasonal=True),
    ItemSpec("EQ-PULSOX", "Fingertip pulse oximeter", "pieces", E,
             dict(manufacturer="Example Devices Ltd. (synthetic)", model="PO-100", capacity=None),
             {"er": 0.3, "sur": 0.15}, [("gamma", "2400.00", 10, 5), ("alpha", "2650.00", 4, 1)]),
    ItemSpec("EQ-INFPUMP", "Volumetric infusion pump", "pieces", E,
             dict(manufacturer="Example Devices Ltd. (synthetic)", model="IP-200", capacity="1-999 ml/h"),
             {"sur": 0.03}, [("gamma", "185000.00", 21, 1)]),
    ItemSpec("EQ-BPCUFF", "Blood pressure cuff, adult", "pieces", E,
             dict(manufacturer="Example Devices Ltd. (synthetic)", model="BP-ADULT", capacity=None),
             {"er": 0.2, "sur": 0.1}, [("gamma", "1800.00", 7, 5)]),
]
SPEC = {s.code: s for s in ITEMS}

# Synthetic planning policies for every medicine (resource defaults, one location override), stored with
# is_synthetic=True so they are never mistaken for an institution's policy. Equipment is not planned by the ML service.
# (criticality, minimum_required_stock, coverage_days, lead_time_days)
POLICIES = {
    "MED-PARA-500": (Criticality.MEDIUM, 20, 14, 3),
    "MED-IBU-400": (Criticality.LOW, 10, 14, 3),
    "MED-AMOX-500": (Criticality.HIGH, 15, 14, 5),
    "MED-CEF-1G": (Criticality.HIGH, 15, 14, 4),
    "MED-NACL-500": (Criticality.CRITICAL, 40, 14, 2),
    "MED-ENOX-40": (Criticality.HIGH, 10, 14, 6),
    "MED-SALB-100": (Criticality.MEDIUM, 5, 14, 4),
}
# (code, location key) -> overridden minimum_required_stock
POLICY_OVERRIDES = {("MED-NACL-500", "er"): 80}

# Ward par levels in days of current demand: top up (Mon/Thu, from central) below REORDER, up to TARGET. Above the
# 30-day planning horizon plus safety stock, so these pairs need no action.
WARD_REORDER_DAYS, WARD_TARGET_DAYS = 45, 55
# Ceftriaxone at the Surgery Ward keeps only a small stock: the ML service proposes a transfer from central.
SMALL_PAR = {("MED-CEF-1G", "sur"): (5, 12)}
CENTRAL_REORDER_DAYS, CENTRAL_ORDER_DAYS = 45, 60
WEEKEND_FACTOR, WEEKDAY_FACTOR = 0.7, 1.1


def _at(d: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(d, time(hour, minute), tzinfo=timezone.utc)


def reset(db: Session) -> None:
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    db.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    db.commit()


@contextmanager
def as_user(user_id: int | None):
    """Record what follows as done by this user (attribution of movements, requests and decisions)."""
    token = current_user_id.set(user_id)
    try:
        yield
    finally:
        current_user_id.reset(token)


@dataclass
class _Actor:
    id: int
    location_id: int | None
    is_admin: bool


@dataclass
class Simulation:
    db: Session
    today: date
    ml: object | None = None  # the ML client, when the configured service is real and reachable
    batch_seq: int = 0
    resources: dict[str, Resource] = field(default_factory=dict)
    suppliers: dict[str, int] = field(default_factory=dict)
    loc: dict[str, Location] = field(default_factory=dict)
    users: dict[str, int] = field(default_factory=dict)  # "admin", "er", "sur" -> user id
    pending: list[tuple[int, date, str, str | None]] = field(default_factory=list)  # (delivery, arrival, code, receiver)
    frozen: dict[tuple[str, str], date] = field(default_factory=dict)  # (code, place) -> no routine supply until
    log: list[str] = field(default_factory=list)

    @property
    def opening_day(self) -> date:
        return self.today - timedelta(days=HISTORY_DAYS)

    def day_of(self, offset: int) -> date:
        """offset days before today (offset > 0)."""
        return self.today - timedelta(days=offset)

    # ------------------------------------------------------------------ setup
    def setup(self) -> None:
        db = self.db
        org = Organization(name="Demo Health Center (synthetic data)", organization_type="HOSPITAL",
                           address="Demo address, not a real institution")
        db.add(org)
        db.flush()
        for key, name, ltype in (
            ("central", "Central Pharmacy Warehouse", LocationType.CENTRAL_WAREHOUSE),
            ("er", "Emergency Department Store", LocationType.WARD),
            ("sur", "Surgery Ward Store", LocationType.WARD),
        ):
            loc = Location(organization_id=org.id, name=name, location_type=ltype, address="Demo campus")
            db.add(loc)
            self.loc[key] = loc
        db.commit()
        for key, data in SUPPLIERS.items():
            self.suppliers[key] = procurement_service.create_supplier(db, data).id
        for spec in ITEMS:
            details = (
                {"medicine": MedicineDetails(**spec.details)}
                if spec.category == M
                else {"medical_equipment": EquipmentDetails(**spec.details)}
            )
            res = resource_service.create_resource(
                db,
                ResourceCreate(name=spec.name, code=spec.code, category=spec.category, unit=spec.unit,
                               description="Synthetic demo item", **details),
            )
            self.resources[spec.code] = res
            for sup, price, lead, moq in spec.offers:
                procurement_service.create_offer(
                    db,
                    OfferCreate(supplier_id=self.suppliers[sup], resource_id=res.id, unit_price=Decimal(price),
                                available_quantity=None if spec.category == E else 5000, lead_time_days=lead,
                                minimum_order_quantity=moq),
                )
        for code, (crit, min_stock, coverage, lead) in POLICIES.items():
            db.add(PlanningPolicy(
                resource_id=self.resources[code].id, criticality=crit, minimum_required_stock=min_stock,
                coverage_days=coverage, lead_time_days=lead, lead_time_source=LeadTimeSource.INSTITUTION,
                is_synthetic=True, note="Synthetic demo policy",
            ))
        for (code, loc_key), min_stock in POLICY_OVERRIDES.items():
            db.add(PlanningPolicy(resource_id=self.resources[code].id, location_id=self.loc[loc_key].id,
                                  minimum_required_stock=min_stock, is_synthetic=True,
                                  note="Synthetic demo override"))
        db.commit()

        from app.cli import DEMO_ADMIN_EMAIL, create_demo_users

        create_demo_users()  # only when SEED_DEMO_*_PASSWORD are set; otherwise prints how to create users
        db.expire_all()
        admin = db.scalar(select(User.id).where(User.email == DEMO_ADMIN_EMAIL))
        if admin:
            self.users["admin"] = admin
        for key in ("er", "sur"):
            uid = db.scalar(select(User.id).where(User.location_id == self.loc[key].id,
                                                  User.role == UserRole.LOCAL_USER).order_by(User.id))
            if uid:
                self.users[key] = uid
        for u in db.scalars(select(User)).all():  # the accounts exist since the start of the demo history
            u.created_at = _at(self.opening_day, 6)
        db.commit()

    # ------------------------------------------------------------------ helpers
    def user(self, key: str) -> int | None:
        return self.users.get(key)

    def _batch(self, spec: ItemSpec, received: date, min_days: int = 300, max_days: int = 900):
        if spec.category != M:
            return None, None
        self.batch_seq += 1
        return f"{spec.code[4:8]}-{received:%y%m}-{self.batch_seq:04d}", received + timedelta(
            days=RNG.randint(min_days, max_days))

    def _supplier(self, spec: ItemSpec, key: str | None = None):
        sup, price, lead, moq = (next(o for o in spec.offers if o[0] == key) if key
                                 else min(spec.offers, key=lambda o: Decimal(o[1])))
        return self.suppliers[sup], Decimal(price), lead, moq

    def _usable(self, code: str, place: str, d: date) -> int:
        return inventory_service.usable_available_by_location(self.db, self.resources[code].id, d).get(
            self.loc[place].id, 0)

    def _incoming(self, code: str, place: str) -> int:
        return sum(dl.quantity for dl in procurement_service.open_deliveries_for(
            self.db, self.resources[code].id, self.loc[place].id))

    def season(self, spec: ItemSpec, d: date) -> float:
        days_ago = (self.today - d).days
        if spec.seasonal and days_ago <= 42:  # winter: up by half over three weeks, then stays there
            return 1.0 + 0.5 * min(1.0, (42 - days_ago) / 21)
        return 1.0

    def rate(self, spec: ItemSpec, place: str, d: date) -> float:
        r = spec.ward_rates.get(place, 0) * self.season(spec, d)
        if spec.code == "MED-NACL-500" and place == "er" and 54 <= (self.today - d).days <= 58:
            r *= 2.5  # a multi-casualty traffic accident brought a week of high infusion use (synthetic)
        return r

    def expected_use(self, spec: ItemSpec, place: str, first: date, last: date) -> float:
        total, d = 0.0, first
        while d <= last:
            total += self.rate(spec, place, d) * (WEEKDAY_FACTOR if d.weekday() < 5 else WEEKEND_FACTOR)
            d += timedelta(days=1)
        return total

    def order(self, spec: ItemSpec, place: str, qty: int, d: date, *, supplier: str | None = None,
              note: str = "Routine replenishment order (synthetic)", delay: int = 0) -> int:
        supplier_id, price, lead, moq = self._supplier(spec, supplier)
        with as_user(self.user("admin")):
            po = procurement_service._create_purchase_order(  # noqa: SLF001 - back-dated on purpose
                self.db, supplier_id=supplier_id,
                items=[{"resource_id": self.resources[spec.code].id, "destination_location_id": self.loc[place].id,
                        "quantity": max(qty, moq), "unit_price": price, "expected_date": d + timedelta(days=lead)}],
                note=note, ordered_at=_at(d, 15),
            )
        self.db.commit()
        delivery = po.items[0].deliveries[0]
        self.pending.append((delivery.id, d + timedelta(days=lead + delay), spec.code, None if place == "central"
                             else place))
        return po.id

    def _backdate_new(self, model, after_id: int, when: datetime, *fields_: str) -> None:
        values = {f: when for f in fields_}
        self.db.execute(update(model).where(model.id > after_id).values(**values))

    def _max_id(self, model) -> int:
        return self.db.scalar(select(model.id).order_by(model.id.desc()).limit(1)) or 0

    # ------------------------------------------------------------------ opening state (day 0)
    def opening(self) -> None:
        d = self.opening_day
        with as_user(self.user("admin")):
            for spec in ITEMS:
                _, price, _, _ = self._supplier(spec)
                places = list(spec.ward_rates)
                qty_for = {p: max(2, math.ceil(spec.ward_rates[p] * (WARD_TARGET_DAYS if spec.via_central else 30)))
                           for p in places}
                if spec.via_central:
                    qty_for["central"] = max(2, math.ceil(sum(spec.ward_rates.values()) * CENTRAL_ORDER_DAYS))
                for place, qty in qty_for.items():
                    small = SMALL_PAR.get((spec.code, place))
                    if small:
                        qty = math.ceil(spec.ward_rates[place] * small[1])
                    bn, exp = self._batch(spec, d)
                    inventory_service.receive(
                        self.db,
                        ReceiptCreate(resource_id=self.resources[spec.code].id, location_id=self.loc[place].id,
                                      quantity=qty, batch_number=bn, expiry_date=exp, unit_cost=price,
                                      note="Opening stock (synthetic)"),
                        occurred_at=_at(d, 7),
                    )

    # ------------------------------------------------------------------ one simulated day
    def day(self, d: date) -> None:
        db = self.db
        self.story(d)

        # 1. deliveries arriving today
        for delivery_id, arrival, code, receiver in list(self.pending):
            if arrival == d:
                bn, exp = self._batch(SPEC[code], d)
                with as_user(self.user(receiver or "admin")):
                    procurement_service.receive_delivery(
                        db, delivery_id, DeliveryReceive(batch_number=bn, expiry_date=exp), occurred_at=_at(d, 8))
                self.pending.remove((delivery_id, arrival, code, receiver))

        # 2. ward top-up from central (Mon/Thu)
        if d.weekday() in (0, 3):
            with as_user(self.user("admin")):
                for spec in ITEMS:
                    if not spec.via_central:
                        continue
                    for ward in spec.ward_rates:
                        if self.frozen.get((spec.code, ward), date.min) >= d:
                            continue
                        reorder, target = SMALL_PAR.get((spec.code, ward), (WARD_REORDER_DAYS, WARD_TARGET_DAYS))
                        rate = self.rate(spec, ward, d)
                        have = self._usable(spec.code, ward, d)
                        if have < max(1, rate * reorder):
                            qty = min(math.ceil(rate * target) - have, self._usable(spec.code, "central", d))
                            if qty > 0:
                                inventory_service.transfer(
                                    db,
                                    TransferCreate(resource_id=self.resources[spec.code].id,
                                                   from_location_id=self.loc["central"].id,
                                                   to_location_id=self.loc[ward].id, quantity=qty,
                                                   note="Routine ward top-up (synthetic)"),
                                    occurred_at=_at(d, 9),
                                )

        # 3. consumption at the wards, recorded by each ward's user
        for spec in ITEMS:
            weekday = WEEKDAY_FACTOR if d.weekday() < 5 else WEEKEND_FACTOR
            for ward in spec.ward_rates:
                expected = self.rate(spec, ward, d) * weekday
                if expected < 1:
                    demand = 1 if RNG.random() < expected else 0
                else:
                    demand = max(0, round(expected * RNG.uniform(0.75, 1.25)))
                qty = min(demand, self._usable(spec.code, ward, d))
                if qty > 0:
                    with as_user(self.user(ward)):
                        inventory_service.consume(
                            db,
                            ConsumptionCreate(resource_id=self.resources[spec.code].id,
                                              location_id=self.loc[ward].id, quantity=qty, consumption_date=d,
                                              note="Synthetic consumption"),
                            occurred_at=_at(d, 12),
                            source=ConsumptionSource.SYNTHETIC_SEED,
                        )

        # 4. routine purchasing: central for what it supplies, the ward for direct deliveries
        late_ok = (self.today - d).days > 12  # no late deliveries near the end (they would look delayed today)
        for spec in ITEMS:
            places = ["central"] if spec.via_central else list(spec.ward_rates)
            for place in places:
                if self.frozen.get((spec.code, place), date.min) >= d:
                    continue
                rate = (sum(self.rate(spec, w, d) for w in spec.ward_rates) if place == "central"
                        else self.rate(spec, place, d))
                reorder, size = ((CENTRAL_REORDER_DAYS, CENTRAL_ORDER_DAYS) if place == "central" else (20, 30))
                if self._usable(spec.code, place, d) + self._incoming(spec.code, place) < rate * reorder:
                    self.order(spec, place, math.ceil(rate * size), d,
                               delay=RNG.choice([0, 0, 0, 1, 2]) if late_ok else 0)

    # ------------------------------------------------------------------ scripted events
    def story(self, d: date) -> None:
        """Events on particular days (offsets before today)."""
        days_ago = (self.today - d).days
        handler = getattr(self, f"_day_minus_{days_ago}", None)
        if handler is not None:
            handler(d)

    def _engineer(self, code: str, place: str, d: date, end: date, end_days: float, note: str) -> None:
        """Deliver now (direct purchase for a ward, transfer from central otherwise) what the place will use until
        `end` plus `end_days` of the demand at `end`, and stop routine supply until then. Demand is random, so this
        lands near, not exactly on, the target."""
        spec = SPEC[code]
        need = self.expected_use(spec, place, d, end) + end_days * self.rate(spec, place, end)
        qty = math.ceil(need) - self._usable(code, place, d) - self._incoming(code, place)
        self.frozen[(code, place)] = end
        if qty <= 0:
            return
        bn, exp = self._batch(spec, d)
        supplier_id, price, _, _ = self._supplier(spec)
        with as_user(self.user("admin")):
            inventory_service.receive(
                self.db,
                ReceiptCreate(resource_id=self.resources[code].id, location_id=self.loc[place].id, quantity=qty,
                              batch_number=bn, expiry_date=exp, unit_cost=price, supplier_id=supplier_id,
                              note=note),
                occurred_at=_at(d, 8),
            )

    def _day_minus_75(self, d: date) -> None:
        # A short-dated Ceftriaxone lot for the ER: part of it expires before it can be used (written off later).
        with as_user(self.user("admin")):
            inventory_service.receive(
                self.db,
                ReceiptCreate(resource_id=self.resources["MED-CEF-1G"].id, location_id=self.loc["er"].id,
                              quantity=40, batch_number="CEF-SHORTDATE-01", expiry_date=d + timedelta(days=9),
                              unit_cost=Decimal("300.00"), supplier_id=self.suppliers["beta"],
                              note="Short-dated lot at a discount (synthetic)"),
                occurred_at=_at(d, 10),
            )

    def _day_minus_64(self, d: date) -> None:
        with as_user(self.user("er") or self.user("admin")):
            r = inventory_service.write_off_expired(self.db, location_id=self.loc["er"].id, today=d,
                                                    occurred_at=_at(d, 9))
        self.log.append(f"day -64: expired write-off of {r.total_quantity} vials (CEF-SHORTDATE-01)")

    def _day_minus_45(self, d: date) -> None:
        # Amoxicillin at the ER: the last routine order before the season, sized to run low in two weeks.
        self._engineer("MED-AMOX-500", "er", d, self.day_of(33), 3,
                       "Routine order before the respiratory season (synthetic)")

    def _day_minus_32(self, d: date) -> None:
        # The ML service is asked at that day's cutoff; the purchase it proposes is accepted and later received.
        rec = self.ask_ml("MED-AMOX-500", "er", d, RecommendationType.PURCHASE)
        spec = SPEC["MED-AMOX-500"]
        if rec is None:
            self.order(spec, "er", math.ceil(self.rate(spec, "er", d) * 19), d, supplier="beta",
                       note="Order before the respiratory season (synthetic)")
            self.frozen[("MED-AMOX-500", "er")] = d + timedelta(days=5)
            return
        with as_user(self.user("admin")):
            result = recommendation_service.accept(
                self.db, rec.id,
                RecommendationDecision(supplier_id=self.suppliers["beta"], expected_date=d + timedelta(days=5),
                                       note="Ordered from Beta Pharm: winter demand is rising"),
                ordered_at=_at(d, 10),
            )
        self.db.execute(update(Recommendation).where(Recommendation.id == rec.id).values(updated_at=_at(d, 10)))
        self.db.commit()
        delivery = result.purchase_order.items[0].deliveries[0]
        self.pending.append((delivery.id, delivery.expected_date, "MED-AMOX-500", "er"))
        self.frozen[("MED-AMOX-500", "er")] = delivery.expected_date
        self.log.append(f"day -32: ML purchase recommendation #{rec.id} ({rec.suggested_quantity}) accepted, "
                        f"PO #{result.purchase_order.id}")

    def _day_minus_30(self, d: date) -> None:
        # ER asks for more Salbutamol for the season; approved next day, delivered straight to the ER.
        self.request("er", "MED-SALB-100", 40, d, note="Respiratory season: more asthma patients than usual")

    def _day_minus_29(self, d: date) -> None:
        self.decide_request(d, approve=True, supplier="alpha", note="Approved; delivered straight to the ER")

    def _day_minus_20(self, d: date) -> None:
        # Stock count at the ER: three packages of Ibuprofen were damaged.
        res = self.resources["MED-IBU-400"]
        balance = self.db.scalars(
            select(InventoryBalance).where(InventoryBalance.resource_id == res.id,
                                           InventoryBalance.location_id == self.loc["er"].id,
                                           InventoryBalance.quantity - InventoryBalance.reserved_quantity >= 3)
            .order_by(InventoryBalance.id)).first()
        if balance is not None:
            with as_user(self.user("er") or self.user("admin")):
                inventory_service.adjust(
                    self.db,
                    AdjustmentCreate(resource_id=res.id, location_id=self.loc["er"].id, batch_id=balance.batch_id,
                                     quantity_change=-3, note="Stock count: 3 packages damaged (synthetic)"),
                    occurred_at=_at(d, 16),
                )

    def _day_minus_16(self, d: date) -> None:
        # Amoxicillin at the ER: the last delivery before today; the next order was not placed.
        self._engineer("MED-AMOX-500", "er", d, self.today, 6,
                       "Routine order (synthetic); the next one was not placed")

    def _day_minus_14(self, d: date) -> None:
        # The ML service proposes a transfer of Ceftriaxone to the Surgery Ward; the ward pharmacist rejects it.
        rec = self.ask_ml("MED-CEF-1G", "sur", d, RecommendationType.TRANSFER)
        if rec is None:
            return
        with as_user(self.user("admin")):
            recommendation_service.reject(self.db, rec.id, RecommendationDecision(
                note="Not now: the Thursday top-up from central covers the ward"))
        self.db.execute(update(Recommendation).where(Recommendation.id == rec.id).values(updated_at=_at(d, 11)))
        self.db.commit()
        self.log.append(f"day -14: ML transfer recommendation #{rec.id} rejected")

    def _day_minus_12(self, d: date) -> None:
        self.request("sur", "MED-IBU-400", 100, d, note="Running low after the weekend")

    def _day_minus_11(self, d: date) -> None:
        self.decide_request(d, approve=False,
                            note="Central has enough: Monday's top-up will bring the ward back to its usual stock")

    def _day_minus_10(self, d: date) -> None:
        # A short-dated Paracetamol lot for the ER: what is left of it is expired today (try "Write off").
        with as_user(self.user("admin")):
            inventory_service.receive(
                self.db,
                ReceiptCreate(resource_id=self.resources["MED-PARA-500"].id, location_id=self.loc["er"].id,
                              quantity=130, batch_number="PARA-SHORTDATE-01", expiry_date=self.day_of(3),
                              unit_cost=Decimal("80.00"), supplier_id=self.suppliers["alpha"],
                              note="Short-dated lot at a discount (synthetic)"),
                occurred_at=_at(d, 10),
            )

    def _day_minus_6(self, d: date) -> None:
        # One order for two items; the first arrives three days later, the second is still on its way.
        para, ibu = SPEC["MED-PARA-500"], SPEC["MED-IBU-400"]
        with as_user(self.user("admin")):
            po = procurement_service._create_purchase_order(  # noqa: SLF001
                self.db, supplier_id=self.suppliers["alpha"],
                items=[{"resource_id": self.resources[para.code].id, "destination_location_id": self.loc["central"].id,
                        "quantity": 200, "unit_price": Decimal("120.00"), "expected_date": self.day_of(3)},
                       {"resource_id": self.resources[ibu.code].id, "destination_location_id": self.loc["central"].id,
                        "quantity": 150, "unit_price": Decimal("185.00"),
                        "expected_date": self.today + timedelta(days=3)}],
                note="Combined order, second item back-ordered (synthetic)", ordered_at=_at(d, 14),
            )
        self.db.commit()
        first, second = (it.deliveries[0] for it in po.items)
        self.pending.append((first.id, self.day_of(3), para.code, None))
        self.pending.append((second.id, self.today + timedelta(days=3), ibu.code, None))

    def _day_minus_2(self, d: date) -> None:
        # A batch for the Surgery Ward that expires in twelve days: it should just be used up in time.
        with as_user(self.user("admin")):
            inventory_service.receive(
                self.db,
                ReceiptCreate(resource_id=self.resources["MED-IBU-400"].id, location_id=self.loc["sur"].id,
                              quantity=40, batch_number="IBU-SHORTDATE-01",
                              expiry_date=self.today + timedelta(days=12), unit_cost=Decimal("150.00"),
                              supplier_id=self.suppliers["alpha"], note="Short-dated batch (synthetic)"),
                occurred_at=_at(d, 10),
            )

    def _day_minus_1(self, d: date) -> None:
        self.request("sur", "MED-ENOX-40", 60, d, needed_by=self.today + timedelta(days=6),
                     note="Two major orthopaedic operations scheduled next week")

    # ------------------------------------------------------------------ order requests
    def request(self, place: str, code: str, qty: int, d: date, *, note: str, needed_by: date | None = None) -> None:
        uid = self.user(place)
        if uid is None:
            return
        before = (self._max_id(PurchaseRequest), self._max_id(Notification))
        with as_user(uid):
            request_service.create(self.db, _Actor(uid, self.loc[place].id, False), PurchaseRequestCreate(
                resource_id=self.resources[code].id, quantity=qty, needed_by=needed_by, note=note))
        self._backdate_new(PurchaseRequest, before[0], _at(d, 11), "created_at", "updated_at")
        self._backdate_new(Notification, before[1], _at(d, 11), "created_at")
        self.db.commit()

    def decide_request(self, d: date, *, approve: bool, note: str, supplier: str | None = None) -> None:
        admin = self.user("admin")
        r = self.db.scalars(select(PurchaseRequest).order_by(PurchaseRequest.id.desc())).first()
        if admin is None or r is None:
            return
        actor = _Actor(admin, None, True)
        notes_before = self._max_id(Notification)
        with as_user(admin):
            if approve:
                spec = next(s for s in ITEMS if self.resources[s.code].id == r.resource_id)
                _, _, lead, _ = self._supplier(spec, supplier)
                read = request_service.approve(self.db, actor, r.id, PurchaseRequestApprove(
                    version=r.version, supplier_id=self.suppliers[supplier], review_note=note,
                    expected_date=d + timedelta(days=lead)), ordered_at=_at(d, 10))
                po = procurement_service.get_purchase_order(self.db, read.purchase_order_id)
                place = next(k for k, v in self.loc.items() if v.id == r.location_id)
                self.pending.append((po.items[0].deliveries[0].id, d + timedelta(days=lead), spec.code, place))
            else:
                request_service.reject(self.db, actor, r.id, PurchaseRequestReject(version=r.version,
                                                                                   review_note=note))
        self.db.execute(update(PurchaseRequest).where(PurchaseRequest.id == r.id)
                        .values(reviewed_at=_at(d, 10), updated_at=_at(d, 10)))
        self._backdate_new(Notification, notes_before, _at(d, 10), "created_at")
        self.db.commit()

    # ------------------------------------------------------------------ ML at a past cutoff
    def ask_ml(self, code: str, place: str, d: date, kind: RecommendationType) -> Recommendation | None:
        """Ask the ML service for a plan at the cutoff before day d (as the daily run would have that morning).
        Returns its recommendation of the wanted kind, back-dated to that morning; None without ML or when the
        model proposed none."""
        if self.ml is None:
            return None
        before = (self._max_id(Recommendation), self._max_id(Alert), self._max_id(Notification),
                  self._max_id(OptimizationRun))
        try:
            result = asyncio.run(recommendation_service.optimize(
                self.db, self.ml,
                OptimizeRequest(resource_id=self.resources[code].id, location_id=self.loc[place].id),
                as_of=d - timedelta(days=1)))
        except Exception as exc:  # noqa: BLE001 - the history is complete without it
            self.db.rollback()
            self.log.append(f"day -{(self.today - d).days}: ML call for {code} at {place} failed: {exc}")
            return None
        morning = _at(d, 6)
        self._backdate_new(Recommendation, before[0], morning, "created_at", "updated_at", "generated_at")
        self._backdate_new(OptimizationRun, before[3], morning, "created_at", "generated_at")
        # Its alerts belong to that day: resolved once the situation was handled.
        self.db.execute(update(Alert).where(Alert.id > before[1]).values(
            created_at=morning, updated_at=_at(d + timedelta(days=5), 8), status=AlertStatus.RESOLVED,
            resolved_at=_at(d + timedelta(days=5), 8)))
        self._backdate_new(Notification, before[2], morning, "created_at")
        self.db.commit()
        recs = [r for r in result.recommendations if r.recommendation_type == kind]
        if not recs:
            self.log.append(f"day -{(self.today - d).days}: the ML service proposed no {kind.value} for {code} "
                            f"at {place}")
            return None
        return self.db.get(Recommendation, recs[0].id)

    # ------------------------------------------------------------------ the end of the history
    def finishing_touches(self) -> None:
        db = self.db
        t = self.today
        # Open deliveries that arrive later are on their way.
        for delivery_id, arrival, _, _ in list(self.pending):
            if arrival > t:
                procurement_service.update_delivery(db, delivery_id, DeliveryUpdate(status=DeliveryStatus.IN_TRANSIT))
        # An infusion pump the supplier is late with.
        with as_user(self.user("admin")):
            late_po = procurement_service._create_purchase_order(  # noqa: SLF001
                db, supplier_id=self.suppliers["gamma"],
                items=[{"resource_id": self.resources["EQ-INFPUMP"].id,
                        "destination_location_id": self.loc["central"].id, "quantity": 2,
                        "unit_price": Decimal("185000.00"), "expected_date": t - timedelta(days=5)}],
                note="Replacement infusion pumps (synthetic)", ordered_at=_at(t - timedelta(days=26), 11),
            )
        db.commit()
        procurement_service.update_delivery(
            db, late_po.items[0].deliveries[0].id,
            DeliveryUpdate(status=DeliveryStatus.DELAYED, note="Supplier reported a production delay (synthetic)"),
        )
        # Notifications older than three days have been read.
        db.execute(update(Notification).where(Notification.created_at < _at(t - timedelta(days=3), 0))
                   .values(read_at=Notification.created_at + timedelta(hours=2)))
        db.commit()


def _ml_client():
    """The configured ML client when it is the real service and answers; None otherwise (with the reason)."""
    import httpx

    from app.core.config import get_settings
    from app.integrations.ml_client import build_ml_client

    settings = get_settings()
    if settings.ml_client != "http":
        return None, "ML_CLIENT=mock"
    url = f"{settings.ml_service_url.rstrip('/')}/ready"
    try:
        httpx.get(url, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:
        return None, f"ML service not reachable ({url}: {exc})"
    return build_ml_client(settings), None


def ml_outputs(ml) -> None:
    """Today's forecasts and recommendations through the normal daily refresh (recorded as today's run, so the
    scheduler does not repeat it)."""
    from app.models.enums import JobTrigger
    from app.services import refresh_service

    result = asyncio.run(refresh_service.run(ml, JobTrigger.SCHEDULED))
    if result is not None:
        print(f"Forecasts and recommendations by the ML service: {result.status.value} {result.summary}")


def run(reset_first: bool) -> None:
    db = get_sessionmaker()()
    try:
        if reset_first:
            reset(db)
        elif db.scalar(select(Resource.id).limit(1)) is not None:
            raise SystemExit("Database already contains data. Use --reset to wipe it and seed again.")
        ml, why_not = _ml_client()
        if ml is None:
            print(f"{why_not}: the seed makes no forecasts or recommendations; the daily refresh (or 'Refresh all "
                  "recommendations') makes them once the ML service runs.")
        sim = Simulation(db, date.today(), ml=ml)
        sim.setup()
        sim.opening()
        d = sim.opening_day + timedelta(days=1)
        while d <= sim.today:
            sim.day(d)
            d += timedelta(days=1)
        sim.finishing_touches()
        db.commit()
        if ml is not None:
            ml_outputs(ml)
        result = alert_service.evaluate_rules(db)

        mismatches = inventory_service.ledger_mismatches(db)
        if mismatches:
            raise SystemExit(f"Seed produced inconsistent balances: {mismatches}")
        for line in sim.log:
            print(line)
        print(f"Seed complete (synthetic data). Open alerts: {result.open_total}. "
              "Ledger check: every balance equals the sum of its movements.")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="truncate all tables first")
    run(parser.parse_args().reset)

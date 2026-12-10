"""Synthetic demo data (NOT real data from any institution).

    python -m app.seed            # refuses if the database already has data
    python -m app.seed --reset    # TRUNCATE all tables, then seed

Opening state: the database is empty on OPENING_DAY (today - HISTORY_DAYS). Everything after that
is produced by a day-by-day simulation that calls the real services (receipts, purchase orders,
delivery receipts, transfers, consumption) with back-dated timestamps. Balances are therefore
exactly the sum of stock_movements, which the script verifies at the end.
Forecasts and recommendations are not invented here: at the end the seed runs the normal daily refresh with the
configured ML service (the real model by default). If the ML service cannot be reached, or ML_CLIENT=mock, it makes
none and says so; the daily refresh (or "Refresh all recommendations") makes them later.
"""

import argparse
import asyncio
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.database import Base, get_sessionmaker
from app.models import Location, Organization, PlanningPolicy, Resource
from app.models.enums import (
    ConsumptionSource, Criticality, DeliveryStatus, LeadTimeSource, LocationType, ResourceCategory,
)
from app.schemas.inventory import ConsumptionCreate, ReceiptCreate, TransferCreate
from app.schemas.procurement import DeliveryReceive, DeliveryUpdate
from app.schemas.resources import EquipmentDetails, MedicineDetails, ResourceCreate
from app.schemas.suppliers import OfferCreate, SupplierCreate
from app.services import (
    alert_service,
    inventory_service,
    procurement_service,
    resource_service,
)

HISTORY_DAYS = 210  # at least 180 completed days per pair, so the ML calibration has enough windows
RNG = random.Random(20261209)


@dataclass
class ItemSpec:
    code: str
    name: str
    unit: str
    category: ResourceCategory
    details: dict
    ward_rates: dict[str, float]  # average daily consumption per ward key
    offers: list[tuple[str, str, int, int]]  # (supplier key, unit price, lead days, MOQ)
    seasonal: bool = False


SUPPLIERS = {
    "alpha": SupplierCreate(name="Alpha Med Supply (synthetic)", tax_id="900000001", email="orders@alpha.example",
                            phone="+381 11 000 0001", address="1 Example Street, Belgrade"),
    "beta": SupplierCreate(name="Beta Pharm Distribution (synthetic)", tax_id="900000002",
                           email="sales@beta.example", phone="+381 21 000 0002", address="2 Example Road, Novi Sad"),
    "gamma": SupplierCreate(name="Gamma Medical Devices (synthetic)", tax_id="900000003",
                            email="info@gamma.example", phone="+381 18 000 0003", address="3 Example Avenue, Nis"),
}

M, E = ResourceCategory.MEDICINE, ResourceCategory.MEDICAL_EQUIPMENT
ITEMS = [
    ItemSpec("MED-PARA-500", "Paracetamol 500 mg tablets", "packages", M,
             dict(active_ingredient="Paracetamol", strength="500 mg", pharmaceutical_form="Tablet", atc_code="N02BE01"),
             {"er": 9, "sur": 5}, [("alpha", "120.00", 3, 10), ("beta", "110.00", 7, 20)], seasonal=True),
    ItemSpec("MED-IBU-400", "Ibuprofen 400 mg tablets", "packages", M,
             dict(active_ingredient="Ibuprofen", strength="400 mg", pharmaceutical_form="Tablet", atc_code="M01AE01"),
             {"er": 6, "sur": 3}, [("alpha", "185.00", 4, 10), ("beta", "172.50", 6, 20)]),
    ItemSpec("MED-AMOX-500", "Amoxicillin 500 mg capsules", "packages", M,
             dict(active_ingredient="Amoxicillin", strength="500 mg", pharmaceutical_form="Capsule", atc_code="J01CA04"),
             {"er": 4, "sur": 2}, [("beta", "310.00", 5, 10)], seasonal=True),
    ItemSpec("MED-CEF-1G", "Ceftriaxone 1 g powder for injection", "vials", M,
             dict(active_ingredient="Ceftriaxone", strength="1 g", pharmaceutical_form="Powder for injection",
                  atc_code="J01DD04"),
             {"er": 3, "sur": 6}, [("alpha", "420.00", 5, 20), ("beta", "395.00", 9, 50)]),
    ItemSpec("MED-NACL-500", "Sodium chloride 0.9% 500 ml infusion", "bottles", M,
             dict(active_ingredient="Sodium chloride", strength="0.9%", pharmaceutical_form="Solution for infusion",
                  atc_code="B05BB01"),
             {"er": 14, "sur": 10}, [("alpha", "95.00", 2, 50), ("beta", "89.00", 5, 100)]),
    ItemSpec("MED-ENOX-40", "Enoxaparin 40 mg pre-filled syringes", "syringes", M,
             dict(active_ingredient="Enoxaparin sodium", strength="40 mg/0.4 ml",
                  pharmaceutical_form="Solution for injection", atc_code="B01AB05"),
             {"sur": 5}, [("beta", "640.00", 6, 10)]),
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


# Synthetic planning policies (resource defaults, one location override), stored with is_synthetic=True so they are
# never mistaken for an institution's policy. Amoxicillin deliberately has no lead time: it shows a "forecast only" pair.
# (criticality, minimum_required_stock, coverage_days, lead_time_days)
POLICIES = {
    "MED-PARA-500": (Criticality.MEDIUM, 20, 7, 4),
    "MED-IBU-400": (Criticality.LOW, 10, 7, 5),
    "MED-AMOX-500": (Criticality.HIGH, 10, 7, None),
    "MED-CEF-1G": (Criticality.HIGH, 15, 7, 6),
    "MED-NACL-500": (Criticality.CRITICAL, 60, 7, 3),
    "MED-ENOX-40": (Criticality.HIGH, 10, 10, 7),
}
# (code, location key) -> overridden minimum_required_stock
POLICY_OVERRIDES = {("MED-NACL-500", "er"): 80}


def _at(d: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(d, time(hour, minute), tzinfo=timezone.utc)


def reset(db: Session) -> None:
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    db.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    db.commit()


class Simulation:
    def __init__(self, db: Session, today: date):
        self.db = db
        self.today = today
        self.opening_day = today - timedelta(days=HISTORY_DAYS)
        self.batch_seq = 0
        self.resources: dict[str, Resource] = {}
        self.suppliers: dict[str, int] = {}
        self.loc: dict[str, Location] = {}
        self.pending: list[tuple[int, date, ItemSpec]] = []  # (delivery id, arrival date, spec)

    # --- setup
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
                coverage_days=coverage, lead_time_days=lead,
                lead_time_source=LeadTimeSource.INSTITUTION if lead else None, is_synthetic=True,
                note="Synthetic demo policy",
            ))
        for (code, loc_key), min_stock in POLICY_OVERRIDES.items():
            db.add(PlanningPolicy(resource_id=self.resources[code].id, location_id=self.loc[loc_key].id,
                                  minimum_required_stock=min_stock, is_synthetic=True,
                                  note="Synthetic demo override"))
        db.commit()

    # --- helpers
    def _batch(self, spec: ItemSpec, received: date, min_days: int = 240, max_days: int = 720):
        if spec.category != M:
            return None, None
        self.batch_seq += 1
        return f"{spec.code[4:8]}-{received:%y%m}-{self.batch_seq:04d}", received + timedelta(
            days=RNG.randint(min_days, max_days)
        )

    def _cheapest_offer(self, spec: ItemSpec):
        sup, price, lead, moq = min(spec.offers, key=lambda o: Decimal(o[1]))
        return self.suppliers[sup], Decimal(price), lead, moq

    def _usable(self, spec: ItemSpec, loc_key: str, d: date) -> int:
        res = self.resources[spec.code]
        return inventory_service.usable_available_by_location(self.db, res.id, d).get(self.loc[loc_key].id, 0)

    def _total_rate(self, spec: ItemSpec) -> float:
        return sum(spec.ward_rates.values())

    # --- opening state (day 0)
    def opening(self) -> None:
        d = self.opening_day
        for spec in ITEMS:
            res = self.resources[spec.code]
            _, price, _, _ = self._cheapest_offer(spec)
            central_qty = max(2, math.ceil(self._total_rate(spec) * 40))
            bn, exp = self._batch(spec, d)
            inventory_service.receive(
                self.db,
                ReceiptCreate(resource_id=res.id, location_id=self.loc["central"].id, quantity=central_qty,
                              batch_number=bn, expiry_date=exp, unit_cost=price,
                              note="Opening stock (synthetic)"),
                occurred_at=_at(d, 7),
            )
            for ward, rate in spec.ward_rates.items():
                qty = max(2, math.ceil(rate * 10))
                bn, exp = self._batch(spec, d)
                inventory_service.receive(
                    self.db,
                    ReceiptCreate(resource_id=res.id, location_id=self.loc[ward].id, quantity=qty,
                                  batch_number=bn, expiry_date=exp, unit_cost=price,
                                  note="Opening stock (synthetic)"),
                    occurred_at=_at(d, 7, 30),
                )

    # --- one simulated day
    def day(self, d: date) -> None:
        db = self.db
        # 1. deliveries arriving today
        for delivery_id, arrival, spec in list(self.pending):
            if arrival == d:
                bn, exp = self._batch(spec, d)
                procurement_service.receive_delivery(
                    db, delivery_id, DeliveryReceive(batch_number=bn, expiry_date=exp), occurred_at=_at(d, 8)
                )
                self.pending.remove((delivery_id, arrival, spec))

        # 2. ward replenishment from central (Mon/Thu)
        if d.weekday() in (0, 3):
            for spec in ITEMS:
                for ward, rate in spec.ward_rates.items():
                    target = math.ceil(rate * 10) + 1
                    have = self._usable(spec, ward, d)
                    if have < target * 0.5:
                        qty = min(target - have, self._usable(spec, "central", d))
                        if qty > 0:
                            inventory_service.transfer(
                                db,
                                TransferCreate(resource_id=self.resources[spec.code].id,
                                               from_location_id=self.loc["central"].id,
                                               to_location_id=self.loc[ward].id, quantity=qty,
                                               note="Routine ward replenishment (synthetic)"),
                                occurred_at=_at(d, 9),
                            )

        # 3. consumption at wards
        weekday_factor = 1.1 if d.weekday() < 5 else 0.7
        for spec in ITEMS:
            season = 1.35 if spec.seasonal and (self.today - d).days <= 30 else 1.0
            for ward, rate in spec.ward_rates.items():
                expected = rate * weekday_factor * season
                if expected < 1:
                    demand = 1 if RNG.random() < expected else 0
                else:
                    demand = max(0, round(expected * RNG.uniform(0.6, 1.4)))
                qty = min(demand, self._usable(spec, ward, d))
                if qty > 0:
                    inventory_service.consume(
                        db,
                        ConsumptionCreate(resource_id=self.resources[spec.code].id, location_id=self.loc[ward].id,
                                          quantity=qty, consumption_date=d, note="Synthetic consumption"),
                        occurred_at=_at(d, 12),
                        source=ConsumptionSource.SYNTHETIC_SEED,
                    )

        # 4. central reorder (simple reorder point, only for the simulation history)
        for spec in ITEMS:
            res = self.resources[spec.code]
            incoming = sum(
                dl.quantity for dl in procurement_service.open_deliveries_for(db, res.id, self.loc["central"].id)
            )
            rate = self._total_rate(spec)
            if self._usable(spec, "central", d) + incoming < rate * 20:
                supplier_id, price, lead, moq = self._cheapest_offer(spec)
                qty = max(moq, math.ceil(rate * 45))
                po = procurement_service._create_purchase_order(
                    db,
                    supplier_id=supplier_id,
                    items=[{"resource_id": res.id, "destination_location_id": self.loc["central"].id,
                            "quantity": qty, "unit_price": price, "expected_date": d + timedelta(days=lead)}],
                    note="Routine replenishment order (synthetic)",
                    ordered_at=_at(d, 15),
                )
                db.commit()
                delivery = po.items[0].deliveries[0]
                arrival = d + timedelta(days=lead + RNG.choice([0, 0, 0, 1, 2]))
                self.pending.append((delivery.id, arrival, spec))

    # --- demo situations at the end of the history
    def finishing_touches(self) -> None:
        db = self.db
        t = self.today
        # a) unused batch that has already expired (never consumed at the ER)
        enox = next(s for s in ITEMS if s.code == "MED-ENOX-40")
        inventory_service.receive(
            db,
            ReceiptCreate(resource_id=self.resources[enox.code].id, location_id=self.loc["er"].id, quantity=12,
                          batch_number="ENOX-EXPIRED-01", expiry_date=t - timedelta(days=4),
                          unit_cost=Decimal("640.00"), note="Synthetic: stock kept for emergencies, now expired"),
            occurred_at=_at(t - timedelta(days=70), 10),
        )
        # b) batch expiring soon at the surgery ward
        cef = next(s for s in ITEMS if s.code == "MED-CEF-1G")
        inventory_service.receive(
            db,
            ReceiptCreate(resource_id=self.resources[cef.code].id, location_id=self.loc["sur"].id, quantity=30,
                          batch_number="CEF-SHORTDATE-01", expiry_date=t + timedelta(days=12),
                          unit_cost=Decimal("395.00"), note="Synthetic: short-dated batch"),
            occurred_at=_at(t - timedelta(days=3), 10),
        )
        # c) a delivery that is late: mark it DELAYED
        for delivery_id, arrival, spec in list(self.pending):
            if arrival > t:
                procurement_service.update_delivery(db, delivery_id, DeliveryUpdate(status=DeliveryStatus.IN_TRANSIT))
        late_po = procurement_service._create_purchase_order(
            db,
            supplier_id=self.suppliers["gamma"],
            items=[{"resource_id": self.resources["EQ-INFPUMP"].id,
                    "destination_location_id": self.loc["central"].id, "quantity": 2,
                    "unit_price": Decimal("185000.00"), "expected_date": t - timedelta(days=5)}],
            note="Synthetic: delayed equipment order",
            ordered_at=_at(t - timedelta(days=26), 11),
        )
        db.commit()
        procurement_service.update_delivery(
            db, late_po.items[0].deliveries[0].id,
            DeliveryUpdate(status=DeliveryStatus.DELAYED, note="Supplier reported a production delay (synthetic)"),
        )


def ml_outputs() -> None:
    """Forecasts and recommendations from the configured ML service, through the normal daily refresh (recorded as
    today's run, so the scheduler does not repeat it). Nothing simulated is made here."""
    import httpx

    from app.core.config import get_settings
    from app.integrations.ml_client import build_ml_client
    from app.models.enums import JobTrigger
    from app.services import refresh_service

    settings = get_settings()
    if settings.ml_client != "http":
        print("ML_CLIENT=mock: the seed makes no forecasts or recommendations (the simulated planner makes them on "
              "the daily refresh or 'Refresh all recommendations').")
        return
    url = f"{settings.ml_service_url.rstrip('/')}/ready"
    try:
        httpx.get(url, timeout=10).raise_for_status()
    except httpx.HTTPError as exc:
        print(f"ML service not reachable ({url}: {exc}). No forecasts or recommendations yet: they are made by the "
              "daily refresh or 'Refresh all recommendations' once the ML service runs.")
        return
    result = asyncio.run(refresh_service.run(build_ml_client(settings), JobTrigger.SCHEDULED))
    if result is not None:
        print(f"Forecasts and recommendations by the ML service: {result.status.value} {result.summary}")


def run(reset_first: bool) -> None:
    db = get_sessionmaker()()
    try:
        if reset_first:
            reset(db)
        elif db.scalar(select(Resource.id).limit(1)) is not None:
            raise SystemExit("Database already contains data. Use --reset to wipe it and seed again.")
        sim = Simulation(db, date.today())
        sim.setup()
        sim.opening()
        d = sim.opening_day
        while d <= sim.today:
            sim.day(d)
            d += timedelta(days=1)
        sim.finishing_touches()
        db.commit()
        ml_outputs()
        result = alert_service.evaluate_rules(db)

        mismatches = inventory_service.ledger_mismatches(db)
        if mismatches:
            raise SystemExit(f"Seed produced inconsistent balances: {mismatches}")
        print(f"Seed complete (synthetic data). Open alerts: {result.open_total}. "
              "Ledger check: every balance equals the sum of its movements.")
    finally:
        db.close()
    from app.cli import create_demo_users

    create_demo_users()  # only when SEED_DEMO_*_PASSWORD are set; otherwise prints how to create users


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="truncate all tables first")
    run(parser.parse_args().reset)

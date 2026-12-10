from datetime import date, timedelta
import math


def parse_date(value):

    if isinstance(value, date):
        return value

    return date.fromisoformat(value)


def validate_quantity(value):

    value = float(value)

    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid quantity.")

    return value


def simulate_inventory(
    as_of_date,
    available_stock,
    daily_forecast,
    safety_stock,
    batches=None,
    expected_deliveries=None
):

    as_of_date = parse_date(as_of_date)

    available_stock = validate_quantity(available_stock)
    safety_stock = validate_quantity(safety_stock)

    batches = batches or []
    expected_deliveries = expected_deliveries or []

    # 1. Formiranje lokalne kopije zaliha
    lots = []

    for batch in batches:

        expiry = batch.get("expiry_date")

        lots.append({
            "quantity": validate_quantity(
                batch["available_quantity"]
            ),
            "expiry": parse_date(expiry) if expiry else None
        })

    if batches:

        batch_total = sum(
            lot["quantity"] for lot in lots
        )

        if not math.isclose(
            batch_total,
            available_stock,
            abs_tol=0.001
        ):
            raise ValueError(
                "Batch quantities do not match available stock."
            )

    else:

        # Resursi bez evidencije pojedinacnih serija
        lots.append({
            "quantity": available_stock,
            "expiry": None
        })

    # 2. Priprema ocekivanih isporuka
    deliveries = {}

    for delivery in expected_deliveries:

        delivery_date = parse_date(
            delivery["expected_date"]
        )

        quantity = validate_quantity(
            delivery["quantity"]
        )

        deliveries[delivery_date] = (
            deliveries.get(delivery_date, 0)
            + quantity
        )

    timeline = []

    first_shortage = None
    first_below_safety = None

    total_unmet_demand = 0.0
    total_expired = 0.0

    # Uklanjanje vec isteklih serija.
    # Datum isteka je POSLEDNJI upotrebljivi dan (dogovor sa backendom).
    # Prvi planirani dan je as_of_date + 1, pa serija sa rokom
    # <= as_of_date vise ne moze da se koristi.
    initial_expired = 0.0

    for lot in lots:

        if (
            lot["expiry"] is not None
            and lot["expiry"] <= as_of_date
        ):
            initial_expired += lot["quantity"]
            lot["quantity"] = 0.0

    total_expired += initial_expired

    initial_usable_stock = sum(
        lot["quantity"] for lot in lots
    )

    if initial_usable_stock < safety_stock:
        first_below_safety = as_of_date

    # 3. Simulacija svakog buduceg dana
    for day_index, demand in enumerate(
        daily_forecast,
        start=1
    ):

        current_date = (
            as_of_date
            + timedelta(days=day_index)
        )

        demand = validate_quantity(demand)

        # 3a. Istek roka (serija je upotrebljiva i na dan isteka)
        expired_today = 0.0

        for lot in lots:

            if (
                lot["expiry"] is not None
                and lot["expiry"] < current_date
            ):
                expired_today += lot["quantity"]
                lot["quantity"] = 0.0

        total_expired += expired_today

        # 3b. Ocekivane isporuke
        incoming = deliveries.get(
            current_date, 0.0
        )

        if incoming > 0:

            lots.append({
                "quantity": incoming,
                "expiry": None
            })

        # 3c. FEFO sortiranje
        lots.sort(
            key=lambda lot: (
                lot["expiry"] or date.max
            )
        )

        # 3d. Zadovoljavanje potraznje
        remaining_demand = demand

        for lot in lots:

            consumed = min(
                lot["quantity"],
                remaining_demand
            )

            lot["quantity"] -= consumed
            remaining_demand -= consumed

            if remaining_demand <= 1e-9:
                remaining_demand = 0.0
                break

        # 3e. Provera rizika
        remaining_stock = sum(
            lot["quantity"]
            for lot in lots
        )

        unmet_demand = remaining_demand

        total_unmet_demand += unmet_demand

        if (
            remaining_stock < safety_stock
            and first_below_safety is None
        ):
            first_below_safety = current_date

        if (
            unmet_demand > 1e-9
            and first_shortage is None
        ):
            first_shortage = current_date

        # 3f. Evidentiranje stanja
        timeline.append({
            "date": current_date.isoformat(),
            "predicted_demand": round(demand, 2),
            "incoming_quantity": round(incoming, 2),
            "expired_quantity": round(expired_today, 2),
            "remaining_stock": round(remaining_stock, 2),
            "unmet_demand": round(unmet_demand, 2),
            "below_safety_stock": (
                remaining_stock < safety_stock
            )
        })

    # 4. Konacni rezultat simulacije
    return {
        "initial_usable_stock": round(
            initial_usable_stock, 2
        ),

        "initial_expired_stock": round(
            initial_expired, 2
        ),

        "first_shortage_date": (
            first_shortage.isoformat()
            if first_shortage else None
        ),

        "first_below_safety_date": (
            first_below_safety.isoformat()
            if first_below_safety else None
        ),

        "total_unmet_demand": round(
            total_unmet_demand, 2
        ),

        "total_expired_quantity": round(
            total_expired, 2
        ),

        "timeline": timeline
    }

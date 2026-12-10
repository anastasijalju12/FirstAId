import math
from datetime import timedelta, date

from risk.inventory_risk import (
    simulate_inventory,
    parse_date,
    validate_quantity
)

from optimization.procurement import (
    optimize_procurement
)


def total_stock(batches):

    return sum(
        batch["available_quantity"]
        for batch in batches
    )


def prepare_batches(stock, batches, tracks_expiry):

    stock = validate_quantity(stock)

    lots = [dict(batch) for batch in (batches or [])]

    if not lots and stock > 0:

        if tracks_expiry:
            raise ValueError("Missing batch information.")

        lots = [{
            "available_quantity": stock,
            "expiry_date": None
        }]

    for lot in lots:

        lot["available_quantity"] = validate_quantity(
            lot["available_quantity"]
        )

        if (
            tracks_expiry
            and lot["available_quantity"] > 0
            and not lot.get("expiry_date")
        ):
            raise ValueError("Missing expiry date.")

    if not math.isclose(
        total_stock(lots),
        stock,
        abs_tol=0.001
    ):
        raise ValueError("Batch quantities do not match stock.")

    return lots


def simulate_location(
    location,
    batches,
    as_of_date,
    horizon=None
):

    forecast = location["daily_forecast"]

    if horizon is not None:
        forecast = forecast[:horizon]

    return simulate_inventory(
        as_of_date=as_of_date,
        available_stock=total_stock(batches),
        daily_forecast=forecast,
        safety_stock=location["safety_stock"],
        batches=batches,
        expected_deliveries=location["expected_deliveries"]
    )


def is_safe(result):

    return (
        result["first_shortage_date"] is None
        and result["first_below_safety_date"] is None
    )


# Binarna pretraga najmanje dovoljne kolicine
def minimum_quantity(high, feasible):

    low = 0

    if not feasible(high):
        raise ValueError("No feasible quantity.")

    while low < high:

        middle = (low + high) // 2

        if feasible(middle):
            high = middle
        else:
            low = middle + 1

    return low


# Koliko jedinica nedostaje primaocu?
def calculate_deficit(recipient, batches, as_of_date, horizon):

    def feasible(quantity):

        temporary = [
            dict(batch) for batch in batches
        ]

        # Hipoteticka kolicina za procenu deficita
        if quantity > 0:

            temporary.append({
                "available_quantity": quantity,
                "expiry_date": None
            })

        result = simulate_location(
            recipient,
            temporary,
            as_of_date,
            horizon
        )

        return is_safe(result)

    upper_bound = math.ceil(
        sum(recipient["daily_forecast"][:horizon])
        + recipient["safety_stock"]
    )

    return minimum_quantity(
        upper_bound,
        feasible
    )


# Izdvajanje serija koje se mogu preneti
def take_batches(batches, quantity, expiry_limit):

    remaining = [dict(batch) for batch in batches]

    remaining.sort(
        key=lambda batch: (
            parse_date(batch["expiry_date"])
            if batch.get("expiry_date")
            else date.max
        )
    )

    transferred = []

    for batch in remaining:

        expiry = batch.get("expiry_date")

        # Prenose se samo serije upotrebljive do kraja horizonta
        # (datum isteka = poslednji upotrebljivi dan).
        if (
            expiry
            and parse_date(expiry) < expiry_limit
        ):
            continue

        amount = min(
            batch["available_quantity"],
            quantity
        )

        if amount > 0:

            transferred.append({
                **batch,
                "available_quantity": amount
            })

            batch["available_quantity"] -= amount

            quantity -= amount

        if quantity <= 1e-9:
            break

    if quantity > 1e-9:
        raise ValueError("Insufficient transferable stock.")

    return remaining, transferred


# Maksimalna bezbedna kolicina koju donor moze ustupiti
def calculate_transferable_stock(
    donor,
    batches,
    as_of_date,
    expiry_limit
):

    initial = simulate_location(
        donor,
        batches,
        as_of_date
    )

    if not is_safe(initial):
        return 0

    eligible = sum(
        batch["available_quantity"]
        for batch in batches
        if (
            not batch.get("expiry_date")
            or parse_date(batch["expiry_date"]) >= expiry_limit
        )
    )

    low = 0
    high = math.floor(eligible)

    # Binarna pretraga najvece bezbedne kolicine
    while low < high:

        middle = (low + high + 1) // 2

        remaining, _ = take_batches(
            batches,
            middle,
            expiry_limit
        )

        result = simulate_location(
            donor,
            remaining,
            as_of_date
        )

        if is_safe(result):
            low = middle
        else:
            high = middle - 1

    return low


# Glavni optimizacioni algoritam
def optimize_redistribution(
    recipient,
    other_locations,
    destination_location_id,
    tracks_expiry=True
):

    as_of_date = parse_date(
        recipient["as_of_date"]
    )

    forecast_length = len(
        recipient["daily_forecast"]
    )

    coverage_days = recipient.get(
        "coverage_days", 7
    )

    if forecast_length <= 0 or coverage_days <= 0:
        raise ValueError("Invalid forecast or coverage.")

    horizon = min(
        coverage_days,
        forecast_length
    )

    expiry_limit = (
        as_of_date
        + timedelta(days=forecast_length)
    )

    recipient_batches = prepare_batches(
        recipient["available_stock"],
        recipient.get("batches"),
        tracks_expiry
    )

    # 1. Originalna preporuka za nabavku
    original_procurement = optimize_procurement(
        **recipient
    )

    # 2. Deficit primaoca
    deficit = calculate_deficit(
        recipient,
        recipient_batches,
        as_of_date,
        horizon
    )

    initial_deficit = deficit

    candidates = []
    skipped_locations = []
    seen = {destination_location_id}

    # 3. Analiza svih potencijalnih donora
    for donor in other_locations:

        if deficit == 0:
            break

        location_id = donor["location_id"]

        if location_id in seen:
            continue

        seen.add(location_id)

        if (
            donor.get("daily_forecast") is None
            or donor.get("safety_stock") is None
            or donor.get("expected_deliveries") is None
            or donor.get("available_stock") is None
            or len(donor["daily_forecast"]) < forecast_length
        ):

            skipped_locations.append({
                "location_id": location_id,
                "reason": "Insufficient planning data."
            })

            continue

        try:

            donor_batches = prepare_batches(
                donor["available_stock"],
                donor.get("batches"),
                tracks_expiry
            )

            transferable = calculate_transferable_stock(
                donor,
                donor_batches,
                as_of_date,
                expiry_limit
            )

        except ValueError as error:

            skipped_locations.append({
                "location_id": location_id,
                "reason": str(error)
            })

            continue

        if transferable > 0:

            candidates.append({
                "donor": donor,
                "batches": donor_batches,
                "transferable": transferable
            })

    # 4. Prvo koristimo lokacije sa najvecim viskom
    candidates.sort(
        key=lambda candidate: (
            -candidate["transferable"],
            candidate["donor"]["location_id"]
        )
    )

    transfers = []

    # 5. Greedy raspodela
    for candidate in candidates:

        if deficit <= 0:
            break

        donor = candidate["donor"]

        quantity = min(
            deficit,
            candidate["transferable"]
        )

        remaining, transferred_batches = take_batches(
            candidate["batches"],
            quantity,
            expiry_limit
        )

        recipient_batches.extend(
            transferred_batches
        )

        donor_after = simulate_location(
            donor,
            remaining,
            as_of_date
        )

        transfers.append({
            "source_location_id": donor["location_id"],

            "destination_location_id":
                destination_location_id,

            "suggested_quantity": quantity,

            "transferable_stock":
                candidate["transferable"],

            "donor_remains_safe":
                is_safe(donor_after),

            "batches": transferred_batches
        })

        deficit = calculate_deficit(
            recipient,
            recipient_batches,
            as_of_date,
            horizon
        )

    # 6. Ponovna optimizacija nabavke nakon transfera
    updated_recipient = {
        **recipient,

        "available_stock":
            total_stock(recipient_batches),

        "batches": recipient_batches
    }

    final_procurement = optimize_procurement(
        **updated_recipient
    )

    original_quantity = original_procurement[
        "suggested_quantity"
    ]

    final_quantity = final_procurement[
        "suggested_quantity"
    ]

    purchase_reduction = (
        original_quantity - final_quantity
        if original_quantity is not None
        and final_quantity is not None
        else None
    )

    return {
        "initial_deficit": initial_deficit,

        "remaining_deficit": deficit,

        "transfers": transfers,

        "total_transferred": sum(
            transfer["suggested_quantity"]
            for transfer in transfers
        ),

        "original_purchase_quantity":
            original_quantity,

        "final_purchase_quantity":
            final_quantity,

        "purchase_reduction":
            purchase_reduction,

        "skipped_locations":
            skipped_locations,

        "final_procurement":
            final_procurement
    }

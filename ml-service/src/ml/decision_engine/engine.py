from decision_engine.calibration import (
    calibrate_resource
)

from risk.inventory_risk import (
    simulate_inventory
)

from optimization.redistribution import (
    optimize_redistribution
)


def analyze_resource(
    resource_id,
    destination_location_id,
    history,
    as_of_date,
    available_stock,
    lead_time_days,
    minimum_required_stock,
    criticality="MEDIUM",
    batches=None,
    expected_deliveries=None,
    other_locations=None,
    forecast_horizon=30,
    coverage_days=7,
    tracks_expiry=True,
    max_windows=30,
    earliest_order_date=None
):

    batches = batches or []
    expected_deliveries = expected_deliveries or []
    other_locations = other_locations or []

    # 1. Automatska kalibracija glavnog resursa

    calibration = calibrate_resource(
        history=history,
        lead_time_days=lead_time_days,
        minimum_required_stock=minimum_required_stock,
        criticality=criticality,
        forecast_horizon=forecast_horizon,
        max_windows=max_windows
    )

    daily_forecast = calibration["daily_forecast"]

    safety_stock = calibration["safety_stock"]

    # 2. Formiranje kumulativnih predikcija

    forecasts = []

    for horizon in [7, 14, 30]:

        if horizon <= forecast_horizon:

            forecasts.append({
                "horizon_days": horizon,

                "raw_prediction": round(
                    sum(
                        calibration["raw_forecast"][:horizon]
                    ), 2
                ),

                "adaptive_prediction": round(
                    sum(daily_forecast[:horizon]), 2
                )
            })

    # 4. Automatska analiza drugih lokacija

    calibrated_locations = []
    skipped_locations = []

    seen = {destination_location_id}

    for location in other_locations:

        location_id = location["location_id"]

        if location_id in seen:
            continue

        seen.add(location_id)

        required_fields = [
            "history",
            "available_stock",
            "lead_time_days",
            "minimum_required_stock",
            "criticality",
            "expected_deliveries"
        ]

        if any(
            location.get(field) is None
            for field in required_fields
        ):

            skipped_locations.append({
                "location_id": location_id,
                "reason": "Missing planning data."
            })

            continue

        try:

            donor_calibration = calibrate_resource(
                history=location["history"],
                lead_time_days=location["lead_time_days"],
                minimum_required_stock=location[
                    "minimum_required_stock"
                ],
                criticality=location["criticality"],
                forecast_horizon=forecast_horizon,
                max_windows=max_windows
            )

        except ValueError as error:

            skipped_locations.append({
                "location_id": location_id,
                "reason": str(error)
            })

            continue

        calibrated_locations.append({

            "location_id": location_id,

            "available_stock":
                location["available_stock"],

            "daily_forecast":
                donor_calibration["daily_forecast"],

            "safety_stock":
                donor_calibration["safety_stock"],

            "batches":
                location.get("batches", []),

            "expected_deliveries":
                location["expected_deliveries"],

            "calibration_details":
                donor_calibration
        })

    plan = plan_with_forecasts(
        resource_id=resource_id,
        destination_location_id=destination_location_id,
        as_of_date=as_of_date,
        available_stock=available_stock,
        daily_forecast=daily_forecast,
        safety_stock=safety_stock,
        lead_time_days=lead_time_days,
        coverage_days=coverage_days,
        batches=batches,
        expected_deliveries=expected_deliveries,
        donors=calibrated_locations,
        tracks_expiry=tracks_expiry,
        limited_data=calibration["safety_stock_details"]["limited_data"],
        earliest_order_date=earliest_order_date
    )

    # 10. Objedinjeni rezultat

    return {

        "resource_id": resource_id,

        "location_id":
            destination_location_id,

        "forecast": forecasts,

        "calibration": calibration,

        "safety_stock": safety_stock,

        "reorder_point":
            calibration["reorder_point"],

        **plan,

        "skipped_locations": (
            skipped_locations
            + plan["skipped_locations"]
        )
    }


def plan_with_forecasts(
    resource_id,
    destination_location_id,
    as_of_date,
    available_stock,
    daily_forecast,
    safety_stock,
    lead_time_days,
    coverage_days=7,
    batches=None,
    expected_deliveries=None,
    donors=None,
    tracks_expiry=True,
    limited_data=False,
    earliest_order_date=None
):
    """Koraci 3-9 analize: rizik, preraspodela, nabavka i upozorenja,
    za vec kalibrisane predikcije.

    Koristi je analyze_resource (posle kalibracije) i /ml/optimize
    (ugovor 2.0), gde backend salje predikciju i sigurnosnu zalihu
    primaoca i donora napravljene u istom jutarnjem prolazu, pa se
    donori ne kalibrisu ponovo. donors: lista recnika sa
    location_id, available_stock, daily_forecast, safety_stock,
    batches i expected_deliveries.
    """

    batches = batches or []
    expected_deliveries = expected_deliveries or []
    calibrated_locations = donors or []

    # 3. Procena rizika pre bilo kakve akcije

    initial_risk = simulate_inventory(
        as_of_date=as_of_date,
        available_stock=available_stock,
        daily_forecast=daily_forecast,
        safety_stock=safety_stock,
        batches=batches,
        expected_deliveries=expected_deliveries
    )

    recipient = {
        "as_of_date": as_of_date,
        "available_stock": available_stock,
        "daily_forecast": daily_forecast,
        "safety_stock": safety_stock,
        "lead_time_days": lead_time_days,
        "batches": batches,
        "expected_deliveries": expected_deliveries,
        "coverage_days": coverage_days,
        "earliest_order_date": earliest_order_date
    }

    # 5. Kombinovana optimizacija

    redistribution = optimize_redistribution(
        recipient=recipient,
        other_locations=calibrated_locations,
        destination_location_id=destination_location_id,
        tracks_expiry=tracks_expiry
    )

    procurement = redistribution[
        "final_procurement"
    ]

    # 6. Formiranje preporuka

    recommendations = []

    for transfer in redistribution["transfers"]:

        recommendations.append({

            "recommendation_type": "TRANSFER",

            "resource_id": resource_id,

            "source_location_id":
                transfer["source_location_id"],

            "destination_location_id":
                destination_location_id,

            "suggested_quantity":
                transfer["suggested_quantity"],

            "order_by": as_of_date,

            "reason": (
                "Another location can safely "
                "redistribute this resource."
            ),

            "batches": transfer["batches"],

            "donor_remains_safe":
                transfer["donor_remains_safe"]
        })

    if procurement["action"] == "PURCHASE":

        recommendations.append({

            "recommendation_type": "PURCHASE",

            "resource_id": resource_id,

            "destination_location_id":
                destination_location_id,

            "suggested_quantity":
                procurement["suggested_quantity"],

            "order_by":
                procurement["order_by"],

            "expected_arrival":
                procurement["expected_arrival"],

            "safety_stock": safety_stock,

            "urgent": procurement["urgent"],

            "reason": (
                "Additional procurement is needed "
                "to cover predicted demand."
            )
        })

    # 7. Simulacija nakon preporucenih akcija

    final_risk = procurement.get(
        "optimized",
        procurement["baseline"]
    )

    # 8. Procena efekata

    expected_impact = {

        "purchase_quantity_reduction":
            redistribution["purchase_reduction"],

        "unmet_demand_before":
            initial_risk["total_unmet_demand"],

        "unmet_demand_after":
            final_risk["total_unmet_demand"],

        "unmet_demand_reduction": round(
            initial_risk["total_unmet_demand"]
            - final_risk["total_unmet_demand"], 2
        ),

        "expired_quantity_before":
            initial_risk["total_expired_quantity"],

        "expired_quantity_after":
            final_risk["total_expired_quantity"],

        "total_redistributed":
            redistribution["total_transferred"]
    }

    # 9. Upozorenja

    warnings = []

    if limited_data:

        warnings.append(
            "Limited historical data for reliable "
            "safety stock estimation."
        )

    if (
        procurement.get("urgent", False)
        or procurement["action"] == "URGENT_REVIEW"
    ):

        warnings.append(
            "Regular procurement may arrive too late. "
            "Urgent human review required."
        )

    if procurement.get("coverage_truncated", False):

        warnings.append(
            "Forecast horizon does not cover "
            "the entire procurement coverage period."
        )

    if final_risk["first_shortage_date"] is not None:

        warnings.append(
            "Shortage risk remains after "
            "the proposed actions."
        )

    if final_risk["first_below_safety_date"] is not None:

        warnings.append(
            "Safety stock risk remains within "
            "the forecast horizon."
        )

    return {

        "initial_risk": initial_risk,

        "final_risk": final_risk,

        "recommendations": recommendations,

        "expected_impact": expected_impact,

        "redistribution": redistribution,

        "procurement": procurement,

        "warnings": warnings,

        "skipped_locations":
            redistribution["skipped_locations"]
    }

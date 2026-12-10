"""Enumerations shared by models, schemas and services.

Stored in the database as VARCHAR with a CHECK constraint (non-native enums), so adding a value
later is a small Alembic migration instead of an ALTER TYPE.
"""

from enum import StrEnum

from sqlalchemy import Enum as SAEnum


def db_enum(enum_cls: type[StrEnum], name: str) -> SAEnum:
    return SAEnum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class ResourceCategory(StrEnum):
    MEDICINE = "MEDICINE"
    MEDICAL_EQUIPMENT = "MEDICAL_EQUIPMENT"


# Categories whose stock must be tracked per batch (with expiry date).
BATCH_TRACKED_CATEGORIES = {ResourceCategory.MEDICINE}


def requires_batches(category: ResourceCategory) -> bool:
    return category in BATCH_TRACKED_CATEGORIES


class LocationType(StrEnum):
    CENTRAL_WAREHOUSE = "CENTRAL_WAREHOUSE"
    PHARMACY = "PHARMACY"
    WARD = "WARD"
    STORAGE = "STORAGE"
    OTHER = "OTHER"


class EquipmentStatus(StrEnum):
    OPERATIONAL = "OPERATIONAL"
    MAINTENANCE = "MAINTENANCE"
    OUT_OF_SERVICE = "OUT_OF_SERVICE"
    RETIRED = "RETIRED"


class MovementType(StrEnum):
    RECEIPT = "RECEIPT"
    CONSUMPTION = "CONSUMPTION"
    TRANSFER_IN = "TRANSFER_IN"
    TRANSFER_OUT = "TRANSFER_OUT"
    ADJUSTMENT = "ADJUSTMENT"
    RETURN = "RETURN"


class ConsumptionSource(StrEnum):
    INVENTORY_MOVEMENT = "INVENTORY_MOVEMENT"  # recorded through POST /inventory/consumption
    SYNTHETIC_SEED = "SYNTHETIC_SEED"  # synthetic demo history created by the seed script


class DeliveryStatus(StrEnum):
    PENDING = "PENDING"
    IN_TRANSIT = "IN_TRANSIT"
    RECEIVED = "RECEIVED"
    DELAYED = "DELAYED"
    CANCELLED = "CANCELLED"


OPEN_DELIVERY_STATUSES = {DeliveryStatus.PENDING, DeliveryStatus.IN_TRANSIT, DeliveryStatus.DELAYED}


class PurchaseOrderStatus(StrEnum):
    DRAFT = "DRAFT"
    ORDERED = "ORDERED"
    PARTIALLY_RECEIVED = "PARTIALLY_RECEIVED"
    RECEIVED = "RECEIVED"
    CANCELLED = "CANCELLED"


class AlertType(StrEnum):
    PREDICTED_SHORTAGE = "PREDICTED_SHORTAGE"
    EXPIRING_SOON = "EXPIRING_SOON"
    EXCESS_STOCK = "EXCESS_STOCK"
    SUPPLIER_DELAY = "SUPPLIER_DELAY"
    DEMAND_SPIKE = "DEMAND_SPIKE"
    INSUFFICIENT_CAPACITY = "INSUFFICIENT_CAPACITY"
    LOW_STOCK = "LOW_STOCK"


class AlertSeverity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class AlertStatus(StrEnum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


class AlertSource(StrEnum):
    RULE = "RULE"  # raised by backend business rules
    ML = "ML"  # raised from ML component output


class RecommendationType(StrEnum):
    PURCHASE = "PURCHASE"
    TRANSFER = "TRANSFER"


class RecommendationStatus(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    MODIFIED = "MODIFIED"
    REJECTED = "REJECTED"
    COMPLETED = "COMPLETED"
    SUPERSEDED = "SUPERSEDED"  # replaced by a newer optimization run for the same resource + destination


class ForecastFrequency(StrEnum):
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"


class JobTrigger(StrEnum):
    SCHEDULED = "SCHEDULED"  # the daily run (on time or caught up at startup)
    MANUAL = "MANUAL"  # "Refresh all recommendations" clicked by a person


class JobStatus(StrEnum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"  # every pair processed
    PARTIAL = "PARTIAL"  # finished, but some pairs failed (see summary)
    FAILED = "FAILED"  # the job itself failed (e.g. database unavailable); the daily run is retried


class UserRole(StrEnum):
    ADMIN = "ADMIN"
    LOCAL_USER = "LOCAL_USER"


class PurchaseRequestStatus(StrEnum):
    SUBMITTED = "SUBMITTED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class NotificationType(StrEnum):
    NEW_ALERT = "NEW_ALERT"
    ORDER_REQUEST = "ORDER_REQUEST"
    REQUEST_APPROVED = "REQUEST_APPROVED"
    REQUEST_REJECTED = "REQUEST_REJECTED"
    REQUEST_CANCELLED = "REQUEST_CANCELLED"
    NEW_RECOMMENDATIONS = "NEW_RECOMMENDATIONS"


class Criticality(StrEnum):
    """How critical a resource is at a location; the ML maps it to an illustrative service-level target."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class LeadTimeSource(StrEnum):
    """Where a planning lead time comes from. SUPPLIER_OFFER_ESTIMATE is a temporary, optimistic stand-in."""

    INSTITUTION = "INSTITUTION"
    HISTORICAL_ESTIMATE = "HISTORICAL_ESTIMATE"
    SUPPLIER_OFFER_ESTIMATE = "SUPPLIER_OFFER_ESTIMATE"

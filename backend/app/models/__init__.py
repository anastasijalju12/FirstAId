"""Import every model so Base.metadata is complete (Alembic autogenerate, mappers)."""

from app.models.alert import Alert
from app.models.batch import Batch
from app.models.consumption import ConsumptionRecord
from app.models.forecast import Forecast, ForecastRunRecord
from app.models.inventory import InventoryBalance
from app.models.job_run import JobRun
from app.models.location import Location
from app.models.medical_equipment import MedicalEquipment
from app.models.medicine import Medicine
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.planning_policy import PlanningPolicy
from app.models.procurement import ExpectedDelivery, PurchaseOrder, PurchaseOrderItem
from app.models.purchase_request import PurchaseRequest
from app.models.recommendation import OptimizationRun, Recommendation
from app.models.resource import Resource
from app.models.stock_movement import StockMovement
from app.models.supplier import Supplier, SupplierOffer
from app.models.user import LoginAttempt, User

__all__ = [
    "Alert",
    "Batch",
    "ConsumptionRecord",
    "ExpectedDelivery",
    "Forecast",
    "ForecastRunRecord",
    "InventoryBalance",
    "JobRun",
    "Location",
    "LoginAttempt",
    "MedicalEquipment",
    "Medicine",
    "Notification",
    "PurchaseRequest",
    "OptimizationRun",
    "Organization",
    "PlanningPolicy",
    "PurchaseOrder",
    "PurchaseOrderItem",
    "Recommendation",
    "Resource",
    "StockMovement",
    "Supplier",
    "SupplierOffer",
    "User",
]

from pydantic import BaseModel

from app.models.enums import ResourceCategory
from app.schemas.alerts import AlertRead
from app.schemas.forecasts import ForecastRun
from app.schemas.inventory import ExpiringItem, MovementRead
from app.schemas.procurement import DeliveryRead
from app.schemas.recommendations import RecommendationRead


class CategoryStock(BaseModel):
    category: ResourceCategory
    active_resources: int
    total_quantity: int
    total_available: int


class ShortageRisk(BaseModel):
    resource_id: int
    resource_name: str
    location_id: int | None
    location_name: str | None
    available_quantity: int | None
    reason: str
    alert_id: int


class AttentionCounts(BaseModel):
    """What waits for a person: drives the "Needs attention" section and the navigation badge."""

    open_alerts: int  # status OPEN (acknowledging an alert takes it off this count)
    urgent_open_alerts: int  # OPEN and CRITICAL or HIGH
    acknowledged_alerts: int
    pending_recommendations: int  # PENDING or MODIFIED: waiting for a decision
    total: int  # open_alerts + pending_recommendations (badge of the alerts page)
    submitted_requests: int = 0  # admin: order requests waiting for approval (badge of the order requests page)


class DashboardSummary(BaseModel):
    active_resources: int
    by_category: list[CategoryStock]
    total_stock_quantity: int
    total_stock_value: float | None
    currency: str
    stock_lines_without_price: int
    open_alerts: int
    open_alerts_by_severity: dict[str, int]
    pending_purchase_recommendations: int
    pending_transfer_recommendations: int
    open_purchase_orders: int
    open_deliveries: int
    shortage_risks: list[ShortageRisk]
    expiring_soon: list[ExpiringItem]
    recent_movements: list[MovementRead]
    attention: AttentionCounts
    recent_alerts: list[AlertRead]  # unresolved: OPEN before ACKNOWLEDGED, then by severity, newest first
    pending_recommendations: list[RecommendationRead]
    latest_forecasts: list[ForecastRun]


class LocationDashboard(BaseModel):
    """Dashboard of a local user: one location, no prices, forecasts or recommendations."""

    location_id: int
    location_name: str
    attention: AttentionCounts
    resources_in_stock: int
    total_stock_quantity: int
    alerts: list[AlertRead]
    open_deliveries: list[DeliveryRead]
    expiring_soon: list[ExpiringItem]
    recent_movements: list[MovementRead]

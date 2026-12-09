from pydantic import BaseModel

from app.models.enums import ResourceCategory
from app.schemas.alerts import AlertRead
from app.schemas.forecasts import ForecastRun
from app.schemas.inventory import ExpiringItem, MovementRead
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
    recent_alerts: list[AlertRead]
    pending_recommendations: list[RecommendationRead]
    latest_forecasts: list[ForecastRun]

from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.models.enums import Criticality, LeadTimeSource, ResourceCategory
from app.schemas.common import ORMModel


class PlanningPolicyWrite(BaseModel):
    """Create or replace the policy row of (resource, location); location_id null = the resource-wide default.
    A null field is unknown at this level (a location row then inherits the resource default)."""

    resource_id: int
    location_id: int | None = None
    criticality: Criticality | None = None
    minimum_required_stock: int | None = Field(default=None, ge=0)
    coverage_days: int | None = Field(default=None, ge=1, le=30)
    lead_time_days: int | None = Field(default=None, ge=1, le=30)
    lead_time_source: LeadTimeSource | None = None
    note: str | None = Field(default=None, max_length=1000)
    version: int | None = Field(default=None, description="Optimistic locking: the version you edited.")

    @model_validator(mode="after")
    def _lead_time_source(self) -> "PlanningPolicyWrite":
        if self.lead_time_days is not None and self.lead_time_source is None:
            raise ValueError("Say where the lead time comes from (lead_time_source)")
        if self.lead_time_days is None:
            self.lead_time_source = None
        return self


class PlanningPolicyRead(ORMModel):
    id: int
    version: int
    resource_id: int
    resource_name: str
    location_id: int | None
    location_name: str | None
    criticality: Criticality | None
    minimum_required_stock: int | None
    coverage_days: int | None
    lead_time_days: int | None
    lead_time_source: LeadTimeSource | None
    is_synthetic: bool
    note: str | None
    updated_at: datetime
    updated_by_name: str | None


class PolicyValue(BaseModel):
    value: int | str | None
    source: str | None = Field(description="LOCATION, RESOURCE or null (unknown)")


class EffectivePolicy(BaseModel):
    """The policy the planner uses for one (resource, location): location values over resource defaults."""

    resource_id: int
    resource_name: str
    category: ResourceCategory
    location_id: int
    location_name: str
    supported: bool = Field(description="False for reusable equipment: not planned by the ML component.")
    tracks_expiry: bool
    criticality: PolicyValue
    minimum_required_stock: PolicyValue
    coverage_days: PolicyValue
    lead_time_days: PolicyValue
    lead_time_source: LeadTimeSource | None
    is_synthetic: bool
    missing: list[str] = Field(description="Fields still unknown; the pair gets a forecast only, no recommendation.")
    warnings: list[str]
    complete: bool
    default_policy_id: int | None
    default_policy_version: int | None
    location_policy_id: int | None
    location_policy_version: int | None


class LeadTimeEstimate(BaseModel):
    resource_id: int
    lead_time_days: int | None
    supplier_count: int
    note: str

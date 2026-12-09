from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.models.enums import EquipmentStatus, ResourceCategory
from app.schemas.common import ORMModel


class MedicineDetails(ORMModel):
    active_ingredient: str = Field(min_length=1, max_length=200)
    strength: str = Field(min_length=1, max_length=64)
    pharmaceutical_form: str = Field(min_length=1, max_length=64)
    atc_code: str | None = Field(default=None, max_length=16, pattern=r"^[A-Z][0-9]{2}([A-Z]([A-Z]([0-9]{2})?)?)?$")


class EquipmentDetails(ORMModel):
    manufacturer: str = Field(min_length=1, max_length=200)
    model: str = Field(min_length=1, max_length=200)
    serial_number: str | None = Field(default=None, max_length=100)
    capacity: str | None = Field(default=None, max_length=100)
    equipment_status: EquipmentStatus = EquipmentStatus.OPERATIONAL


class ResourceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=64)
    category: ResourceCategory
    unit: str = Field(min_length=1, max_length=32)
    description: str | None = None
    is_active: bool = True
    medicine: MedicineDetails | None = None
    medical_equipment: EquipmentDetails | None = None

    @model_validator(mode="after")
    def _details_match_category(self) -> "ResourceCreate":
        if self.category == ResourceCategory.MEDICINE:
            if self.medicine is None:
                raise ValueError("'medicine' details are required for category MEDICINE")
            if self.medical_equipment is not None:
                raise ValueError("'medical_equipment' details are not allowed for category MEDICINE")
        elif self.category == ResourceCategory.MEDICAL_EQUIPMENT:
            if self.medical_equipment is None:
                raise ValueError("'medical_equipment' details are required for category MEDICAL_EQUIPMENT")
            if self.medicine is not None:
                raise ValueError("'medicine' details are not allowed for category MEDICAL_EQUIPMENT")
        return self


class ResourceUpdate(BaseModel):
    """Fields left out are not changed. Category cannot be changed."""

    version: int | None = Field(default=None, description="The version you read; if it changed meanwhile, 409.")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, min_length=1, max_length=64)
    unit: str | None = Field(default=None, min_length=1, max_length=32)
    description: str | None = None
    is_active: bool | None = None
    medicine: MedicineDetails | None = None
    medical_equipment: EquipmentDetails | None = None


class ResourceRead(ORMModel):
    version: int = 1
    id: int
    name: str
    code: str
    category: ResourceCategory
    unit: str
    description: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
    category_code: str | None
    medicine: MedicineDetails | None = None
    medical_equipment: EquipmentDetails | None = None

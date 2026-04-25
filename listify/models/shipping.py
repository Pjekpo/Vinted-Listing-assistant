"""
Shipping-related models.
"""
from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class ShippingOption(BaseModel):
    service: str = Field(..., description="Shipping service name")
    cost: float = Field(..., description="Cost for this shipping option")
    currency: str = Field(..., description="Currency code")
    carrier: str | None = Field(default=None, description="Carrier name")
    estimated_days: int | None = Field(default=None, description="Estimated delivery days")
    international: bool = Field(default=False, description="Whether this option is international")

    @field_validator("cost")
    @classmethod
    def cost_positive(cls, value: float) -> float:
        if value < 0:
            raise ValueError("Shipping cost must be non-negative")
        return value

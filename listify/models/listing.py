"""
Listing schema and validation.
"""
from __future__ import annotations

from enum import Enum
from typing import Dict, List

from pydantic import BaseModel, Field, field_validator, model_validator

from .media import Media, dedupe_media
from .shipping import ShippingOption
from ..services.currency import is_supported_currency


class Condition(str, Enum):
    new_with_tags = "new_with_tags"
    new_without_tags = "new_without_tags"
    new_with_defects = "new_with_defects"
    excellent = "excellent"
    good = "good"
    fair = "fair"
    poor = "poor"


class Location(BaseModel):
    city: str | None = None
    state: str | None = None
    country: str | None = None
    postal_code: str | None = None


class Listing(BaseModel):
    title: str = Field(..., description="Listing title")
    description: str = Field(..., description="Listing description")
    category: str = Field(..., description="Unified category key")
    condition: Condition
    brand: str | None = None
    size: str | None = None
    color: str | None = None
    gender: str | None = None
    material: str | None = None
    tags: List[str] = Field(default_factory=list)
    price: float
    currency: str = Field(..., min_length=3, max_length=3)
    quantity: int = Field(default=1, ge=1)
    sku: str | None = None
    barcode: str | None = None
    shipping_options: List[ShippingOption] = Field(default_factory=list)
    returns_policy: str | None = None
    location: Location | None = None
    images: List[Media] = Field(default_factory=list)
    video_urls: List[str] = Field(default_factory=list)
    attributes: Dict[str, str | int | float | bool] = Field(
        default_factory=dict, description="Platform-specific additional attributes"
    )

    @field_validator("title")
    @classmethod
    def title_length(cls, value: str) -> str:
        if not (5 <= len(value) <= 80):
            raise ValueError("Title must be between 5 and 80 characters")
        return value

    @field_validator("description")
    @classmethod
    def description_length(cls, value: str) -> str:
        if len(value) > 5000:
            raise ValueError("Description exceeds 5000 characters")
        return value

    @field_validator("price")
    @classmethod
    def price_positive(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("Price must be greater than 0")
        return value

    @field_validator("currency")
    @classmethod
    def currency_supported(cls, value: str) -> str:
        if not is_supported_currency(value):
            raise ValueError(f"Unsupported currency: {value}")
        return value.upper()

    @model_validator(mode="after")
    def check_images(self) -> "Listing":
        if not self.images:
            raise ValueError("At least one image is required")
        self.images = dedupe_media(self.images)
        return self

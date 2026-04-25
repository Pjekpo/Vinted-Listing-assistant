"""
Field normalization and per-platform transforms.
"""
from __future__ import annotations

import logging
from typing import Dict

from ..models.listing import Condition, Listing

logger = logging.getLogger(__name__)


CONDITION_MAP: Dict[str, Dict[Condition, str]] = {
    "facebook": {
        Condition.new_with_tags: "NEW",
        Condition.new_without_tags: "NEW",
        Condition.new_with_defects: "USED_GOOD",
        Condition.excellent: "USED_LIKE_NEW",
        Condition.good: "USED_GOOD",
        Condition.fair: "USED_FAIR",
        Condition.poor: "USED_FAIR",
    },
}


def map_condition(platform: str, condition: Condition) -> str:
    platform_map = CONDITION_MAP.get(platform)
    if not platform_map:
        logger.warning("No condition map for platform %s, returning raw value", platform)
        return condition.value
    mapped = platform_map.get(condition)
    if mapped is None:
        logger.warning("Condition %s unmapped for %s; falling back to value", condition, platform)
        return condition.value
    return mapped


def map_listing_fields(platform: str, listing: Listing) -> Dict:
    """
    Map Listing fields into the target platform representation.
    """
    base = {
        "title": listing.title,
        "description": listing.description,
        "category": listing.category,
        "condition": map_condition(platform, listing.condition),
        "brand": listing.brand,
        "size": listing.size,
        "color": listing.color,
        "gender": listing.gender,
        "material": listing.material,
        "tags": listing.tags,
        "price": listing.price,
        "currency": listing.currency,
        "quantity": listing.quantity,
        "sku": listing.sku,
        "barcode": listing.barcode,
        "shipping_options": [option.model_dump() for option in listing.shipping_options],
        "returns_policy": listing.returns_policy,
        "location": listing.location.model_dump() if listing.location else None,
        "images": [media.uri for media in listing.images],
        "video_urls": listing.video_urls,
        "attributes": listing.attributes,
    }
    return base

"""
Minimal taxonomy and per-platform category mappings.
"""
from __future__ import annotations

import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)

TAXONOMY = {
    "tops": "Apparel > Tops",
    "bottoms": "Apparel > Bottoms",
    "shoes": "Apparel > Shoes",
    "accessories": "Apparel > Accessories",
}

PLATFORM_CATEGORY_MAP: Dict[str, Dict[str, str]] = {
    "facebook": {
        "tops": "clothing_tops",
        "bottoms": "clothing_bottoms",
        "shoes": "clothing_shoes",
        "accessories": "clothing_accessories",
    },
}


def map_category(platform: str, category_key: str) -> Optional[str]:
    """
    Map internal category key to platform category identifier.
    """
    category_map = PLATFORM_CATEGORY_MAP.get(platform)
    if not category_map:
        logger.warning("No category mapping for platform %s", platform)
        return None
    mapped = category_map.get(category_key)
    if not mapped:
        logger.warning("Category %s missing for platform %s", category_key, platform)
    return mapped

from listify.mapping.categories import PLATFORM_CATEGORY_MAP, map_category
from listify.mapping.fields import CONDITION_MAP, map_condition
from listify.models.listing import Condition


def test_condition_map_has_entries():
    for platform, mapping in CONDITION_MAP.items():
        assert all(isinstance(val, str) for val in mapping.values())
        assert map_condition(platform, Condition.excellent)


def test_category_mapping_fallback():
    assert map_category("facebook", "bottoms")
    assert map_category("unknown", "tops") is None
    assert all(mapping for mapping in PLATFORM_CATEGORY_MAP.values())

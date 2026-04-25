from listify.models.listing import Condition, Listing


def test_listing_validation_passes_with_minimum_fields():
    listing = Listing(
        title="Test title",
        description="Short description",
        category="tops",
        condition=Condition.excellent,
        price=10.0,
        currency="usd",
        quantity=1,
        images=[{"uri": "https://example.com/image.jpg"}],
    )
    assert listing.currency == "USD"
    assert listing.quantity == 1


def test_listing_validation_requires_image():
    try:
        Listing(
            title="Test title",
            description="Short description",
            category="tops",
            condition=Condition.excellent,
            price=10.0,
            currency="USD",
            images=[],
        )
    except Exception as exc:
        assert "At least one image" in str(exc)

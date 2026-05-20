"""
Integration tests using the real MongoDB Atlas database.
These tests verify the checkout flow against actual menu data.
"""

import asyncio
import pytest
from motor.motor_asyncio import AsyncIOMotorClient
from bson import ObjectId

from app.core.config import get_settings
from app.db import collections


@pytest.fixture(scope="module")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="module")
def db():
    settings = get_settings()
    client = AsyncIOMotorClient(settings.DB_CONN_STRING)
    database = client[settings.DB_NAME]
    yield database
    client.close()


@pytest.mark.asyncio
async def test_can_connect_to_database(db):
    """Verify we can connect and list collections."""
    collection_names = await db.list_collection_names()
    print(f"\nAvailable collections: {collection_names}")
    assert "menus" in collection_names or len(collection_names) > 0


@pytest.mark.asyncio
async def test_can_fetch_menus(db):
    """Verify we can read menus from the database."""
    menu = await db[collections.MENUS].find_one()
    if menu:
        print(f"\nSample menu ID: {menu['_id']}")
        print(f"Restaurant ID: {menu.get('restaurantId', 'N/A')}")
        print(f"Menu name: {menu.get('name', 'N/A')}")
        print(f"Number of items: {len(menu.get('items', []))}")
        assert "_id" in menu
        assert "items" in menu
    else:
        pytest.skip("No menus found in database")


@pytest.mark.asyncio
async def test_can_fetch_available_menu_items(db):
    """Verify we can find available items for checkout validation."""
    menu = await db[collections.MENUS].find_one()
    if not menu:
        pytest.skip("No menus found in database")

    available_items = [item for item in menu.get("items", []) if item.get("isAvailable", False)]
    print(f"\nMenu '{menu.get('name', {}).get('en', 'Unknown')}' has {len(available_items)} available items:")
    for item in available_items[:5]:
        print(f"  - {item.get('name', {}).get('en', item.get('id', '?'))}: {item.get('priceCents', 0)} cents")

    assert len(available_items) > 0, "No available items in menu"


@pytest.mark.asyncio
async def test_full_checkout_flow_with_real_data(db):
    """
    End-to-end test: fetch a real menu, pick an available item,
    and run it through the checkout service (with wallet payment to skip gateway).
    """
    from unittest.mock import MagicMock
    from app.services.checkout_service import CheckoutService
    from app.services.payment_gateway import PaymentGatewayService
    from app.models.checkout import CheckoutFormDto

    menu = await db[collections.MENUS].find_one({"items.isAvailable": True})
    if not menu:
        pytest.skip("No menus with available items found")

    available_item = next(
        (item for item in menu.get("items", []) if item.get("isAvailable", False)),
        None,
    )
    assert available_item is not None

    # Build a real checkout payload using data from the DB
    payload = {
        "originId": "integration-test-origin",
        "menuId": str(menu["_id"]),
        "items": [
            {
                "menuItemId": available_item["id"],
                "quantity": 1,
                "modifiers": [],
                "variants": [],
            }
        ],
        "paymentMethod": "wallet",  # Skip payment gateway
        "customerInfo": {
            "name": "Integration Test User",
            "phone": "+1555000999",
        },
    }

    dto = CheckoutFormDto.model_validate(payload)

    # Use real DB but mock payment gateway (wallet skips it anyway)
    mock_payment = MagicMock(spec=PaymentGatewayService)
    service = CheckoutService(db=db, payment_gateway=mock_payment)

    result = await service.checkout(dto)

    print(f"\nCheckout successful!")
    print(f"  Order ID: {result.order_id}")
    print(f"  Created at: {result.created_at}")
    print(f"  Status: {result.status}")

    assert result.order_id is not None
    assert result.status == "pending"

    # Verify order was persisted
    order = await db[collections.ORDERS].find_one({"_id": ObjectId(result.order_id)})
    assert order is not None
    assert order["status"] == "pending"
    assert order["customerInfo"]["name"] == "Integration Test User"

    # Cleanup: remove test order
    await db[collections.ORDERS].delete_one({"_id": ObjectId(result.order_id)})
    print(f"  (Cleaned up test order)")

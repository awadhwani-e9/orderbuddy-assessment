"""
Tests for the checkout endpoint.
Demonstrates testability via FastAPI dependency overrides (mirrors NestJS DI mocking).
"""

import pytest
from unittest.mock import AsyncMock, MagicMock
from bson import ObjectId
from fastapi.testclient import TestClient

from app.core.dependencies import get_checkout_service
from app.main import app
from app.services.checkout_service import CheckoutService
from app.services.payment_gateway import PaymentGatewayService, PaymentResult, PaymentStatus


def _mock_checkout_service():
    """Creates a mock CheckoutService for tests that don't need real DB."""
    mock_db = MagicMock()
    mock_payment = MagicMock(spec=PaymentGatewayService)
    return CheckoutService(db=mock_db, payment_gateway=mock_payment)


@pytest.fixture(autouse=True)
def override_dependencies():
    """Override the service dependency for all tests so we never hit the real DB."""
    app.dependency_overrides[get_checkout_service] = _mock_checkout_service
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def valid_checkout_payload():
    return {
        "originId": "origin-123",
        "menuId": str(ObjectId()),
        "items": [
            {
                "menuItemId": "item-1",
                "quantity": 2,
                "modifiers": [],
                "variants": [],
            }
        ],
        "paymentMethod": "card",
        "customerInfo": {
            "name": "John Doe",
            "phone": "+1234567890",
        },
    }


@pytest.fixture
def mock_menu_doc():
    return {
        "_id": ObjectId(),
        "restaurantId": "rest-1",
        "locationId": ObjectId(),
        "name": {"en": "Lunch Menu"},
        "salesTax": 8.5,
        "items": [
            {
                "id": "item-1",
                "name": {"en": "Burger"},
                "priceCents": 999,
                "isAvailable": True,
                "variants": [],
                "modifiers": [],
                "stationTags": ["kitchen"],
            },
            {
                "id": "item-unavailable",
                "name": {"en": "Seasonal Salad"},
                "priceCents": 799,
                "isAvailable": False,
                "variants": [],
                "modifiers": [],
                "stationTags": ["kitchen"],
            },
        ],
    }


class TestCheckoutValidation:
    """Test Pydantic validation on the request body."""

    def test_missing_origin_id_returns_422(self, client):
        payload = {
            "menuId": str(ObjectId()),
            "items": [{"menuItemId": "x", "quantity": 1}],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test"},
        }
        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 422

    def test_empty_items_returns_422(self, client):
        payload = {
            "originId": "origin-1",
            "menuId": str(ObjectId()),
            "items": [],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test"},
        }
        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 422

    def test_invalid_payment_method_returns_422(self, client):
        payload = {
            "originId": "origin-1",
            "menuId": str(ObjectId()),
            "items": [{"menuItemId": "x", "quantity": 1}],
            "paymentMethod": "bitcoin",
            "customerInfo": {"name": "Test"},
        }
        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 422

    def test_quantity_must_be_positive(self, client):
        payload = {
            "originId": "origin-1",
            "menuId": str(ObjectId()),
            "items": [{"menuItemId": "x", "quantity": 0}],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test"},
        }
        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 422

    def test_missing_customer_name_returns_422(self, client):
        payload = {
            "originId": "origin-1",
            "menuId": str(ObjectId()),
            "items": [{"menuItemId": "x", "quantity": 1}],
            "paymentMethod": "card",
            "customerInfo": {"name": ""},
        }
        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 422


class TestMenuItemAvailabilityValidation:
    """Test that unavailable items are rejected during checkout."""

    def test_unavailable_item_rejected(self, client, mock_menu_doc):
        mock_db = MagicMock()
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(return_value=mock_menu_doc)
        mock_collection.insert_one = AsyncMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)

        mock_payment = MagicMock(spec=PaymentGatewayService)
        mock_payment.charge = AsyncMock(
            return_value=PaymentResult(status=PaymentStatus.SUCCESS, transaction_id="txn-1")
        )

        app.dependency_overrides[get_checkout_service] = lambda: CheckoutService(
            db=mock_db, payment_gateway=mock_payment
        )

        payload = {
            "originId": "origin-1",
            "menuId": str(mock_menu_doc["_id"]),
            "items": [{"menuItemId": "item-unavailable", "quantity": 1}],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test User"},
        }

        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 422
        assert "unavailable" in response.json()["detail"].lower()

    def test_nonexistent_item_rejected(self, client, mock_menu_doc):
        mock_db = MagicMock()
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(return_value=mock_menu_doc)
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)

        mock_payment = MagicMock(spec=PaymentGatewayService)

        app.dependency_overrides[get_checkout_service] = lambda: CheckoutService(
            db=mock_db, payment_gateway=mock_payment
        )

        payload = {
            "originId": "origin-1",
            "menuId": str(mock_menu_doc["_id"]),
            "items": [{"menuItemId": "item-does-not-exist", "quantity": 1}],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test User"},
        }

        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 422
        assert "does not exist" in response.json()["detail"].lower()

    def test_available_item_accepted(self, client, mock_menu_doc):
        mock_db = MagicMock()
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(return_value=mock_menu_doc)
        mock_collection.insert_one = AsyncMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)

        mock_payment = MagicMock(spec=PaymentGatewayService)
        mock_payment.charge = AsyncMock(
            return_value=PaymentResult(status=PaymentStatus.SUCCESS, transaction_id="txn-1")
        )

        app.dependency_overrides[get_checkout_service] = lambda: CheckoutService(
            db=mock_db, payment_gateway=mock_payment
        )

        payload = {
            "originId": "origin-1",
            "menuId": str(mock_menu_doc["_id"]),
            "items": [{"menuItemId": "item-1", "quantity": 1}],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test User", "phone": "+1555000111"},
        }

        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 201
        data = response.json()
        assert "orderId" in data
        assert data["status"] == "pending"


class TestPaymentCircuitBreaker:
    """Test that payment failures trigger appropriate error responses."""

    def test_payment_failure_returns_402(self, client, mock_menu_doc):
        mock_db = MagicMock()
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(return_value=mock_menu_doc)
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)

        mock_payment = MagicMock(spec=PaymentGatewayService)
        mock_payment.charge = AsyncMock(
            return_value=PaymentResult(
                status=PaymentStatus.FAILED,
                error_message="Card declined",
            )
        )

        app.dependency_overrides[get_checkout_service] = lambda: CheckoutService(
            db=mock_db, payment_gateway=mock_payment
        )

        payload = {
            "originId": "origin-1",
            "menuId": str(mock_menu_doc["_id"]),
            "items": [{"menuItemId": "item-1", "quantity": 1}],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test"},
        }

        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 402

    def test_circuit_open_returns_402(self, client, mock_menu_doc):
        mock_db = MagicMock()
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(return_value=mock_menu_doc)
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)

        mock_payment = MagicMock(spec=PaymentGatewayService)
        mock_payment.charge = AsyncMock(
            return_value=PaymentResult(
                status=PaymentStatus.CIRCUIT_OPEN,
                error_message="Payment service temporarily unavailable",
            )
        )

        app.dependency_overrides[get_checkout_service] = lambda: CheckoutService(
            db=mock_db, payment_gateway=mock_payment
        )

        payload = {
            "originId": "origin-1",
            "menuId": str(mock_menu_doc["_id"]),
            "items": [{"menuItemId": "item-1", "quantity": 1}],
            "paymentMethod": "card",
            "customerInfo": {"name": "Test"},
        }

        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 402

    def test_wallet_skips_payment_gateway(self, client, mock_menu_doc):
        mock_db = MagicMock()
        mock_collection = MagicMock()
        mock_collection.find_one = AsyncMock(return_value=mock_menu_doc)
        mock_collection.insert_one = AsyncMock()
        mock_db.__getitem__ = MagicMock(return_value=mock_collection)

        mock_payment = MagicMock(spec=PaymentGatewayService)

        app.dependency_overrides[get_checkout_service] = lambda: CheckoutService(
            db=mock_db, payment_gateway=mock_payment
        )

        payload = {
            "originId": "origin-1",
            "menuId": str(mock_menu_doc["_id"]),
            "items": [{"menuItemId": "item-1", "quantity": 1}],
            "paymentMethod": "wallet",
            "customerInfo": {"name": "Test"},
        }

        response = client.post("/order-app/checkout", json=payload)
        assert response.status_code == 201
        mock_payment.charge.assert_not_called()

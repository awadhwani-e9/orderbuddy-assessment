"""
Pydantic models for the checkout endpoint.
Mirrors the NestJS CheckoutFormDto / OrderConfirmationDto contracts.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class PaymentMethod(str, Enum):
    CARD = "card"
    WALLET = "wallet"


class OrderStatus(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    READY = "ready"
    PICKED_UP = "picked_up"
    CANCELLED = "cancelled"


# --- Request Models ---


class CartItemModifierOption(BaseModel):
    id: str


class CartItemModifier(BaseModel):
    id: str
    options: list[CartItemModifierOption] = Field(default_factory=list)


class CartItemVariant(BaseModel):
    id: str


class CartItemInput(BaseModel):
    """Represents a single item in the checkout cart."""

    menu_item_id: str = Field(..., alias="menuItemId")
    quantity: int = Field(..., gt=0)
    modifiers: list[CartItemModifier] = Field(default_factory=list)
    variants: list[CartItemVariant] = Field(default_factory=list)
    notes: str | None = None

    model_config = {"populate_by_name": True}


class CustomerInfoDto(BaseModel):
    name: str = Field(..., min_length=1)
    phone: str | None = None


class CheckoutFormDto(BaseModel):
    """
    Request body for POST /order-app/checkout.
    Strict contract fidelity with the NestJS Swagger spec.
    """

    origin_id: str = Field(..., alias="originId", min_length=1)
    menu_id: str = Field(..., alias="menuId", min_length=1)
    items: list[CartItemInput] = Field(..., min_length=1)
    payment_method: PaymentMethod = Field(..., alias="paymentMethod")
    customer_info: CustomerInfoDto = Field(..., alias="customerInfo")

    model_config = {"populate_by_name": True}

    @field_validator("items")
    @classmethod
    def items_must_not_be_empty(cls, v: list[CartItemInput]) -> list[CartItemInput]:
        if not v:
            raise ValueError("At least one item is required for checkout")
        return v


# --- Response Models ---


class OrderConfirmationDto(BaseModel):
    """Response body returned after a successful checkout."""

    order_id: str = Field(..., alias="orderId")
    created_at: str = Field(..., alias="createdAt")
    estimated_ready_at: str | None = Field(None, alias="estimatedReadyAt")
    status: Literal["pending", "accepted", "ready"] = "pending"

    model_config = {"populate_by_name": True, "by_alias": True}


class OrderStatusDto(BaseModel):
    """Response body for GET /order-app/orders/{orderId}/status."""

    order_id: str = Field(..., alias="orderId")
    status: OrderStatus
    updated_at: str = Field(..., alias="updatedAt")

    model_config = {"populate_by_name": True, "by_alias": True}

"""
Checkout service – the core business logic for processing orders.

Responsibilities:
- Validate cart items against the live menu (availability, modifiers, variants)
- Calculate prices server-side from menu source-of-truth
- Integrate with the payment gateway (with retry/circuit-breaker)
- Persist the order to MongoDB
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from bson import ObjectId
from fastapi import HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.db import collections
from app.models.checkout import (
    CartItemInput,
    CheckoutFormDto,
    OrderConfirmationDto,
    PaymentMethod,
)
from app.models.menu import Menu, MenuItem, MenuModifier
from app.services.payment_gateway import (
    PaymentGatewayService,
    PaymentResult,
    PaymentStatus,
)

logger = logging.getLogger(__name__)


class MenuValidationError(HTTPException):
    """Raised when cart items fail validation against the menu."""

    def __init__(self, detail: str) -> None:
        super().__init__(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


class CheckoutService:
    def __init__(
        self,
        db: AsyncIOMotorDatabase,
        payment_gateway: PaymentGatewayService,
    ) -> None:
        self._db = db
        self._payment_gateway = payment_gateway

    # --- Public API ---

    async def checkout(self, dto: CheckoutFormDto) -> OrderConfirmationDto:
        """
        Full checkout flow:
        1. Fetch menu from DB
        2. Validate every cart item (availability, modifiers, variants)
        3. Calculate total price from menu source-of-truth
        4. Charge via payment gateway (with retries)
        5. Persist order
        6. Return confirmation
        """
        menu = await self._fetch_menu(dto.menu_id)
        validated_items = self._validate_and_price_items(dto.items, menu)

        total_price_cents = sum(item["price_cents"] for item in validated_items)
        tax_amount = round(total_price_cents * (menu.sales_tax / 100))
        grand_total_cents = total_price_cents + tax_amount

        # Payment processing with retry/circuit-breaker
        order_id = ObjectId()
        if dto.payment_method != PaymentMethod.WALLET:
            payment_result = await self._process_payment(
                amount_cents=grand_total_cents,
                payment_method=dto.payment_method.value,
                order_id=str(order_id),
            )
            if payment_result.status != PaymentStatus.SUCCESS:
                raise HTTPException(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    detail=payment_result.error_message or "Payment processing failed",
                )

        created_at = datetime.now(timezone.utc).isoformat()

        order_doc = {
            "_id": order_id,
            "originId": dto.origin_id,
            "menuId": dto.menu_id,
            "items": [
                {
                    "menuItemId": item["menu_item_id"],
                    "quantity": item["quantity"],
                    "priceCents": item["price_cents"],
                    "modifiers": item.get("modifiers", []),
                    "variants": item.get("variants", []),
                    "notes": item.get("notes"),
                }
                for item in validated_items
            ],
            "paymentMethod": dto.payment_method.value,
            "customerInfo": {
                "name": dto.customer_info.name,
                "phone": dto.customer_info.phone,
            },
            "totalPriceCents": grand_total_cents,
            "taxCents": tax_amount,
            "createdAt": created_at,
            "status": "pending",
        }

        await self._db[collections.ORDERS].insert_one(order_doc)
        logger.info("Order %s created successfully", order_id)

        return OrderConfirmationDto(
            orderId=str(order_id),
            createdAt=created_at,
            status="pending",
        )

    # --- Private Helpers ---

    async def _fetch_menu(self, menu_id: str) -> Menu:
        # Menu IDs can be ObjectId or string slugs — try ObjectId first, fall back to raw string
        query_id: str | ObjectId
        try:
            query_id = ObjectId(menu_id)
        except Exception:
            query_id = menu_id

        doc = await self._db[collections.MENUS].find_one({"_id": query_id})

        if not doc:
            raise MenuValidationError(f"Menu not found: {menu_id}")

        doc["_id"] = str(doc["_id"])
        if "locationId" in doc and isinstance(doc["locationId"], ObjectId):
            doc["locationId"] = str(doc["locationId"])

        return Menu.model_validate(doc)

    def _validate_and_price_items(
        self, cart_items: list[CartItemInput], menu: Menu
    ) -> list[dict]:
        """
        Validate each cart item against menu data:
        - Item must exist in the menu
        - Item must be available (isAvailable == True)
        - Variants must be valid
        - Modifiers must be valid and respect maxChoices
        Returns a list of validated items with server-computed prices.
        """
        available_items = {item.id: item for item in menu.items}
        validated: list[dict] = []

        for cart_item in cart_items:
            menu_item = available_items.get(cart_item.menu_item_id)

            if menu_item is None:
                raise MenuValidationError(
                    f"Menu item '{cart_item.menu_item_id}' does not exist in menu '{menu.id}'"
                )

            if not menu_item.is_available:
                raise MenuValidationError(
                    f"Menu item '{cart_item.menu_item_id}' is currently unavailable"
                )

            item_price = self._compute_item_price(cart_item, menu_item)

            validated.append({
                "menu_item_id": cart_item.menu_item_id,
                "quantity": cart_item.quantity,
                "price_cents": item_price * cart_item.quantity,
                "modifiers": [m.model_dump() for m in cart_item.modifiers],
                "variants": [v.model_dump() for v in cart_item.variants],
                "notes": cart_item.notes,
            })

        return validated

    def _compute_item_price(self, cart_item: CartItemInput, menu_item: MenuItem) -> int:
        """Compute the unit price for a single cart item from menu source-of-truth."""
        item_price = menu_item.price_cents

        # Apply variant pricing (last variant wins, matching NestJS behavior)
        if cart_item.variants:
            menu_variants = {v.id: v for v in menu_item.variants}
            for variant in cart_item.variants:
                menu_variant = menu_variants.get(variant.id)
                if menu_variant is None:
                    raise MenuValidationError(
                        f"Variant '{variant.id}' not found for item '{cart_item.menu_item_id}'"
                    )
                item_price = menu_variant.price_cents

        # Apply modifier pricing
        if cart_item.modifiers:
            menu_modifiers = {m.id: m for m in menu_item.modifiers}
            for modifier in cart_item.modifiers:
                menu_modifier = menu_modifiers.get(modifier.id)
                if menu_modifier is None:
                    raise MenuValidationError(
                        f"Modifier '{modifier.id}' not found for item '{cart_item.menu_item_id}'"
                    )
                item_price += self._calculate_modifier_price(menu_modifier, modifier.options)

        return item_price

    def _calculate_modifier_price(
        self, menu_modifier: MenuModifier, selected_options: list
    ) -> int:
        """
        Calculate the additional cost from modifier selections.
        Mirrors the NestJS calculateModifierPrice logic:
        - Enforces maxChoices limit
        - First `freeChoices` selections are free
        - Beyond that, uses extraChoicePriceCents or individual option price
        """
        options_map = {opt.id: opt for opt in menu_modifier.options}
        enforced = selected_options[: menu_modifier.max_choices]

        if len(enforced) < len(selected_options):
            logger.warning(
                "Modifier %s: user selected %d options but maxChoices is %d. Enforcing limit.",
                menu_modifier.id,
                len(selected_options),
                menu_modifier.max_choices,
            )

        total = 0
        for idx, option_item in enumerate(enforced):
            option = options_map.get(option_item.id)
            if not option:
                logger.warning("Option %s not found in modifier %s", option_item.id, menu_modifier.id)
                continue

            if idx < menu_modifier.free_choices:
                if menu_modifier.free_choices == 0:
                    total += option.price_cents
            else:
                if menu_modifier.extra_choice_price_cents > 0:
                    total += menu_modifier.extra_choice_price_cents
                else:
                    total += option.price_cents

        return total

    async def _process_payment(
        self, amount_cents: int, payment_method: str, order_id: str
    ) -> PaymentResult:
        """Delegate to payment gateway with built-in retry and circuit breaker."""
        return await self._payment_gateway.charge(
            amount_cents=amount_cents,
            payment_method=payment_method,
            order_id=order_id,
        )

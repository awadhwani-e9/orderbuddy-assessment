"""
FastAPI router – mirrors NestJS OrderAppController.
Provides the POST /order-app/checkout endpoint.
"""

from fastapi import APIRouter, Depends, status

from app.core.dependencies import get_checkout_service
from app.models.checkout import CheckoutFormDto, OrderConfirmationDto
from app.services.checkout_service import CheckoutService

router = APIRouter(prefix="/order-app", tags=["order-app"])


@router.post(
    "/checkout",
    response_model=OrderConfirmationDto,
    status_code=status.HTTP_201_CREATED,
    summary="Process checkout and create an order",
    responses={
        201: {"description": "Order created successfully"},
        402: {"description": "Payment failed"},
        422: {"description": "Validation error (item unavailable, invalid modifier, etc.)"},
    },
)
async def checkout(
    dto: CheckoutFormDto,
    service: CheckoutService = Depends(get_checkout_service),
) -> OrderConfirmationDto:
    """
    Validate cart items against the live menu, process payment, and create the order.

    - Validates item availability, modifiers, and variants against the DB menu
    - Computes prices server-side from menu source-of-truth
    - Charges via payment gateway with retry + circuit breaker
    - Returns order confirmation with pending status
    """
    return await service.checkout(dto)

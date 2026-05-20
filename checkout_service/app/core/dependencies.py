"""
FastAPI dependency injection layer.

Maps the NestJS DI container pattern to FastAPI's `Depends()` system.
Each dependency is a callable that returns an instance, enabling:
- Easy test mocking via dependency_overrides
- Lifecycle management (singleton-like via lru_cache for stateless services)
- Clear dependency graph visible from route signatures
"""

from functools import lru_cache

from app.core.config import get_settings
from app.db.session import get_database
from app.services.checkout_service import CheckoutService
from app.services.payment_gateway import PaymentGatewayService


@lru_cache
def _get_payment_gateway() -> PaymentGatewayService:
    """Singleton payment gateway — maintains circuit breaker state across requests."""
    return PaymentGatewayService(get_settings())


def get_checkout_service() -> CheckoutService:
    """
    Factory for CheckoutService.
    In production this is called by the router's Depends chain.
    In tests, override via app.dependency_overrides[get_checkout_service].
    """
    db = get_database()
    payment_gateway = _get_payment_gateway()
    return CheckoutService(db=db, payment_gateway=payment_gateway)

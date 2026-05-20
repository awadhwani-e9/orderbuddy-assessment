"""
Payment gateway integration with retry and circuit breaker patterns.

Uses Tenacity for:
- Exponential backoff retries on transient failures
- Circuit breaker to prevent cascading failures when the gateway is down
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import httpx
from tenacity import (
    RetryError,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
    before_sleep_log,
)

from app.core.config import Settings

logger = logging.getLogger(__name__)


class PaymentStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CIRCUIT_OPEN = "circuit_open"


@dataclass
class PaymentResult:
    status: PaymentStatus
    transaction_id: str | None = None
    error_message: str | None = None
    raw_response: dict[str, Any] = field(default_factory=dict)


class PaymentGatewayError(Exception):
    """Raised for transient payment gateway errors that are retryable."""


class PaymentGatewayFatalError(Exception):
    """Raised for non-retryable payment errors (e.g. card declined)."""


class PaymentGatewayService:
    """
    Handles communication with the external payment gateway (EmergePay).

    Resiliency patterns:
    - Retries with exponential backoff for HTTP 5xx / timeouts / connection errors
    - Circuit breaker: after `max_failures` consecutive failures, the circuit
      opens and immediately rejects calls for a cooldown period.
    """

    def __init__(self, settings: Settings) -> None:
        self._base_url = settings.PAYMENT_GATEWAY_URL
        self._timeout = settings.PAYMENT_GATEWAY_TIMEOUT
        self._max_retries = settings.PAYMENT_RETRY_ATTEMPTS
        self._retry_wait = settings.PAYMENT_RETRY_WAIT

        self._circuit_failure_count = 0
        self._circuit_threshold = 5
        self._circuit_open = False
        self._circuit_opened_at: datetime | None = None
        self._circuit_cooldown_seconds = 30.0

    def _is_circuit_open(self) -> bool:
        if not self._circuit_open:
            return False
        elapsed = (datetime.now(timezone.utc) - self._circuit_opened_at).total_seconds()
        if elapsed >= self._circuit_cooldown_seconds:
            logger.info("Circuit breaker half-open, allowing trial request")
            self._circuit_open = False
            self._circuit_failure_count = 0
            return False
        return True

    def _record_failure(self) -> None:
        self._circuit_failure_count += 1
        if self._circuit_failure_count >= self._circuit_threshold:
            self._circuit_open = True
            self._circuit_opened_at = datetime.now(timezone.utc)
            logger.warning(
                "Circuit breaker OPEN after %d consecutive failures",
                self._circuit_failure_count,
            )

    def _record_success(self) -> None:
        self._circuit_failure_count = 0
        self._circuit_open = False

    async def charge(
        self,
        amount_cents: int,
        payment_method: str,
        order_id: str,
        idempotency_key: str | None = None,
    ) -> PaymentResult:
        """
        Charge the customer via the payment gateway.

        Implements retry with exponential backoff for transient failures
        and a manual circuit breaker to protect the system.
        """
        if self._is_circuit_open():
            logger.warning("Payment circuit breaker is OPEN, rejecting request for order %s", order_id)
            return PaymentResult(
                status=PaymentStatus.CIRCUIT_OPEN,
                error_message="Payment service temporarily unavailable. Please try again shortly.",
            )

        @retry(
            retry=retry_if_exception_type(PaymentGatewayError),
            stop=stop_after_attempt(self._max_retries),
            wait=wait_exponential(multiplier=self._retry_wait, min=1, max=10),
            before_sleep=before_sleep_log(logger, logging.WARNING),
            reraise=True,
        )
        async def _do_charge() -> PaymentResult:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                try:
                    response = await client.post(
                        f"{self._base_url}/transactions/charge",
                        json={
                            "amount": amount_cents / 100,
                            "paymentMethod": payment_method,
                            "externalTransactionId": order_id,
                            "idempotencyKey": idempotency_key or order_id,
                        },
                        headers={"Content-Type": "application/json"},
                    )
                except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout) as exc:
                    raise PaymentGatewayError(f"Connection failure: {exc}") from exc

                if response.status_code >= 500:
                    raise PaymentGatewayError(
                        f"Gateway returned {response.status_code}: {response.text}"
                    )

                if response.status_code == 402:
                    # Card declined — not retryable
                    data = response.json()
                    raise PaymentGatewayFatalError(
                        data.get("message", "Payment declined")
                    )

                if response.status_code >= 400:
                    data = response.json()
                    raise PaymentGatewayFatalError(
                        data.get("message", "Bad request to payment gateway")
                    )

                data = response.json()
                return PaymentResult(
                    status=PaymentStatus.SUCCESS,
                    transaction_id=data.get("transactionId"),
                    raw_response=data,
                )

        try:
            result = await _do_charge()
            self._record_success()
            return result
        except PaymentGatewayFatalError as exc:
            # Non-retryable — card declined, bad input, etc.
            self._record_success()  # not a system fault
            return PaymentResult(
                status=PaymentStatus.FAILED,
                error_message=str(exc),
            )
        except (PaymentGatewayError, RetryError) as exc:
            self._record_failure()
            logger.error("Payment gateway exhausted retries for order %s: %s", order_id, exc)
            return PaymentResult(
                status=PaymentStatus.TIMEOUT,
                error_message="Payment gateway unreachable after retries.",
            )

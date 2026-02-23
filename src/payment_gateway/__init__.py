"""Payment gateway client with retry logic — the System Under Test."""

from .client import GatewayResult, PaymentGatewayClient, RetryAttempt
from .idempotency import generate_idempotency_key
from .retry_policy import RetryPolicy

__all__ = [
    "GatewayResult",
    "PaymentGatewayClient",
    "RetryAttempt",
    "RetryPolicy",
    "generate_idempotency_key",
]

"""Configurable retry policy for payment authorization requests."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from src.contracts.enums import HARD_DECLINE_REASONS, NON_RETRYABLE_HTTP_CODES


@dataclass
class RetryPolicy:
    """Defines how the payment gateway retries failed authorization requests."""

    max_retries: int = 3
    base_delay_ms: float = 1000.0
    max_delay_ms: float = 10000.0
    backoff_multiplier: float = 2.0
    jitter: bool = True
    timeout_ms: float = 10000.0
    retryable_http_codes: set[int] = field(default_factory=lambda: {408, 429, 500, 502, 503, 504})
    non_retryable_http_codes: set[int] = field(default_factory=lambda: set(NON_RETRYABLE_HTTP_CODES))
    hard_decline_reasons: set[str] = field(
        default_factory=lambda: {r.value for r in HARD_DECLINE_REASONS}
    )

    def should_retry(self, attempt: int, http_status: int | None = None, decline_reason: str | None = None) -> bool:
        """Determine if a request should be retried based on the failure context."""
        if attempt >= self.max_retries:
            return False

        # Hard declines are never retryable
        if decline_reason and decline_reason in self.hard_decline_reasons:
            return False

        # Client errors are not retryable
        if http_status and http_status in self.non_retryable_http_codes:
            return False

        # Timeout (None http_status) or retryable HTTP codes are retryable
        if http_status is None:  # timeout
            return True
        if http_status in self.retryable_http_codes:
            return True

        return False

    def get_delay_ms(self, attempt: int) -> float:
        """Calculate delay before the next retry using exponential backoff with jitter."""
        delay = self.base_delay_ms * (self.backoff_multiplier ** attempt)
        delay = min(delay, self.max_delay_ms)

        if self.jitter:
            delay = delay * (0.5 + random.random() * 0.5)  # noqa: S311

        return delay

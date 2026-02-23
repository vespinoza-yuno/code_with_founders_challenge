"""Simple counter-based rate limiter.

Returns HTTP 429 Too Many Requests once the configured threshold has been
reached within the current scenario lifecycle (counters are reset when the
scenario configuration is reset via ``/v1/mock/reset``).
"""

from __future__ import annotations

from typing import Any

from ..state import ServerState


class RateLimitExceeded(Exception):
    """Raised when the rate limit threshold has been reached."""

    def __init__(self, threshold: int, current: int) -> None:
        self.threshold = threshold
        self.current = current
        super().__init__(
            f"Rate limit exceeded: {current} requests (threshold: {threshold})"
        )


async def apply_rate_limit(
    config: dict[str, Any],
    state: ServerState,
) -> bool:
    """Check the rate-limit counter and raise if the threshold is exceeded.

    Returns ``True`` if the request is within limits.
    Raises ``RateLimitExceeded`` if the threshold has been reached.
    """
    scenario = config.get("scenario", "normal")
    if scenario != "rate_limit":
        return True

    threshold = config.get("rate_limit_threshold", 10)
    counter = state.increment_counter("rate_limit")

    if counter > threshold:
        raise RateLimitExceeded(threshold=threshold, current=counter)

    return True

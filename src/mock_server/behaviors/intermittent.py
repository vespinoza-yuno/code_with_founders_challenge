"""Intermittent failure simulation.

Fails the first N requests (fail_count) with a configurable HTTP error,
then succeeds normally on subsequent requests.  This models real-world
transient acquirer/network failures.
"""

from __future__ import annotations

from typing import Any

from ..state import ServerState


class IntermittentFailure(Exception):
    """Raised when an intermittent failure should be returned to the client."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


async def apply_intermittent_behavior(
    config: dict[str, Any],
    state: ServerState,
    payment_id: str,
) -> bool:
    """Check whether this request should fail intermittently.

    Returns ``True`` if the request should proceed to normal processing.
    Raises ``IntermittentFailure`` if the request should be failed.
    """
    scenario = config.get("scenario", "normal")
    if scenario != "intermittent":
        return True

    fail_count = config.get("fail_count", 3)
    counter = state.increment_counter("intermittent")

    if counter <= fail_count:
        raise IntermittentFailure(
            status_code=502,
            detail=f"Simulated intermittent failure (attempt {counter}/{fail_count})",
        )

    # Past the fail threshold — proceed normally
    return True

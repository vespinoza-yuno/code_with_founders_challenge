"""Test configuration and introspection endpoints.

These endpoints allow test code to:
- Configure the mock server's behaviour before each test scenario.
- Reset all state between tests.
- Inspect the request log for assertion purposes.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..state import ServerState, get_state

router = APIRouter(prefix="/v1/mock", tags=["config"])


# ------------------------------------------------------------------
# Request / response schemas
# ------------------------------------------------------------------

class ScenarioConfig(BaseModel):
    """Payload accepted by POST /v1/mock/configure."""

    scenario: str = Field(
        default="normal",
        description=(
            "Scenario name: 'normal', 'response_lost', 'never_reached', "
            "'still_processing', 'multiple_timeouts', 'intermittent', 'rate_limit'"
        ),
    )
    delay_ms: int = Field(
        default=0,
        description="Delay in milliseconds for timeout scenarios",
    )
    fail_count: int = Field(
        default=0,
        description="Number of requests that should fail before succeeding",
    )
    success_response: dict[str, Any] = Field(
        default_factory=lambda: {
            "status": "AUTHORIZED",
            "authorization_code": "AUTH-MOCK-001",
        },
        description="Response fields for successful payments",
    )
    idempotency_enabled: bool = Field(
        default=True,
        description="Whether idempotency checking is active",
    )
    webhook_url: str | None = Field(
        default=None,
        description="URL to deliver webhooks to (None = no webhooks)",
    )
    webhook_delay_ms: int = Field(
        default=0,
        description="Artificial delay before webhook delivery",
    )
    rate_limit_threshold: int = Field(
        default=100,
        description="Number of allowed requests before 429 is returned",
    )
    state_transition_validation: bool = Field(
        default=True,
        description="Whether to enforce valid payment state transitions",
    )


class RequestCountResponse(BaseModel):
    """Response for GET /v1/mock/requests/count."""

    total: int
    by_path: dict[str, int] = Field(default_factory=dict)


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

@router.post("/configure")
async def configure_scenario(
    body: ScenarioConfig,
    state: ServerState = Depends(get_state),
) -> dict[str, Any]:
    """Set the behaviour scenario for subsequent payment requests."""
    state.scenario_config = body.model_dump()
    # Reset counters when a new scenario is configured so fail_count
    # tracking starts fresh.
    state.request_counters = {}
    return {"status": "configured", "config": state.scenario_config}


@router.post("/reset")
async def reset_state(
    state: ServerState = Depends(get_state),
) -> dict[str, str]:
    """Clear all payments, idempotency cache, request log, and counters."""
    await state.reset()
    return {"status": "reset"}


@router.get("/requests")
async def get_requests(
    state: ServerState = Depends(get_state),
) -> list[dict[str, Any]]:
    """Return the full ordered request log."""
    return list(state.request_log)


@router.get("/requests/count")
async def get_request_count(
    path: str | None = None,
    state: ServerState = Depends(get_state),
) -> RequestCountResponse:
    """Return request counts, optionally filtered by path."""
    total = await state.get_request_count(path)

    # Build per-path breakdown
    by_path: dict[str, int] = {}
    for entry in state.request_log:
        p = entry.get("path", "unknown")
        by_path[p] = by_path.get(p, 0) + 1

    if path is not None:
        by_path = {path: by_path.get(path, 0)}

    return RequestCountResponse(total=total, by_path=by_path)

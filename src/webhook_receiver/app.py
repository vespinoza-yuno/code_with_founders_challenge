"""FastAPI webhook collection server.

Receives webhook payloads dispatched by the payment gateway, stores them
in memory, and exposes query/control endpoints for integration tests.
"""

from __future__ import annotations

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .store import WebhookStore

# ---------------------------------------------------------------------------
# Application & shared state
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Webhook Receiver",
    description="Collects and inspects webhook payloads for integration testing.",
    version="0.1.0",
)

store = WebhookStore()

# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class WebhookReceivedResponse(BaseModel):
    status: str = "received"


class CountResponse(BaseModel):
    count: int


class FailureModeRequest(BaseModel):
    enabled: bool


class FailureModeResponse(BaseModel):
    failure_mode: bool
    failure_count: int


class ResetResponse(BaseModel):
    status: str = "reset"


class HealthResponse(BaseModel):
    status: str = "ok"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@app.post(
    "/webhooks",
    response_model=WebhookReceivedResponse,
    status_code=200,
    responses={500: {"description": "Simulated failure (failure mode is active)"}},
)
async def receive_webhook(request: Request) -> JSONResponse:
    """Receive an incoming webhook payload.

    When failure mode is active the server returns **500** and increments
    the internal failure counter without storing the payload.  This allows
    tests to verify retry/back-off behaviour.
    """
    if store.is_failure_mode():
        store.increment_failure_count()
        return JSONResponse(
            status_code=500,
            content={"detail": "Simulated failure"},
        )

    body: dict = await request.json()
    store.add(body)
    return JSONResponse(
        status_code=200,
        content={"status": "received"},
    )


@app.get("/webhooks", response_model=list[dict], status_code=200)
async def list_webhooks(
    idempotency_key: str | None = Query(
        default=None,
        description="Filter webhooks by idempotency key.",
    ),
) -> list[dict]:
    """Return stored webhooks, optionally filtered by idempotency key."""
    if idempotency_key is not None:
        return store.get_by_idempotency_key(idempotency_key)
    return store.get_all()


@app.get("/webhooks/count", response_model=CountResponse, status_code=200)
async def webhook_count() -> CountResponse:
    """Return the total number of stored webhooks."""
    return CountResponse(count=store.count())


@app.post(
    "/webhooks/failure-mode",
    response_model=FailureModeResponse,
    status_code=200,
)
async def set_failure_mode(body: FailureModeRequest) -> FailureModeResponse:
    """Enable or disable simulated failure mode.

    When enabled, subsequent ``POST /webhooks`` requests will receive a
    **500** response.  The failure counter is reset whenever the mode
    changes.
    """
    store.set_failure_mode(body.enabled)
    return FailureModeResponse(
        failure_mode=body.enabled,
        failure_count=store.get_failure_count(),
    )


@app.get(
    "/webhooks/failure-count",
    response_model=CountResponse,
    status_code=200,
)
async def failure_count() -> CountResponse:
    """Return how many times a 500 was returned while in failure mode."""
    return CountResponse(count=store.get_failure_count())


@app.post("/reset", response_model=ResetResponse, status_code=200)
async def reset() -> ResetResponse:
    """Clear all stored webhooks and reset failure mode."""
    store.clear()
    return ResetResponse()


@app.get("/health", response_model=HealthResponse, status_code=200)
async def health() -> HealthResponse:
    """Simple liveness check."""
    return HealthResponse()

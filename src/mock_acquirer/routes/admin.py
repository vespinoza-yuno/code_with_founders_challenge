"""Admin / test-control endpoints for the mock acquirer."""

from __future__ import annotations

import dataclasses
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..config import AcquirerBehavior

router = APIRouter()


def _record_to_dict(record: Any) -> dict[str, Any]:
    """Convert a dataclass record to a JSON-serialisable dict."""
    data = dataclasses.asdict(record)
    # datetime objects need to be turned into ISO strings.
    for key, value in data.items():
        if hasattr(value, "isoformat"):
            data[key] = value.isoformat()
    return data


# --------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------- #

@router.post("/_admin/config")
async def update_config(request: Request) -> JSONResponse:
    """Update the acquirer behaviour settings at runtime.

    Accepts a partial JSON body -- only the fields present will be updated;
    all other fields keep their current value.
    """
    body = await request.json()
    current = request.app.state.behavior
    updated = current.model_copy(update=body)
    request.app.state.behavior = updated
    return JSONResponse(
        status_code=200,
        content={"status": "ok", "behavior": updated.model_dump()},
    )


# --------------------------------------------------------------------- #
# Reset
# --------------------------------------------------------------------- #

@router.post("/_admin/reset")
async def reset_state(request: Request) -> JSONResponse:
    """Clear all stored state and reset behaviour to defaults."""
    request.app.state.idempotency_store.clear()
    request.app.state.transaction_store.clear()
    request.app.state.behavior = AcquirerBehavior()
    return JSONResponse(
        status_code=200,
        content={"status": "ok", "message": "All state cleared and behavior reset to defaults."},
    )


# --------------------------------------------------------------------- #
# Transactions
# --------------------------------------------------------------------- #

@router.get("/_admin/transactions")
async def list_transactions(request: Request) -> JSONResponse:
    """Return every recorded transaction."""
    records = request.app.state.transaction_store.get_all()
    return JSONResponse(
        status_code=200,
        content=[_record_to_dict(r) for r in records],
    )


@router.get("/_admin/transactions/{idempotency_key}")
async def get_transactions_by_key(idempotency_key: str, request: Request) -> JSONResponse:
    """Return all transaction records for a specific idempotency key."""
    records = request.app.state.transaction_store.get_by_idempotency_key(idempotency_key)
    if not records:
        return JSONResponse(status_code=404, content={"error": "No transactions found for this key."})
    return JSONResponse(
        status_code=200,
        content=[_record_to_dict(r) for r in records],
    )


# --------------------------------------------------------------------- #
# Idempotency keys
# --------------------------------------------------------------------- #

@router.get("/_admin/idempotency-keys")
async def list_idempotency_keys(request: Request) -> JSONResponse:
    """Return all stored idempotency entries."""
    entries = request.app.state.idempotency_store.get_all()
    return JSONResponse(
        status_code=200,
        content=[_record_to_dict(e) for e in entries],
    )

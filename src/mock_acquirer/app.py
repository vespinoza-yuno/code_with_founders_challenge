"""FastAPI application for the Mock Payment Acquirer."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from .config import AcquirerBehavior
from .routes.admin import router as admin_router
from .routes.authorize import router as authorize_router
from .state.idempotency_store import IdempotencyStore
from .state.transaction_store import TransactionStore

# --------------------------------------------------------------------- #
# Lifespan
# --------------------------------------------------------------------- #

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialise shared application state on startup."""
    app.state.behavior = AcquirerBehavior()
    app.state.idempotency_store = IdempotencyStore()
    app.state.transaction_store = TransactionStore()
    yield
    # Cleanup (if needed) happens here.


# --------------------------------------------------------------------- #
# Response-delay middleware
# --------------------------------------------------------------------- #

class ResponseDelayMiddleware(BaseHTTPMiddleware):
    """Inject artificial latency into every response.

    The delay is only applied when ``response_delay_ms > 0`` **and**
    ``timeout_after_processing`` is ``False`` (the latter case handles
    its own delay inside the authorize route).
    """

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint,
    ) -> Response:
        response = await call_next(request)

        behavior: AcquirerBehavior = request.app.state.behavior

        if behavior.response_delay_ms > 0 and not behavior.timeout_after_processing:
            delay_ms = behavior.response_delay_ms
            if behavior.response_delay_jitter_ms > 0:
                delay_ms += random.randint(0, behavior.response_delay_jitter_ms)
            await asyncio.sleep(delay_ms / 1000.0)

        return response


# --------------------------------------------------------------------- #
# Application factory
# --------------------------------------------------------------------- #

def create_app() -> FastAPI:
    """Build and return the configured FastAPI application."""
    app = FastAPI(
        title="Mock Payment Acquirer",
        description=(
            "A configurable mock acquirer server for testing payment gateway "
            "retry logic, idempotency, webhooks, and edge-case scenarios."
        ),
        version="0.1.0",
        lifespan=lifespan,
    )

    # Middleware
    app.add_middleware(ResponseDelayMiddleware)

    # Routers
    app.include_router(authorize_router)
    app.include_router(admin_router)

    # Health check
    @app.get("/health")
    async def health_check() -> dict[str, str]:
        return {"status": "ok"}

    return app


# Default app instance for ``uvicorn src.mock_acquirer.app:app``
app = create_app()

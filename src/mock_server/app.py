"""FastAPI application entry point for the mock payment server.

Run directly:
    python -m mock_server.app

Or via the project script:
    mock-server
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from .routes.config import router as config_router
from .routes.payments import router as payments_router
from .routes.webhooks import router as webhooks_router
from .routes.webhooks import start_webhook_delivery, stop_webhook_delivery
from .state import get_state

logger = logging.getLogger("mock_server")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and shutdown lifecycle events."""
    # Startup: launch the background webhook delivery task
    state = get_state()
    await start_webhook_delivery(state)
    logger.info("Mock payment server started — webhook delivery task running")
    yield
    # Shutdown: cancel the webhook delivery task
    await stop_webhook_delivery()
    logger.info("Mock payment server shut down")


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    app = FastAPI(
        title="Mock Payment API",
        description=(
            "A configurable mock payment server for testing retry logic, "
            "idempotency enforcement, and double-charge prevention."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    # Register route groups
    app.include_router(payments_router)
    app.include_router(config_router)
    app.include_router(webhooks_router)

    # Health check
    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


# Module-level app instance (used by uvicorn CLI)
app = create_app()


def main() -> None:
    """Run the server via uvicorn (used as the console_scripts entry point)."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    uvicorn.run(
        "mock_server.app:app",
        host="0.0.0.0",
        port=8099,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()

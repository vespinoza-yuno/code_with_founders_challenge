"""Route modules for the mock payment server."""

from .config import router as config_router
from .payments import router as payments_router
from .webhooks import router as webhooks_router

__all__ = [
    "config_router",
    "payments_router",
    "webhooks_router",
]

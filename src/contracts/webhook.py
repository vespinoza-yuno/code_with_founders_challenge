"""Pydantic models for webhook payloads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from .authorization import AuthorizationResponse
from .enums import WebhookEvent


class WebhookPayload(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: WebhookEvent
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    authorization: AuthorizationResponse
    attempt_number: int = 1
    idempotency_key: str
    signature: str = ""

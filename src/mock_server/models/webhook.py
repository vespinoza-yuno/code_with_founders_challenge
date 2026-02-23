"""Pydantic models for webhook payloads and delivery tracking."""

from __future__ import annotations

from pydantic import BaseModel, Field


class WebhookPayload(BaseModel):
    """The event payload delivered to the merchant's webhook endpoint."""

    event_type: str = Field(..., description="Event type, e.g. 'payment.authorized'")
    payment_id: str = Field(..., description="Associated payment UUID")
    status: str = Field(..., description="Payment status at time of event")
    sub_status: str = Field(..., description="Payment sub-status at time of event")
    amount: str = Field(..., description="Payment amount")
    currency: str = Field(..., description="Payment currency")
    authorization_code: str | None = Field(
        default=None,
        description="Authorization code if applicable",
    )
    timestamp: str = Field(..., description="ISO 8601 timestamp of the event")
    attempt: int = Field(default=1, description="Delivery attempt number (starts at 1)")


class WebhookDelivery(BaseModel):
    """Tracks a single webhook delivery including retry state."""

    id: str = Field(..., description="Webhook delivery UUID")
    payload: WebhookPayload = Field(..., description="The event payload")
    target_url: str = Field(..., description="URL to deliver the webhook to")
    delivered: bool = Field(default=False, description="Whether delivery succeeded")
    attempts: int = Field(default=0, description="Number of delivery attempts made")
    max_attempts: int = Field(default=3, description="Maximum delivery attempts before giving up")
    last_error: str | None = Field(
        default=None,
        description="Error message from the last failed delivery attempt",
    )

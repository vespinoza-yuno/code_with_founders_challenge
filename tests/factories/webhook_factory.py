"""Webhook payload factory for generating test webhook data."""

import uuid
from datetime import datetime, timezone


def build_webhook_payload(
    payment_id: str | None = None,
    event_type: str = "payment.authorized",
    status: str = "AUTHORIZED",
    sub_status: str = "AUTHORIZED",
    amount: str = "100.00",
    currency: str = "USD",
    authorization_code: str | None = "AUTH123",
    attempt: int = 1,
) -> dict:
    """Build a webhook payload matching what the mock server delivers.

    Args:
        payment_id: Payment ID. Auto-generated UUID if None.
        event_type: Webhook event type.
        status: Payment status at time of webhook.
        sub_status: Payment sub-status.
        amount: Payment amount.
        currency: Payment currency.
        authorization_code: Optional authorization code.
        attempt: Delivery attempt number.

    Returns:
        Dict matching WebhookPayload schema.
    """
    return {
        "event_type": event_type,
        "payment_id": payment_id or str(uuid.uuid4()),
        "status": status,
        "sub_status": sub_status,
        "amount": amount,
        "currency": currency,
        "authorization_code": authorization_code,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "attempt": attempt,
    }


EVENT_TYPES = {
    "AUTHORIZED": "payment.authorized",
    "DECLINED": "payment.declined",
    "CAPTURED": "payment.captured",
    "REFUNDED": "payment.refunded",
    "CANCELED": "payment.canceled",
    "ERROR": "payment.error",
    "PENDING": "payment.pending",
}


def webhook_for_status(
    status: str,
    payment_id: str | None = None,
    amount: str = "100.00",
    currency: str = "USD",
) -> dict:
    """Build a webhook payload for a given payment status."""
    return build_webhook_payload(
        payment_id=payment_id,
        event_type=EVENT_TYPES.get(status, f"payment.{status.lower()}"),
        status=status,
        sub_status=status,
        amount=amount,
        currency=currency,
        authorization_code="AUTH123" if status == "AUTHORIZED" else None,
    )

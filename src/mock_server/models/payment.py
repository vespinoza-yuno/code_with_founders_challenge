"""Pydantic models for payment requests, responses, and status enums."""

from __future__ import annotations

import enum
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class PaymentStatus(str, enum.Enum):
    """Top-level payment status."""

    PENDING = "PENDING"
    AUTHORIZED = "AUTHORIZED"
    CAPTURED = "CAPTURED"
    DECLINED = "DECLINED"
    ERROR = "ERROR"
    CANCELED = "CANCELED"
    REFUNDED = "REFUNDED"


class PaymentSubStatus(str, enum.Enum):
    """Detailed payment sub-status."""

    CREATED = "CREATED"
    AUTHORIZED = "AUTHORIZED"
    CAPTURED = "CAPTURED"
    DECLINED = "DECLINED"
    REJECTED = "REJECTED"
    ERROR = "ERROR"
    CANCELED = "CANCELED"
    REFUNDED = "REFUNDED"
    VERIFIED = "VERIFIED"
    WAITING_ADDITIONAL_STEP = "WAITING_ADDITIONAL_STEP"
    PENDING_PROVIDER_CONFIRMATION = "PENDING_PROVIDER_CONFIRMATION"


# Valid state transitions: current status -> set of allowed next statuses
VALID_STATE_TRANSITIONS: dict[PaymentStatus, set[PaymentStatus]] = {
    PaymentStatus.PENDING: {
        PaymentStatus.AUTHORIZED,
        PaymentStatus.DECLINED,
        PaymentStatus.ERROR,
        PaymentStatus.CANCELED,
    },
    PaymentStatus.AUTHORIZED: {
        PaymentStatus.CAPTURED,
        PaymentStatus.CANCELED,
        PaymentStatus.REFUNDED,
    },
    PaymentStatus.CAPTURED: {
        PaymentStatus.REFUNDED,
    },
    PaymentStatus.DECLINED: set(),  # terminal state
    PaymentStatus.ERROR: {
        PaymentStatus.PENDING,  # allow retry from error
    },
    PaymentStatus.CANCELED: set(),  # terminal state
    PaymentStatus.REFUNDED: set(),  # terminal state
}


class PaymentRequest(BaseModel):
    """Incoming payment creation request."""

    amount: str = Field(..., description="Payment amount as string (e.g., '1200.75')")
    currency: str = Field(..., description="ISO 4217 currency code (e.g., 'USD', 'COP')")
    payment_method: dict[str, Any] = Field(
        ...,
        description="Payment method details including type, card data, etc.",
    )
    idempotency_key: str | None = Field(
        default=None,
        description="Client-provided idempotency key for deduplication",
    )
    merchant_reference: str | None = Field(
        default=None,
        description="Merchant's reference ID for this payment",
    )
    customer: dict[str, Any] | None = Field(
        default=None,
        description="Customer information (name, email, etc.)",
    )
    description: str | None = Field(
        default=None,
        description="Free-text description of the payment",
    )
    account_id: str | None = Field(
        default=None,
        description="Merchant account identifier",
    )


class TransactionRecord(BaseModel):
    """A single transaction within a payment (purchase, refund, capture, etc.)."""

    id: str = Field(..., description="Transaction UUID")
    type: str = Field(..., description="Transaction type: PURCHASE, REFUND, CAPTURE, CANCEL")
    status: str = Field(..., description="Transaction status")
    amount: str = Field(..., description="Transaction amount")
    currency: str = Field(..., description="Transaction currency")
    created_at: str = Field(..., description="ISO 8601 timestamp")


class PaymentResponse(BaseModel):
    """Response returned when creating or querying a payment."""

    id: str = Field(..., description="Payment UUID")
    status: PaymentStatus = Field(..., description="Current payment status")
    sub_status: PaymentSubStatus = Field(..., description="Detailed sub-status")
    amount: str = Field(..., description="Payment amount")
    currency: str = Field(..., description="Payment currency")
    authorization_code: str | None = Field(
        default=None,
        description="Authorization code from the acquirer/provider",
    )
    decline_code: str | None = Field(
        default=None,
        description="Decline reason code when status is DECLINED",
    )
    created_at: str = Field(..., description="ISO 8601 creation timestamp")
    idempotency_key: str | None = Field(
        default=None,
        description="Idempotency key if provided",
    )
    merchant_reference: str | None = Field(
        default=None,
        description="Merchant reference if provided",
    )
    transactions: list[TransactionRecord] = Field(
        default_factory=list,
        description="List of transactions associated with this payment",
    )


class PaymentRecord(BaseModel):
    """Internal storage record for a payment — includes all response fields plus metadata."""

    id: str
    status: PaymentStatus
    sub_status: PaymentSubStatus
    amount: str
    currency: str
    authorization_code: str | None = None
    decline_code: str | None = None
    created_at: str
    idempotency_key: str | None = None
    merchant_reference: str | None = None
    transactions: list[TransactionRecord] = Field(default_factory=list)
    payment_method: dict[str, Any] = Field(default_factory=dict)
    customer: dict[str, Any] | None = None
    description: str | None = None
    account_id: str | None = None
    updated_at: str | None = None

    def to_response(self) -> PaymentResponse:
        """Convert internal record to API response."""
        return PaymentResponse(
            id=self.id,
            status=self.status,
            sub_status=self.sub_status,
            amount=self.amount,
            currency=self.currency,
            authorization_code=self.authorization_code,
            decline_code=self.decline_code,
            created_at=self.created_at,
            idempotency_key=self.idempotency_key,
            merchant_reference=self.merchant_reference,
            transactions=list(self.transactions),
        )

    def validate_transition(self, new_status: PaymentStatus) -> bool:
        """Check whether transitioning to new_status is valid from the current status."""
        allowed = VALID_STATE_TRANSITIONS.get(self.status, set())
        return new_status in allowed


def now_iso() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()

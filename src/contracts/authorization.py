"""Pydantic models for the payment authorization API contract."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, Field

from .enums import AuthorizationStatus, CardNetwork, DeclineReason


class CardData(BaseModel):
    number: str = Field(..., min_length=13, max_length=19)
    expiration_month: int = Field(..., ge=1, le=12)
    expiration_year: int = Field(..., ge=24, le=99)
    cvv: str = Field(..., min_length=3, max_length=4)
    holder_name: str
    network: CardNetwork | None = None


class Amount(BaseModel):
    value: int = Field(..., ge=0, description="Amount in minor units (cents)")
    currency: str = Field(..., pattern=r"^[A-Z]{3}$", description="ISO 4217 currency code")


class MerchantData(BaseModel):
    merchant_id: str
    merchant_name: str
    mcc: str = Field(..., pattern=r"^\d{4}$", description="Merchant Category Code")


class AuthorizationRequest(BaseModel):
    card: CardData
    amount: Amount
    merchant: MerchantData
    description: str | None = None
    metadata: dict[str, str] | None = None


class AuthorizationResponse(BaseModel):
    authorization_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    status: AuthorizationStatus
    authorization_code: str | None = None
    amount: Amount
    card_last_four: str
    card_network: CardNetwork
    merchant: MerchantData
    decline_reason: DeclineReason | None = None
    error_message: str | None = None
    acquirer_reference: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    idempotency_key: str
    is_retry: bool = False
    attempt_number: int = 1

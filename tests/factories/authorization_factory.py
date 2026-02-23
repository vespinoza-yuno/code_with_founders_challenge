"""Test data factories for authorization requests."""

from __future__ import annotations

from src.contracts.authorization import Amount, AuthorizationRequest, MerchantData

from .card_factory import (
    card_approved_amex,
    card_approved_mastercard,
    card_approved_visa,
    card_declined_expired,
    card_declined_insufficient_funds,
    card_declined_stolen,
)


def default_merchant() -> MerchantData:
    return MerchantData(
        merchant_id="merch_mercadorapido_001",
        merchant_name="MercadoRapido",
        mcc="5411",
    )


def default_amount(value: int = 10000, currency: str = "USD") -> Amount:
    return Amount(value=value, currency=currency)


def auth_request(
    amount_value: int = 10000,
    currency: str = "USD",
    merchant: MerchantData | None = None,
    description: str | None = None,
) -> AuthorizationRequest:
    """Create a standard approved-path authorization request."""
    return AuthorizationRequest(
        card=card_approved_visa(),
        amount=default_amount(amount_value, currency),
        merchant=merchant or default_merchant(),
        description=description or "Test authorization",
    )


def auth_request_mastercard(amount_value: int = 10000, currency: str = "USD") -> AuthorizationRequest:
    return AuthorizationRequest(
        card=card_approved_mastercard(),
        amount=default_amount(amount_value, currency),
        merchant=default_merchant(),
        description="Test authorization (Mastercard)",
    )


def auth_request_amex(amount_value: int = 10000, currency: str = "USD") -> AuthorizationRequest:
    return AuthorizationRequest(
        card=card_approved_amex(),
        amount=default_amount(amount_value, currency),
        merchant=default_merchant(),
        description="Test authorization (Amex)",
    )


def auth_request_insufficient_funds(amount_value: int = 10000) -> AuthorizationRequest:
    return AuthorizationRequest(
        card=card_declined_insufficient_funds(),
        amount=default_amount(amount_value),
        merchant=default_merchant(),
        description="Test decline - insufficient funds",
    )


def auth_request_stolen_card() -> AuthorizationRequest:
    return AuthorizationRequest(
        card=card_declined_stolen(),
        amount=default_amount(),
        merchant=default_merchant(),
        description="Test decline - stolen card",
    )


def auth_request_expired_card() -> AuthorizationRequest:
    return AuthorizationRequest(
        card=card_declined_expired(),
        amount=default_amount(),
        merchant=default_merchant(),
        description="Test decline - expired card",
    )


def auth_request_high_value(currency: str = "USD") -> AuthorizationRequest:
    """Create a high-value transaction (common in fraud scenarios)."""
    return AuthorizationRequest(
        card=card_approved_visa(),
        amount=default_amount(5000000, currency),  # $50,000
        merchant=default_merchant(),
        description="High-value test authorization",
    )


def auth_request_micro(currency: str = "USD") -> AuthorizationRequest:
    """Create a micro-transaction (common edge case)."""
    return AuthorizationRequest(
        card=card_approved_visa(),
        amount=default_amount(1, currency),  # $0.01
        merchant=default_merchant(),
        description="Micro test authorization",
    )

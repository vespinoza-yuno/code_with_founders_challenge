"""Unit tests for contract models validation."""

import pytest
from pydantic import ValidationError

from src.contracts.authorization import (
    Amount,
    AuthorizationResponse,
    CardData,
    MerchantData,
)
from src.contracts.enums import AuthorizationStatus, CardNetwork
from src.contracts.webhook import WebhookPayload


class TestCardData:
    def test_valid_visa_card(self):
        card = CardData(
            number="4111111111111111",
            expiration_month=12,
            expiration_year=30,
            cvv="123",
            holder_name="TEST USER",
        )
        assert card.number == "4111111111111111"

    def test_card_number_too_short(self):
        with pytest.raises(ValidationError):
            CardData(number="411", expiration_month=12, expiration_year=30, cvv="123", holder_name="X")

    def test_cvv_too_short(self):
        with pytest.raises(ValidationError):
            CardData(number="4111111111111111", expiration_month=12, expiration_year=30, cvv="1", holder_name="X")

    def test_expiration_month_out_of_range(self):
        with pytest.raises(ValidationError):
            CardData(number="4111111111111111", expiration_month=13, expiration_year=30, cvv="123", holder_name="X")


class TestAmount:
    def test_valid_amount(self):
        amt = Amount(value=10000, currency="USD")
        assert amt.value == 10000
        assert amt.currency == "USD"

    def test_negative_amount_rejected(self):
        with pytest.raises(ValidationError):
            Amount(value=-1, currency="USD")

    def test_invalid_currency_format(self):
        with pytest.raises(ValidationError):
            Amount(value=100, currency="usd")  # Must be uppercase

    def test_zero_amount_valid(self):
        amt = Amount(value=0, currency="USD")
        assert amt.value == 0


class TestAuthorizationResponse:
    def test_response_has_defaults(self):
        resp = AuthorizationResponse(
            status=AuthorizationStatus.AUTHORIZED,
            amount=Amount(value=10000, currency="USD"),
            card_last_four="1111",
            card_network=CardNetwork.VISA,
            merchant=MerchantData(merchant_id="m1", merchant_name="Test", mcc="5411"),
            idempotency_key="test-key-123",
        )
        assert resp.authorization_id  # auto-generated UUID
        assert resp.created_at is not None
        assert resp.is_retry is False
        assert resp.attempt_number == 1


class TestWebhookPayload:
    def test_webhook_has_event_id(self):
        auth_resp = AuthorizationResponse(
            status=AuthorizationStatus.AUTHORIZED,
            amount=Amount(value=5000, currency="USD"),
            card_last_four="0004",
            card_network=CardNetwork.MASTERCARD,
            merchant=MerchantData(merchant_id="m2", merchant_name="Shop", mcc="5411"),
            idempotency_key="key-456",
        )
        from src.contracts.enums import WebhookEvent
        webhook = WebhookPayload(
            event_type=WebhookEvent.AUTHORIZATION_APPROVED,
            authorization=auth_resp,
            idempotency_key="key-456",
        )
        assert webhook.event_id  # auto-generated
        assert webhook.attempt_number == 1

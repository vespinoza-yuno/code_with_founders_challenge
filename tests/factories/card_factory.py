"""Test card data factories for various authorization scenarios."""

from __future__ import annotations

from src.contracts.authorization import CardData
from src.contracts.enums import CardNetwork

# --- Well-known test card numbers ------------------------------------------

APPROVED_VISA = "4111111111111111"
APPROVED_MASTERCARD = "5500000000000004"
APPROVED_AMEX = "378282246310005"

DECLINED_INSUFFICIENT_FUNDS = "4000000000009995"
DECLINED_STOLEN_CARD = "4000000000009987"
DECLINED_EXPIRED_CARD = "4000000000000069"
DECLINED_INVALID_CVV = "4000000000000127"
DECLINED_DO_NOT_HONOR = "4000000000000002"


def card_approved_visa() -> CardData:
    return CardData(
        number=APPROVED_VISA,
        expiration_month=12,
        expiration_year=30,
        cvv="123",
        holder_name="TEST CARDHOLDER",
        network=CardNetwork.VISA,
    )


def card_approved_mastercard() -> CardData:
    return CardData(
        number=APPROVED_MASTERCARD,
        expiration_month=12,
        expiration_year=30,
        cvv="456",
        holder_name="TEST CARDHOLDER",
        network=CardNetwork.MASTERCARD,
    )


def card_approved_amex() -> CardData:
    return CardData(
        number=APPROVED_AMEX,
        expiration_month=12,
        expiration_year=30,
        cvv="1234",
        holder_name="TEST CARDHOLDER",
        network=CardNetwork.AMEX,
    )


def card_declined_insufficient_funds() -> CardData:
    return CardData(
        number=DECLINED_INSUFFICIENT_FUNDS,
        expiration_month=12,
        expiration_year=30,
        cvv="123",
        holder_name="DECLINE CARDHOLDER",
        network=CardNetwork.VISA,
    )


def card_declined_stolen() -> CardData:
    return CardData(
        number=DECLINED_STOLEN_CARD,
        expiration_month=12,
        expiration_year=30,
        cvv="123",
        holder_name="STOLEN CARDHOLDER",
        network=CardNetwork.VISA,
    )


def card_declined_expired() -> CardData:
    return CardData(
        number=DECLINED_EXPIRED_CARD,
        expiration_month=1,
        expiration_year=24,
        cvv="123",
        holder_name="EXPIRED CARDHOLDER",
        network=CardNetwork.VISA,
    )

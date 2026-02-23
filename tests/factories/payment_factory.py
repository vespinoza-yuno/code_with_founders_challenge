"""Payment request data factory for generating test payment payloads."""

import uuid

from faker import Faker

from tests.factories.card_factory import APPROVED_VISA, card_to_dict

fake = Faker()


def build_payment_request(
    amount: str = "100.00",
    currency: str = "USD",
    card=None,
    idempotency_key: str | None = None,
    merchant_reference: str | None = None,
    account_id: str | None = None,
    description: str | None = None,
    customer: dict | None = None,
) -> dict:
    """Build a payment request payload.

    Args:
        amount: Payment amount as string.
        currency: ISO 4217 currency code.
        card: TestCard instance. Defaults to APPROVED_VISA.
        idempotency_key: Optional idempotency key. Auto-generated if None.
        merchant_reference: Optional merchant reference. Auto-generated if None.
        account_id: Optional account ID.
        description: Optional payment description.
        customer: Optional customer data dict.

    Returns:
        Dict ready to POST to /v1/payments.
    """
    if card is None:
        card = APPROVED_VISA

    payload = {
        "amount": amount,
        "currency": currency,
        "payment_method": card_to_dict(card),
        "merchant_reference": merchant_reference or f"ref-{uuid.uuid4().hex[:12]}",
    }

    if idempotency_key is not None:
        payload["idempotency_key"] = idempotency_key

    if account_id is not None:
        payload["account_id"] = account_id

    if description is not None:
        payload["description"] = description

    if customer is not None:
        payload["customer"] = customer

    return payload


def build_payment_request_minimal(
    amount: str = "100.00",
    currency: str = "USD",
    idempotency_key: str | None = None,
) -> dict:
    """Build a minimal payment request with only required fields."""
    payload = {
        "amount": amount,
        "currency": currency,
        "payment_method": card_to_dict(APPROVED_VISA),
    }
    if idempotency_key is not None:
        payload["idempotency_key"] = idempotency_key
    return payload


def build_payment_request_maximal(
    amount: str = "100.00",
    currency: str = "USD",
    idempotency_key: str | None = None,
) -> dict:
    """Build a payment request with all optional fields populated."""
    return build_payment_request(
        amount=amount,
        currency=currency,
        idempotency_key=idempotency_key or f"key-{uuid.uuid4().hex[:16]}",
        merchant_reference=f"order-{fake.random_int(10000, 99999)}",
        account_id=f"acct_{fake.random_int(100, 999)}",
        description=f"Payment for order {fake.bs()}",
        customer={
            "email": fake.email(),
            "first_name": fake.first_name(),
            "last_name": fake.last_name(),
            "phone": fake.phone_number(),
            "country": fake.country_code(),
        },
    )


def unique_idempotency_key(prefix: str = "test") -> str:
    """Generate a unique idempotency key for test isolation."""
    return f"{prefix}-{uuid.uuid4().hex}"

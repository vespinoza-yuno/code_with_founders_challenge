"""Test card data factory for various payment scenarios."""

from dataclasses import dataclass
from faker import Faker

fake = Faker()


@dataclass(frozen=True)
class TestCard:
    number: str
    expiration_month: int
    expiration_year: int
    security_code: str
    holder_name: str
    brand: str


# Pre-defined test cards for deterministic scenarios
APPROVED_VISA = TestCard(
    number="4111111111111111",
    expiration_month=12,
    expiration_year=2030,
    security_code="123",
    holder_name="APPROVED USER",
    brand="VISA",
)

APPROVED_MASTERCARD = TestCard(
    number="5500000000000004",
    expiration_month=12,
    expiration_year=2030,
    security_code="456",
    holder_name="APPROVED USER",
    brand="MASTERCARD",
)

DECLINED_INSUFFICIENT_FUNDS = TestCard(
    number="4000000000000002",
    expiration_month=12,
    expiration_year=2030,
    security_code="123",
    holder_name="INSUFFICIENT FUNDS",
    brand="VISA",
)

DECLINED_STOLEN_CARD = TestCard(
    number="4000000000000010",
    expiration_month=12,
    expiration_year=2030,
    security_code="123",
    holder_name="STOLEN CARD",
    brand="VISA",
)

DECLINED_EXPIRED_CARD = TestCard(
    number="4000000000000028",
    expiration_month=1,
    expiration_year=2020,
    security_code="123",
    holder_name="EXPIRED CARD",
    brand="VISA",
)

THREE_DS_CHALLENGE = TestCard(
    number="4000000000003220",
    expiration_month=12,
    expiration_year=2030,
    security_code="123",
    holder_name="3DS CHALLENGE",
    brand="VISA",
)

CARDS_BY_SCENARIO = {
    "approved": APPROVED_VISA,
    "approved_visa": APPROVED_VISA,
    "approved_mastercard": APPROVED_MASTERCARD,
    "insufficient_funds": DECLINED_INSUFFICIENT_FUNDS,
    "stolen_card": DECLINED_STOLEN_CARD,
    "expired_card": DECLINED_EXPIRED_CARD,
    "3ds_challenge": THREE_DS_CHALLENGE,
}


def get_card(scenario: str = "approved") -> TestCard:
    """Get a test card for a specific scenario."""
    return CARDS_BY_SCENARIO[scenario]


def random_card(brand: str = "VISA") -> TestCard:
    """Generate a random test card using Faker."""
    prefixes = {"VISA": "4", "MASTERCARD": "5"}
    prefix = prefixes.get(brand, "4")
    number = prefix + "".join([str(fake.random_digit()) for _ in range(15)])
    return TestCard(
        number=number,
        expiration_month=fake.random_int(1, 12),
        expiration_year=fake.random_int(2026, 2035),
        security_code=str(fake.random_int(100, 999)),
        holder_name=fake.name().upper(),
        brand=brand,
    )


def card_to_dict(card: TestCard) -> dict:
    """Convert a TestCard to a dict suitable for API requests."""
    return {
        "type": "CARD",
        "card": {
            "number": card.number,
            "expiration_month": card.expiration_month,
            "expiration_year": card.expiration_year,
            "security_code": card.security_code,
            "holder_name": card.holder_name,
        },
    }

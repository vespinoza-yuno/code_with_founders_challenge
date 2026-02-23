"""Shared enums for the payment authorization system."""

from enum import StrEnum


class AuthorizationStatus(StrEnum):
    PENDING = "pending"
    AUTHORIZED = "authorized"
    DECLINED = "declined"
    FAILED = "failed"
    TIMEOUT = "timeout"


class DeclineReason(StrEnum):
    INSUFFICIENT_FUNDS = "insufficient_funds"
    CARD_EXPIRED = "card_expired"
    INVALID_CVV = "invalid_cvv"
    DO_NOT_HONOR = "do_not_honor"
    FRAUD_SUSPECTED = "fraud_suspected"
    STOLEN_CARD = "stolen_card"
    CLOSED_ACCOUNT = "closed_account"


class CardNetwork(StrEnum):
    VISA = "visa"
    MASTERCARD = "mastercard"
    AMEX = "amex"


class WebhookEvent(StrEnum):
    AUTHORIZATION_APPROVED = "authorization.approved"
    AUTHORIZATION_DECLINED = "authorization.declined"
    AUTHORIZATION_FAILED = "authorization.failed"
    AUTHORIZATION_VOIDED = "authorization.voided"


# Decline reasons that are retryable (soft declines)
SOFT_DECLINE_REASONS = {
    DeclineReason.INSUFFICIENT_FUNDS,
    DeclineReason.DO_NOT_HONOR,
}

# Decline reasons that should never be retried (hard declines)
HARD_DECLINE_REASONS = {
    DeclineReason.CARD_EXPIRED,
    DeclineReason.INVALID_CVV,
    DeclineReason.FRAUD_SUSPECTED,
    DeclineReason.STOLEN_CARD,
    DeclineReason.CLOSED_ACCOUNT,
}

# HTTP status codes that are retryable
RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}

# HTTP status codes that should not be retried (client errors)
NON_RETRYABLE_HTTP_CODES = {400, 401, 403, 404, 422}

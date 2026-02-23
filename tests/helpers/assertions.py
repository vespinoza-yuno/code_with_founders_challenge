"""Custom assertion helpers for payment authorization testing."""

from __future__ import annotations

from typing import Any

from .api_client import PaymentAPIClient


def assert_single_charge(api_client: PaymentAPIClient, idempotency_key: str) -> None:
    """Assert exactly one processed transaction exists for the given idempotency key."""
    transactions = api_client.get_transactions_for_key(idempotency_key)
    processed = [t for t in transactions if t.get("was_actually_processed")]
    assert len(processed) == 1, (
        f"Expected exactly 1 processed transaction for key '{idempotency_key}', "
        f"found {len(processed)}. All attempts: {len(transactions)}"
    )


def assert_no_double_charge(api_client: PaymentAPIClient, idempotency_key: str) -> None:
    """Verify the double-charge incident did NOT occur.

    Checks that at most one transaction with status 'authorized' exists.
    """
    transactions = api_client.get_transactions_for_key(idempotency_key)
    authorized = [t for t in transactions if t.get("status") == "authorized" and t.get("was_actually_processed")]
    assert len(authorized) <= 1, (
        f"DOUBLE CHARGE DETECTED for key '{idempotency_key}': "
        f"{len(authorized)} authorized transactions found. "
        f"Transaction IDs: {[t['transaction_id'] for t in authorized]}"
    )


def assert_exactly_n_transactions(
    api_client: PaymentAPIClient,
    idempotency_key: str,
    expected_count: int,
) -> None:
    """Assert exactly N transactions recorded for the key."""
    transactions = api_client.get_transactions_for_key(idempotency_key)
    assert len(transactions) == expected_count, (
        f"Expected {expected_count} transaction(s) for key '{idempotency_key}', "
        f"found {len(transactions)}"
    )


def assert_webhook_matches_authorization(
    webhook: dict[str, Any],
    authorization: dict[str, Any],
) -> None:
    """Verify webhook payload is consistent with the authorization response."""
    webhook_auth = webhook.get("authorization", {})
    assert webhook_auth.get("authorization_id") == authorization.get("authorization_id"), (
        f"Webhook authorization_id mismatch: "
        f"{webhook_auth.get('authorization_id')} != {authorization.get('authorization_id')}"
    )
    assert webhook_auth.get("amount") == authorization.get("amount"), (
        f"Webhook amount mismatch: "
        f"{webhook_auth.get('amount')} != {authorization.get('amount')}"
    )
    assert webhook.get("idempotency_key") == authorization.get("idempotency_key"), (
        f"Webhook idempotency_key mismatch: "
        f"{webhook.get('idempotency_key')} != {authorization.get('idempotency_key')}"
    )


def assert_idempotency_replayed(response: Any) -> None:
    """Assert the response was served from the idempotency cache."""
    assert response.headers.get("X-Idempotency-Replayed") == "true", (
        "Expected X-Idempotency-Replayed: true header but it was "
        f"'{response.headers.get('X-Idempotency-Replayed', 'missing')}'"
    )


def assert_idempotency_not_replayed(response: Any) -> None:
    """Assert the response was NOT served from cache (fresh processing)."""
    replayed = response.headers.get("X-Idempotency-Replayed", "false")
    assert replayed != "true", "Expected a fresh response but got an idempotency replay"

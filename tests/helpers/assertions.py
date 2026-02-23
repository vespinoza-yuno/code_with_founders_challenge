"""Custom assertion helpers for payment tests.

Provides domain-specific assertions that produce clear error messages
when tests fail, making it easy to diagnose double-charge bugs.
"""


def assert_single_payment(payments: list[dict], msg: str = "") -> dict:
    """Assert exactly one payment exists and return it."""
    context = f" ({msg})" if msg else ""
    assert len(payments) == 1, (
        f"Expected exactly 1 payment, found {len(payments)}{context}. "
        f"IDs: {[p.get('id', '?') for p in payments]}"
    )
    return payments[0]


def assert_no_double_charge(responses: list[dict]) -> None:
    """Assert that multiple responses all reference the same payment (no duplicates)."""
    payment_ids = {r.get("id") for r in responses if r and r.get("id")}
    assert len(payment_ids) <= 1, (
        f"DOUBLE CHARGE DETECTED! Found {len(payment_ids)} distinct payment IDs: {payment_ids}. "
        "Multiple charges were created for what should have been a single payment."
    )


def assert_payment_status(payment: dict, expected_status: str) -> None:
    """Assert a payment has the expected status."""
    actual = payment.get("status")
    assert actual == expected_status, (
        f"Expected payment {payment.get('id', '?')} status '{expected_status}', "
        f"got '{actual}'"
    )


def assert_payment_amount(payment: dict, expected_amount: str, expected_currency: str) -> None:
    """Assert a payment has the expected amount and currency."""
    assert payment.get("amount") == expected_amount, (
        f"Expected amount '{expected_amount}', got '{payment.get('amount')}'"
    )
    assert payment.get("currency") == expected_currency, (
        f"Expected currency '{expected_currency}', got '{payment.get('currency')}'"
    )


def assert_idempotent_responses(response_a: dict, response_b: dict) -> None:
    """Assert two responses are idempotent (same payment ID, same status)."""
    id_a = response_a.get("id")
    id_b = response_b.get("id")
    assert id_a == id_b, (
        f"Idempotency violated: first response ID='{id_a}', second ID='{id_b}'. "
        "Expected the same payment to be returned for duplicate requests."
    )
    status_a = response_a.get("status")
    status_b = response_b.get("status")
    assert status_a == status_b, (
        f"Idempotent responses have different statuses: '{status_a}' vs '{status_b}'"
    )


def assert_conflict_response(status_code: int, body: dict | None = None) -> None:
    """Assert a 409 Conflict response for idempotency violations."""
    assert status_code == 409, (
        f"Expected 409 Conflict, got {status_code}"
    )
    if body:
        error = body.get("detail", body.get("error", ""))
        assert "mismatch" in error.lower() or "conflict" in error.lower(), (
            f"409 response should mention payload mismatch, got: {error}"
        )


def assert_webhook_count(webhooks: list[dict], expected: int) -> None:
    """Assert the exact number of webhooks received."""
    actual = len(webhooks)
    assert actual == expected, (
        f"Expected {expected} webhook(s), received {actual}. "
        f"Payment IDs in webhooks: {[w.get('payment_id', '?') for w in webhooks]}"
    )


def assert_webhook_payload(webhook: dict, expected_status: str, expected_amount: str | None = None) -> None:
    """Assert a webhook payload has expected fields."""
    assert webhook.get("status") == expected_status, (
        f"Webhook status: expected '{expected_status}', got '{webhook.get('status')}'"
    )
    if expected_amount:
        assert webhook.get("amount") == expected_amount, (
            f"Webhook amount: expected '{expected_amount}', got '{webhook.get('amount')}'"
        )


def assert_retry_backoff(timestamps: list[float], base_ms: float, tolerance: float = 0.5) -> None:
    """Assert retry timestamps follow exponential backoff pattern.

    Args:
        timestamps: Monotonic timestamps of each attempt.
        base_ms: Base backoff interval in milliseconds.
        tolerance: Allowed deviation factor (0.5 = 50% tolerance).
    """
    if len(timestamps) < 2:
        return

    base_s = base_ms / 1000.0
    for i in range(1, len(timestamps)):
        actual_interval = timestamps[i] - timestamps[i - 1]
        expected_interval = base_s * (2 ** (i - 1))
        lower = expected_interval * (1 - tolerance)
        upper = expected_interval * (1 + tolerance)
        assert lower <= actual_interval <= upper, (
            f"Retry interval {i}: expected ~{expected_interval:.2f}s "
            f"(range {lower:.2f}-{upper:.2f}s), got {actual_interval:.2f}s"
        )


def assert_exactly_n_authorized(responses: list[dict], n: int = 1) -> None:
    """Assert exactly N responses have AUTHORIZED status."""
    authorized = [r for r in responses if r and r.get("status") == "AUTHORIZED"]
    assert len(authorized) == n, (
        f"Expected exactly {n} AUTHORIZED payment(s), found {len(authorized)}. "
        f"All statuses: {[r.get('status') for r in responses if r]}"
    )

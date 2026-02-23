"""Unit tests for the retry policy logic (no network, pure logic)."""

import pytest

from src.payment_gateway.retry_policy import RetryPolicy


class TestShouldRetry:
    """Tests for RetryPolicy.should_retry()."""

    def test_first_attempt_timeout_should_retry(self):
        policy = RetryPolicy(max_retries=3)
        assert policy.should_retry(attempt=0, http_status=None) is True

    def test_last_attempt_timeout_should_not_retry(self):
        policy = RetryPolicy(max_retries=3)
        assert policy.should_retry(attempt=3, http_status=None) is False

    def test_exceeds_max_retries(self):
        policy = RetryPolicy(max_retries=2)
        assert policy.should_retry(attempt=2, http_status=None) is False
        assert policy.should_retry(attempt=3, http_status=None) is False

    @pytest.mark.parametrize("http_status", [500, 502, 503, 504, 408, 429])
    def test_retryable_http_codes(self, http_status):
        policy = RetryPolicy(max_retries=3)
        assert policy.should_retry(attempt=0, http_status=http_status) is True

    @pytest.mark.parametrize("http_status", [400, 401, 403, 404, 422])
    def test_non_retryable_http_codes(self, http_status):
        policy = RetryPolicy(max_retries=3)
        assert policy.should_retry(attempt=0, http_status=http_status) is False

    def test_hard_decline_never_retries(self):
        policy = RetryPolicy(max_retries=3)
        assert policy.should_retry(attempt=0, decline_reason="stolen_card") is False
        assert policy.should_retry(attempt=0, decline_reason="card_expired") is False
        assert policy.should_retry(attempt=0, decline_reason="fraud_suspected") is False

    def test_http_200_does_not_retry(self):
        policy = RetryPolicy(max_retries=3)
        assert policy.should_retry(attempt=0, http_status=200) is False

    def test_zero_max_retries(self):
        policy = RetryPolicy(max_retries=0)
        assert policy.should_retry(attempt=0, http_status=None) is False


class TestGetDelay:
    """Tests for RetryPolicy.get_delay_ms() exponential backoff."""

    def test_first_retry_delay(self):
        policy = RetryPolicy(base_delay_ms=1000, backoff_multiplier=2, jitter=False)
        assert policy.get_delay_ms(attempt=0) == 1000.0

    def test_second_retry_doubles(self):
        policy = RetryPolicy(base_delay_ms=1000, backoff_multiplier=2, jitter=False)
        assert policy.get_delay_ms(attempt=1) == 2000.0

    def test_third_retry_quadruples(self):
        policy = RetryPolicy(base_delay_ms=1000, backoff_multiplier=2, jitter=False)
        assert policy.get_delay_ms(attempt=2) == 4000.0

    def test_delay_capped_at_max(self):
        policy = RetryPolicy(base_delay_ms=1000, backoff_multiplier=2, max_delay_ms=3000, jitter=False)
        assert policy.get_delay_ms(attempt=5) == 3000.0

    def test_jitter_adds_randomness(self):
        policy = RetryPolicy(base_delay_ms=1000, backoff_multiplier=2, jitter=True)
        delays = {policy.get_delay_ms(attempt=0) for _ in range(20)}
        # With jitter, we should get varied results
        assert len(delays) > 1

    def test_jitter_stays_within_bounds(self):
        policy = RetryPolicy(base_delay_ms=1000, backoff_multiplier=2, jitter=True)
        for _ in range(100):
            delay = policy.get_delay_ms(attempt=0)
            assert 500.0 <= delay <= 1000.0  # 0.5x to 1.0x of base

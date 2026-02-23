"""Shared pytest fixtures for the payment retry test suite.

Provides mock server lifecycle management, webhook capture, retry client,
and factory helpers. Each test gets a fresh server state for isolation.
"""

import asyncio
import uuid

import httpx
import pytest
import uvicorn

from tests.factories.card_factory import APPROVED_VISA, card_to_dict
from tests.factories.payment_factory import build_payment_request, unique_idempotency_key
from tests.helpers.retry_client import PaymentRetryClient, RetryConfig
from tests.helpers.webhook_capture import WebhookCaptureServer


# ---------------------------------------------------------------------------
# Mock server lifecycle
# ---------------------------------------------------------------------------

MOCK_HOST = "127.0.0.1"
MOCK_PORT = 8099


class MockServerProcess:
    """Manages the mock server in a background thread."""

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self._server: uvicorn.Server | None = None
        self._thread = None

    async def start(self):
        import sys
        import threading

        sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src"))
        from mock_server.app import create_app

        app = create_app()
        config = uvicorn.Config(
            app,
            host=self.host,
            port=self.port,
            log_level="warning",
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()

        # Wait for server to be ready
        async with httpx.AsyncClient() as client:
            for _ in range(50):
                try:
                    resp = await client.post(
                        f"http://{self.host}:{self.port}/v1/mock/reset"
                    )
                    if resp.status_code == 200:
                        return
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(0.1)
            raise RuntimeError("Mock server failed to start within 5 seconds")

    async def stop(self):
        if self._server:
            self._server.should_exit = True
            if self._thread:
                self._thread.join(timeout=5)


_mock_server: MockServerProcess | None = None


@pytest.fixture(scope="session")
def event_loop():
    """Create a session-scoped event loop for async fixtures."""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="session")
async def mock_server():
    """Start the mock server once for the entire test session."""
    global _mock_server
    _mock_server = MockServerProcess(MOCK_HOST, MOCK_PORT)
    await _mock_server.start()
    yield _mock_server
    await _mock_server.stop()


@pytest.fixture
def mock_base_url(mock_server) -> str:
    """Base URL of the running mock server."""
    return f"http://{MOCK_HOST}:{MOCK_PORT}"


# ---------------------------------------------------------------------------
# State reset per test
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
async def reset_mock_state(mock_server):
    """Reset mock server state before each test for isolation."""
    async with httpx.AsyncClient() as client:
        await client.post(f"http://{MOCK_HOST}:{MOCK_PORT}/v1/mock/reset")
    yield


# ---------------------------------------------------------------------------
# HTTP client for direct API calls
# ---------------------------------------------------------------------------


@pytest.fixture
async def api_client(mock_base_url) -> httpx.AsyncClient:
    """Raw httpx client for direct API calls (no retry logic)."""
    async with httpx.AsyncClient(
        base_url=mock_base_url, timeout=httpx.Timeout(10.0)
    ) as client:
        yield client


@pytest.fixture
async def fast_client(mock_base_url) -> httpx.AsyncClient:
    """Client with short timeout for testing timeout scenarios."""
    async with httpx.AsyncClient(
        base_url=mock_base_url, timeout=httpx.Timeout(2.0)
    ) as client:
        yield client


# ---------------------------------------------------------------------------
# Retry client (SUT)
# ---------------------------------------------------------------------------


@pytest.fixture
def retry_config() -> RetryConfig:
    """Default retry configuration."""
    return RetryConfig(
        max_retries=3,
        timeout_ms=5000,
        backoff_base_ms=1000,
        backoff_max_ms=30000,
    )


@pytest.fixture
async def retry_client(mock_base_url, retry_config) -> PaymentRetryClient:
    """Payment retry client (the SUT) connected to the mock server."""
    async with PaymentRetryClient(mock_base_url, retry_config) as client:
        yield client


# ---------------------------------------------------------------------------
# Webhook capture
# ---------------------------------------------------------------------------


@pytest.fixture
async def webhook_capture() -> WebhookCaptureServer:
    """Per-test webhook capture server."""
    server = WebhookCaptureServer()
    await server.start()
    yield server
    await server.stop()


# ---------------------------------------------------------------------------
# Mock server configuration helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def configure_mock(api_client):
    """Helper to configure mock server scenario."""

    async def _configure(**kwargs):
        resp = await api_client.post("/v1/mock/configure", json=kwargs)
        assert resp.status_code == 200, f"Failed to configure mock: {resp.text}"
        return resp.json()

    return _configure


@pytest.fixture
def get_request_count(api_client):
    """Helper to get the number of requests received by mock server."""

    async def _count():
        resp = await api_client.get("/v1/mock/requests/count")
        return resp.json().get("count", 0)

    return _count


@pytest.fixture
def get_mock_requests(api_client):
    """Helper to get all requests logged by mock server."""

    async def _requests():
        resp = await api_client.get("/v1/mock/requests")
        return resp.json()

    return _requests


@pytest.fixture
def get_mock_webhooks(api_client):
    """Helper to get all webhooks delivered by mock server."""

    async def _webhooks():
        resp = await api_client.get("/v1/mock/webhooks")
        return resp.json()

    return _webhooks


# ---------------------------------------------------------------------------
# Payment factory shortcuts
# ---------------------------------------------------------------------------


@pytest.fixture
def payment_payload():
    """Generate a payment request payload with a unique idempotency key."""

    def _build(
        amount="100.00",
        currency="USD",
        idempotency_key=None,
        account_id=None,
    ):
        # Use sentinel to distinguish "not provided" from "explicitly empty"
        key = idempotency_key if idempotency_key is not None else unique_idempotency_key()
        return build_payment_request(
            amount=amount,
            currency=currency,
            idempotency_key=key,
            account_id=account_id,
        )

    return _build


@pytest.fixture
def unique_key():
    """Generate a unique idempotency key."""
    return unique_idempotency_key

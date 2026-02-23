"""Root conftest — session-scoped server lifecycle and shared fixtures.

Starts the mock acquirer and webhook receiver as subprocess servers before
any test runs, then tears them down at the end of the session.  Every
individual test gets a clean state via the ``autouse`` reset fixture.
"""

from __future__ import annotations

import subprocess
import sys
import time

import httpx
import pytest

from tests.helpers.api_client import PaymentAPIClient

# ---------------------------------------------------------------------------
# Port configuration
# ---------------------------------------------------------------------------

MOCK_ACQUIRER_PORT = 8901
WEBHOOK_RECEIVER_PORT = 8902

MOCK_ACQUIRER_URL = f"http://127.0.0.1:{MOCK_ACQUIRER_PORT}"
WEBHOOK_RECEIVER_URL = f"http://127.0.0.1:{WEBHOOK_RECEIVER_PORT}"


# ---------------------------------------------------------------------------
# Server lifecycle helpers
# ---------------------------------------------------------------------------

def _wait_for_server(url: str, timeout: float = 15.0) -> None:
    """Poll *url*/health until it returns 200 or *timeout* is exceeded."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{url}/health", timeout=2.0)
            if resp.status_code == 200:
                return
        except (httpx.ConnectError, httpx.TimeoutException):
            pass
        time.sleep(0.2)
    raise TimeoutError(f"Server at {url} did not become healthy within {timeout}s")


# ---------------------------------------------------------------------------
# Session-scoped fixtures — server processes
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def mock_acquirer_url():
    """Start mock acquirer server for the entire test session."""
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn",
            "src.mock_acquirer.app:app",
            "--host", "127.0.0.1",
            "--port", str(MOCK_ACQUIRER_PORT),
            "--log-level", "warning",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_server(MOCK_ACQUIRER_URL)
        yield MOCK_ACQUIRER_URL
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@pytest.fixture(scope="session")
def webhook_receiver_url():
    """Start webhook receiver for the entire test session."""
    proc = subprocess.Popen(
        [
            sys.executable, "-m", "uvicorn",
            "src.webhook_receiver.app:app",
            "--host", "127.0.0.1",
            "--port", str(WEBHOOK_RECEIVER_PORT),
            "--log-level", "warning",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_server(WEBHOOK_RECEIVER_URL)
        yield WEBHOOK_RECEIVER_URL
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


# ---------------------------------------------------------------------------
# Per-test fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_state(mock_acquirer_url, webhook_receiver_url):
    """Reset all mock state before *and* after every test for perfect isolation."""
    httpx.post(f"{mock_acquirer_url}/_admin/reset", timeout=5.0)
    httpx.post(f"{webhook_receiver_url}/reset", timeout=5.0)
    yield
    httpx.post(f"{mock_acquirer_url}/_admin/reset", timeout=5.0)
    httpx.post(f"{webhook_receiver_url}/reset", timeout=5.0)


@pytest.fixture
def api_client(mock_acquirer_url) -> PaymentAPIClient:
    """A pre-configured API client pointing at the mock acquirer."""
    client = PaymentAPIClient(base_url=mock_acquirer_url)
    yield client
    client.close()


@pytest.fixture
def configure_acquirer(mock_acquirer_url):
    """Return a callable that updates the mock acquirer behaviour at runtime."""
    def _configure(**kwargs):
        resp = httpx.post(f"{mock_acquirer_url}/_admin/config", json=kwargs, timeout=5.0)
        assert resp.status_code == 200, f"Failed to configure acquirer: {resp.text}"
        return resp.json()
    return _configure


@pytest.fixture
def webhook_url(webhook_receiver_url):
    """Return the full URL where webhooks should be delivered."""
    return f"{webhook_receiver_url}/webhooks"

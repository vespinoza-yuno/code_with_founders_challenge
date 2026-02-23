"""Behave environment hooks for the payment retry test suite.

Manages mock server lifecycle and per-scenario state reset.
"""

import asyncio
import sys
import threading
from pathlib import Path

import httpx
import uvicorn

# Ensure src is importable
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

MOCK_HOST = "127.0.0.1"
MOCK_PORT = 8097


def _run_async(coro):
    """Run async code from synchronous Behave hooks."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


def before_all(context):
    """Start mock server before all scenarios."""
    from mock_server.app import create_app

    app = create_app()
    config = uvicorn.Config(app, host=MOCK_HOST, port=MOCK_PORT, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    context.mock_server_instance = server
    context.base_url = f"http://{MOCK_HOST}:{MOCK_PORT}"

    # Wait for server
    async def wait():
        async with httpx.AsyncClient() as client:
            for _ in range(50):
                try:
                    resp = await client.post(f"{context.base_url}/v1/mock/reset")
                    if resp.status_code == 200:
                        return
                except httpx.ConnectError:
                    pass
                await asyncio.sleep(0.1)
        raise RuntimeError("Mock server did not start")

    _run_async(wait())


def before_scenario(context, scenario):
    """Reset state before each scenario."""
    context.payments = {}
    context.responses = []
    context.webhook_payloads = []
    context.last_response = None
    context.last_payload = None
    context.last_status_code = None
    context._payload_cache = {}
    context.last_timeout = False

    async def reset():
        async with httpx.AsyncClient() as client:
            await client.post(f"{context.base_url}/v1/mock/reset")

    _run_async(reset())


def after_all(context):
    """Stop mock server."""
    server = getattr(context, "mock_server_instance", None)
    if server:
        server.should_exit = True

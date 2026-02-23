"""Async webhook capture server for tests.

Runs a lightweight aiohttp server that captures incoming webhook deliveries,
making them available for test assertions. Each test gets its own capture
server instance via the pytest fixture to ensure isolation.
"""

import asyncio
from dataclasses import dataclass, field

from aiohttp import web


@dataclass
class CapturedWebhook:
    """A single captured webhook delivery."""

    payload: dict
    headers: dict
    received_at: float


@dataclass
class WebhookCaptureServer:
    """Captures webhook deliveries for test assertions."""

    host: str = "127.0.0.1"
    port: int = 0  # 0 = auto-assign
    _webhooks: list[CapturedWebhook] = field(default_factory=list)
    _app: web.Application | None = field(default=None, repr=False)
    _runner: web.AppRunner | None = field(default=None, repr=False)
    _site: web.TCPSite | None = field(default=None, repr=False)
    _fail_count: int = 0
    _fail_remaining: int = 0
    _webhook_event: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def url(self) -> str:
        """Base URL of the running capture server."""
        if self._site is None:
            raise RuntimeError("Server not started")
        return f"http://{self.host}:{self.port}/webhook"

    @property
    def webhooks(self) -> list[CapturedWebhook]:
        """All captured webhooks."""
        return list(self._webhooks)

    @property
    def webhook_count(self) -> int:
        """Number of captured webhooks."""
        return len(self._webhooks)

    @property
    def payloads(self) -> list[dict]:
        """Just the payloads of captured webhooks."""
        return [w.payload for w in self._webhooks]

    def configure_failures(self, fail_count: int) -> None:
        """Configure the server to fail the next N webhook deliveries."""
        self._fail_remaining = fail_count
        self._fail_count = fail_count

    def clear(self) -> None:
        """Clear all captured webhooks."""
        self._webhooks.clear()
        self._webhook_event.clear()

    async def wait_for_webhook(self, timeout: float = 10.0, count: int = 1) -> list[CapturedWebhook]:
        """Wait until at least `count` webhooks have been received."""
        deadline = asyncio.get_event_loop().time() + timeout
        while len(self._webhooks) < count:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                break
            self._webhook_event.clear()
            try:
                await asyncio.wait_for(self._webhook_event.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                break
        return list(self._webhooks)

    async def _handle_webhook(self, request: web.Request) -> web.Response:
        """Handle incoming webhook POST."""
        import time

        # Simulate endpoint failures if configured
        if self._fail_remaining > 0:
            self._fail_remaining -= 1
            return web.Response(status=500, text="Simulated failure")

        try:
            payload = await request.json()
        except Exception:
            return web.Response(status=400, text="Invalid JSON")

        captured = CapturedWebhook(
            payload=payload,
            headers=dict(request.headers),
            received_at=time.monotonic(),
        )
        self._webhooks.append(captured)
        self._webhook_event.set()

        return web.Response(status=200, text="OK")

    async def start(self) -> None:
        """Start the capture server."""
        self._app = web.Application()
        self._app.router.add_post("/webhook", self._handle_webhook)

        self._runner = web.AppRunner(self._app)
        await self._runner.setup()

        self._site = web.TCPSite(self._runner, self.host, self.port)
        await self._site.start()

        # Update port if auto-assigned
        if self.port == 0:
            sockets = self._site._server.sockets  # noqa: SLF001
            if sockets:
                self.port = sockets[0].getsockname()[1]

    async def stop(self) -> None:
        """Stop the capture server and clean up."""
        if self._site:
            await self._site.stop()
        if self._runner:
            await self._runner.cleanup()
        self._app = None
        self._runner = None
        self._site = None

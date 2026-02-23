"""Async runner utility for Behave step definitions.

Provides a way to call async code from synchronous Behave steps.
Extracted into a separate module to avoid circular imports and
duplicate step registration issues.
"""

import asyncio


def get_or_create_event_loop() -> asyncio.AbstractEventLoop:
    """Get the running event loop or create a new one."""
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


def run_async(coro):
    """Run an async coroutine from synchronous Behave steps."""
    loop = get_or_create_event_loop()
    return loop.run_until_complete(coro)

"""Helpers for firing concurrent requests to test race conditions."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx

from src.contracts.authorization import AuthorizationRequest


async def fire_concurrent_authorizations(
    base_url: str,
    request: AuthorizationRequest,
    idempotency_key: str,
    count: int = 2,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    """Fire N concurrent authorization requests with the SAME idempotency key.

    Returns a list of dicts with keys: status_code, body, headers, error.
    """
    results: list[dict[str, Any]] = []

    async def _send(client: httpx.AsyncClient, idx: int) -> dict[str, Any]:
        try:
            resp = await client.post(
                f"{base_url}/v1/authorizations",
                json=request.model_dump(),
                headers={
                    "Idempotency-Key": idempotency_key,
                    "X-Retry-Attempt": str(idx),
                },
                timeout=timeout,
            )
            return {
                "index": idx,
                "status_code": resp.status_code,
                "body": resp.json() if resp.status_code != 204 else None,
                "headers": dict(resp.headers),
                "error": None,
            }
        except httpx.TimeoutException:
            return {"index": idx, "status_code": None, "body": None, "headers": {}, "error": "timeout"}
        except Exception as e:
            return {"index": idx, "status_code": None, "body": None, "headers": {}, "error": str(e)}

    async with httpx.AsyncClient() as client:
        tasks = [asyncio.create_task(_send(client, i)) for i in range(count)]
        results = await asyncio.gather(*tasks)

    return list(results)


async def fire_concurrent_unique_authorizations(
    base_url: str,
    request: AuthorizationRequest,
    count: int = 10,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    """Fire N concurrent authorizations each with a UNIQUE idempotency key.

    Useful for load-like scenarios where each request should create a separate
    authorization.
    """

    async def _send(client: httpx.AsyncClient, idx: int) -> dict[str, Any]:
        key = str(uuid.uuid4())
        try:
            resp = await client.post(
                f"{base_url}/v1/authorizations",
                json=request.model_dump(),
                headers={
                    "Idempotency-Key": key,
                    "X-Retry-Attempt": "0",
                },
                timeout=timeout,
            )
            return {
                "index": idx,
                "idempotency_key": key,
                "status_code": resp.status_code,
                "body": resp.json(),
                "headers": dict(resp.headers),
                "error": None,
            }
        except Exception as e:
            return {
                "index": idx,
                "idempotency_key": key,
                "status_code": None,
                "body": None,
                "headers": {},
                "error": str(e),
            }

    async with httpx.AsyncClient() as client:
        tasks = [asyncio.create_task(_send(client, i)) for i in range(count)]
        results = await asyncio.gather(*tasks)

    return list(results)

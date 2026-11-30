"""Event-loop-scoped httpx.AsyncClient pool for low-latency LLM/TTS/STT reuse."""
from __future__ import annotations

import asyncio
import weakref

import httpx

_POOL: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = weakref.WeakKeyDictionary()


def get_http_client() -> httpx.AsyncClient:
    """Return a shared httpx.AsyncClient bound to the current running event loop."""
    loop = asyncio.get_running_loop()
    client = _POOL.get(loop)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=30.0),
            timeout=httpx.Timeout(20.0, connect=6.0),
        )
        _POOL[loop] = client
    return client


async def close_http_client() -> None:
    """Close and remove the pooled AsyncClient for the current event loop, if any."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    client = _POOL.pop(loop, None)
    if client is not None and not client.is_closed:
        await client.aclose()

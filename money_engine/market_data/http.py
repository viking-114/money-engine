from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any

import httpx


class PublicHttpClient:
    """Public-only HTTP client with timeout, bounded retries, and cooperative throttling."""

    def __init__(self, timeout: float, retries: int, retry_base: float, rate_per_second: float) -> None:
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(timeout), headers={"User-Agent": "money-engine/0.1"})
        self._retries = retries
        self._retry_base = retry_base
        self._minimum_interval = 1.0 / rate_per_second if rate_per_second > 0 else 0.0
        self._last_request = 0.0
        self._lock = asyncio.Lock()
        self._log = logging.getLogger("money_engine.http")

    async def close(self) -> None:
        await self._client.aclose()

    async def request_json(self, method: str, url: str, **kwargs: Any) -> Any:
        last_error: Exception | None = None
        for attempt in range(self._retries):
            try:
                async with self._lock:
                    wait = self._minimum_interval - (time.monotonic() - self._last_request)
                    if wait > 0:
                        await asyncio.sleep(wait)
                    self._last_request = time.monotonic()
                response = await self._client.request(method, url, **kwargs)
                if response.status_code == 429 or response.status_code >= 500:
                    raise httpx.HTTPStatusError("retryable response", request=response.request, response=response)
                response.raise_for_status()
                return response.json()
            except (httpx.TimeoutException, httpx.NetworkError, httpx.HTTPStatusError) as exc:
                last_error = exc
                status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                self._log.warning("public_request_failed", extra={"url": url, "attempt": attempt + 1, "status": status, "error": str(exc)})
                if attempt + 1 < self._retries:
                    await asyncio.sleep(self._retry_base * (2**attempt) + random.uniform(0, 0.2))
        raise RuntimeError(f"Public request failed after {self._retries} attempts: {url}: {last_error}")


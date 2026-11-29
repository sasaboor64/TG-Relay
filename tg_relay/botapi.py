"""Minimal async Telegram Bot API client with retries."""

from __future__ import annotations

import asyncio
import json
import logging

import httpx

log = logging.getLogger(__name__)


class BotApiError(RuntimeError):
    def __init__(self, method: str, payload: dict):
        self.payload = payload
        super().__init__(f"{method} failed: {payload.get('error_code')} {payload.get('description')}")

    @property
    def description(self) -> str:
        return str(self.payload.get("description", ""))


class BotApi:
    def __init__(self, token: str, client: httpx.AsyncClient | None = None, max_attempts: int = 4):
        self._base = f"https://api.telegram.org/bot{token}"
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        self._max_attempts = max_attempts

    async def aclose(self) -> None:
        await self._client.aclose()

    async def call(self, method: str, fields: dict, photo: bytes | None = None) -> dict:
        delay = 1.0
        for attempt in range(1, self._max_attempts + 1):
            try:
                if photo is None:
                    resp = await self._client.post(f"{self._base}/{method}", json=fields)
                else:
                    data = {k: json.dumps(v) if isinstance(v, (dict, list)) else str(v)
                            for k, v in fields.items()}
                    resp = await self._client.post(
                        f"{self._base}/{method}", data=data,
                        files={"photo": ("alert.jpg", photo, "image/jpeg")},
                    )
                payload = resp.json()
            except (httpx.TransportError, ValueError) as exc:
                if attempt == self._max_attempts:
                    raise
                log.warning("%s attempt %d network error: %s; retrying in %.0fs",
                            method, attempt, exc, delay)
                await asyncio.sleep(delay)
                delay *= 2
                continue

            if payload.get("ok"):
                return payload

            code = payload.get("error_code")
            retry_after = (payload.get("parameters") or {}).get("retry_after")
            if attempt < self._max_attempts and (code == 429 or (code or 0) >= 500):
                wait = float(retry_after or delay)
                log.warning("%s rate-limited/server error (%s); waiting %.0fs", method, code, wait)
                await asyncio.sleep(wait)
                delay *= 2
                continue
            raise BotApiError(method, payload)
        raise RuntimeError("unreachable")

    async def get_me(self) -> dict:
        return (await self.call("getMe", {}))["result"]

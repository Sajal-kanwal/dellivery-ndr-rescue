"""Shared TMS primitives: idempotency keys, errors, response helpers, and per-key rate limiting."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import deque
from typing import Any, Callable

import httpx

BACKOFF_DELAYS = (0.5, 1.0, 2.0, 4.0)


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_idempotency_key(tenant: str, ndr_id: str, action: str, payload: dict[str, Any]) -> str:
    raw = f"{tenant}|{ndr_id}|{action}|{canonical_json(payload)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class TMSClientError(Exception):
    def __init__(self, status_code: int, code: str, message: str, *, retryable: bool = False):
        super().__init__(f"TMS error {status_code} ({code}): {message}")
        self.status_code = status_code
        self.code = code
        self.message = message
        self.retryable = retryable


class PerKeyRateLimiter:
    """Sliding-window rate limiter held at 28 req/min per API key, giving writes priority over polling."""

    def __init__(
        self,
        max_per_minute: int = 28,
        poll_cap_per_minute: int = 20,
        window_seconds: float = 60.0,
        monotonic_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], Any] = asyncio.sleep,
    ):
        self.max_per_minute = max_per_minute
        self.poll_cap_per_minute = min(poll_cap_per_minute, max_per_minute)
        self.window_seconds = window_seconds
        self._mono = monotonic_fn
        self._sleep = sleep_fn
        self._timestamps: dict[str, deque[float]] = {}
        self._blocked_until: dict[str, float] = {}
        self._pending_writes: dict[str, int] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def _key_id(api_key: str) -> str:
        return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]

    def _prune(self, key_id: str, now: float) -> deque[float]:
        dq = self._timestamps.setdefault(key_id, deque())
        cutoff = now - self.window_seconds
        while dq and dq[0] <= cutoff:
            dq.popleft()
        return dq

    def note_retry_after(self, api_key: str, retry_after_seconds: float) -> None:
        key_id = self._key_id(api_key)
        until = self._mono() + max(0.1, retry_after_seconds)
        prev = self._blocked_until.get(key_id, 0.0)
        if until > prev:
            self._blocked_until[key_id] = until

    async def acquire(self, api_key: str, *, priority: str = "write") -> None:
        key_id = self._key_id(api_key)
        lock = self._locks.setdefault(key_id, asyncio.Lock())
        is_write = priority != "poll"
        if is_write:
            self._pending_writes[key_id] = self._pending_writes.get(key_id, 0) + 1
        try:
            while True:
                wait_for = 0.0
                async with lock:
                    now = self._mono()
                    blocked_until = self._blocked_until.get(key_id, 0.0)
                    if blocked_until > now:
                        wait_for = blocked_until - now
                    else:
                        dq = self._prune(key_id, now)
                        if not is_write and self._pending_writes.get(key_id, 0) > 0:
                            wait_for = 0.05
                        else:
                            cap = self.max_per_minute if is_write else self.poll_cap_per_minute
                            if len(dq) < cap:
                                dq.append(now)
                                return
                            oldest = dq[0]
                            wait_for = max(0.02, (oldest + self.window_seconds) - now + 0.01)
                await self._sleep(wait_for)
        finally:
            if is_write:
                self._pending_writes[key_id] = max(0, self._pending_writes.get(key_id, 1) - 1)


def _extract_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    for key in ("items", "data", "events", "ndrs", "results"):
        val = data.get(key)
        if isinstance(val, list):
            return val
    return []


def _extract_error_message(resp: httpx.Response) -> str:
    try:
        j = resp.json()
        if isinstance(j, dict):
            err = j.get("error")
            if isinstance(err, dict):
                return str(err.get("message") or err)
            return str(j.get("message") or j.get("detail") or j)
    except Exception:
        pass
    return resp.text[:300]


def _extract_error_code_and_message(resp: httpx.Response) -> tuple[str, str]:
    try:
        j = resp.json()
        if isinstance(j, dict):
            err = j.get("error")
            if isinstance(err, dict):
                return str(err.get("code") or f"HTTP_{resp.status_code}"), str(err.get("message") or err)
            return str(j.get("code") or f"HTTP_{resp.status_code}"), str(j.get("message") or j.get("detail") or j)
    except Exception:
        pass
    return f"HTTP_{resp.status_code}", resp.text[:300]

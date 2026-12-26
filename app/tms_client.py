"""Async HTTP client for Dellivery TMS API with rate limiting, retries, and idempotency."""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any, Callable

import httpx

from app.config import get_settings
from app.pii import mask_text
from app.tms_limiter import (
    BACKOFF_DELAYS,
    PerKeyRateLimiter,
    TMSClientError,
    _extract_error_code_and_message,
    _extract_error_message,
    _extract_items,
)

logger = logging.getLogger("dellivery.tms")


class TMSClient:
    """Async client for Dellivery TMS API with rate limiting, retries, and idempotency headers."""

    def __init__(
        self,
        base_url: str | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        rate_limiter: PerKeyRateLimiter | None = None,
        sleep_fn: Callable[[float], Any] = asyncio.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
        max_attempts: int = 5,
        timeout_seconds: float = 10.0,
    ):
        settings = get_settings()
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout_seconds,
        )
        self.rate_limiter = rate_limiter or PerKeyRateLimiter(sleep_fn=sleep_fn)
        self._sleep = sleep_fn
        self._jitter = jitter_fn
        self.max_attempts = max_attempts

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _full_url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        if not path.startswith("/"):
            path = "/" + path
        # Support both http_client with base_url set and standalone client
        if str(self._client.base_url):
            return path
        return f"{self.base_url}{path}"

    async def _request(
        self,
        method: str,
        path: str,
        api_key: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        priority: str = "write",
    ) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {api_key}"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key

        url = self._full_url(path)
        last_exc: Exception | None = None

        for attempt in range(1, self.max_attempts + 1):
            await self.rate_limiter.acquire(api_key, priority=priority)
            try:
                resp = await self._client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                logger.warning(
                    "TMS transport failure on %s %s (attempt %d/%d): %s",
                    method,
                    path,
                    attempt,
                    self.max_attempts,
                    type(exc).__name__,
                )
                if attempt >= self.max_attempts:
                    raise TMSClientError(
                        0,
                        "TRANSPORT_ERROR",
                        f"Lost response or network error: {type(exc).__name__}",
                        retryable=True,
                    ) from exc
                delay = BACKOFF_DELAYS[min(attempt - 1, len(BACKOFF_DELAYS) - 1)] + self._jitter(0.0, 0.25)
                await self._sleep(delay)
                continue

            if resp.status_code == 429:
                retry_after_raw = resp.headers.get("Retry-After", "2")
                try:
                    retry_after = min(30.0, max(0.1, float(retry_after_raw)))
                except ValueError:
                    retry_after = 2.0
                self.rate_limiter.note_retry_after(api_key, retry_after)
                logger.warning("TMS 429 rate limited on %s %s; waiting %.2fs", method, path, retry_after)
                if attempt >= self.max_attempts:
                    raise TMSClientError(429, "RATE_LIMITED", "Rate limit exceeded", retryable=True)
                await self._sleep(retry_after)
                continue

            if resp.status_code >= 500:
                body_msg = _extract_error_message(resp)
                logger.warning(
                    "TMS %d on %s %s (attempt %d/%d): %s",
                    resp.status_code,
                    method,
                    path,
                    attempt,
                    self.max_attempts,
                    mask_text(body_msg),
                )
                if attempt >= self.max_attempts:
                    raise TMSClientError(resp.status_code, "SERVER_ERROR", body_msg, retryable=True)
                delay = BACKOFF_DELAYS[min(attempt - 1, len(BACKOFF_DELAYS) - 1)] + self._jitter(0.0, 0.25)
                await self._sleep(delay)
                continue

            if resp.status_code >= 400:
                code, msg = _extract_error_code_and_message(resp)
                raise TMSClientError(resp.status_code, code, msg, retryable=False)

            try:
                data = resp.json() if resp.content else {}
            except Exception:
                data = {"raw": resp.text}
            if not isinstance(data, dict):
                data = {"items": data}
            return resp.status_code, data

        if last_exc:
            raise TMSClientError(0, "TRANSPORT_ERROR", str(last_exc), retryable=True) from last_exc
        raise TMSClientError(500, "RETRY_EXHAUSTED", "Retries exhausted", retryable=True)

    async def list_ndr_page(
        self,
        api_key: str,
        *,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        priority: str = "poll",
    ) -> dict[str, Any]:
        _, data = await self._request(
            "GET",
            "/v1/ndr",
            api_key,
            params={"status": status, "page": page, "per_page": per_page},
            priority=priority,
        )
        items = _extract_items(data)
        return {
            "items": items,
            "next_page": data.get("next_page"),
            "page": data.get("page", page),
            "raw": data,
        }

    async def list_all_open_ndrs(
        self,
        api_key: str,
        *,
        status: str = "open",
        per_page: int = 50,
        max_pages: int = 100,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        page: int | None = 1
        seen_pages: set[int] = set()
        while page is not None and len(seen_pages) < max_pages:
            if page in seen_pages:
                break
            seen_pages.add(page)
            res = await self.list_ndr_page(api_key, status=status, page=page, per_page=per_page, priority="poll")
            items = res["items"]
            collected.extend(items)
            nxt = res.get("next_page")
            if nxt is None or nxt == "" or nxt is False:
                break
            page = int(nxt) if isinstance(nxt, (int, str)) and str(nxt).isdigit() else page + 1
            if not items and res.get("next_page") is None:
                break
        return collected

    async def get_ndr_by_awb(self, api_key: str, awb: str) -> dict[str, Any] | None:
        _, data = await self._request(
            "GET",
            "/v1/ndr",
            api_key,
            params={"awb": awb},
            priority="write",
        )
        items = _extract_items(data)
        if items:
            for item in items:
                if item.get("awb") == awb:
                    return item
            return items[0]
        if data.get("awb") == awb or data.get("ndr_id"):
            return data
        return None

    async def get_shipment(self, api_key: str, awb: str) -> dict[str, Any]:
        _, data = await self._request("GET", f"/v1/shipments/{awb}", api_key, priority="write")
        return data

    async def check_pincode(self, api_key: str, pincode: str) -> dict[str, Any]:
        try:
            _, data = await self._request("GET", f"/v1/pincodes/{pincode}", api_key, priority="write")
            serviceable = data.get("serviceable")
            if serviceable is None:
                serviceable = data.get("deliverable")
            if serviceable is None:
                serviceable = data.get("available", True)
            return {"pincode": pincode, "serviceable": bool(serviceable), "raw": data}
        except TMSClientError as exc:
            if exc.status_code in (400, 404, 422):
                return {"pincode": pincode, "serviceable": False, "error": exc.message}
            raise

    async def register_webhook(self, api_key: str, url: str) -> dict[str, Any]:
        _, data = await self._request("POST", "/v1/webhooks", api_key, json_body={"url": url}, priority="write")
        return data

    async def post_shipment_action(
        self,
        api_key: str,
        awb: str,
        action: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        path = f"/v1/shipments/{awb}/{action}"
        _, data = await self._request(
            "POST",
            path,
            api_key,
            json_body=payload,
            idempotency_key=idempotency_key,
            priority="write",
        )
        return data

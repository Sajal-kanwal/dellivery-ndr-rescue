"""Dellivery TMS client with per-key rate limiting, priority writes, retries, and idempotent outbox."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import Conversation, Event, OutboxItem, Shipment, utcnow
from app.pii import mask_text

logger = logging.getLogger("dellivery.tms")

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


@dataclass
class OutboxResult:
    status: str  # succeeded | uncertain | failed
    idempotency_key: str
    attempts: int
    response: dict[str, Any] | None = None
    error: str | None = None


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


def shipment_confirms_action(shipment_data: dict[str, Any], action: str, payload: dict[str, Any]) -> bool:
    """Verify via GET /v1/shipments/{awb} whether a write whose response was lost actually landed."""
    if not shipment_data:
        return False

    status = str(shipment_data.get("status", "")).lower()
    timeline = shipment_data.get("timeline") or shipment_data.get("events") or []
    timeline_str = json.dumps(timeline, ensure_ascii=False).lower() if timeline else ""

    if action == "reattempt":
        target_date = str(payload.get("date", ""))
        target_slot = str(payload.get("slot", ""))
        reattempt = shipment_data.get("reattempt") or shipment_data.get("scheduled_reattempt") or {}
        if isinstance(reattempt, dict):
            if reattempt.get("date") == target_date and reattempt.get("slot") == target_slot:
                return True
        if shipment_data.get("reattempt_date") == target_date and shipment_data.get("reattempt_slot") == target_slot:
            return True
        if target_date and target_date in timeline_str and target_slot in timeline_str:
            return True
        if "reattempt" in status and target_date in json.dumps(shipment_data):
            return True

    elif action == "address":
        pin = str(payload.get("pincode", ""))
        line1 = str(payload.get("line1", "")).lower()
        addr = shipment_data.get("address") or {}
        if isinstance(addr, dict):
            if str(addr.get("pincode", "")) == pin and line1 and line1 in str(addr.get("line1", "")).lower():
                return True
        if pin and line1 and pin in timeline_str and line1 in timeline_str:
            return True

    elif action == "payment-mode":
        if str(shipment_data.get("payment_mode", "")).lower() == "prepaid":
            return True
        if "prepaid" in timeline_str:
            return True

    elif action == "rto":
        if "rto" in status or shipment_data.get("rto_confirmed") is True:
            return True
        if "rto" in timeline_str:
            return True

    elif action == "opt-out":
        if shipment_data.get("opted_out") is True or "opt_out" in status or "opt-out" in status:
            return True
        if "opt-out" in timeline_str or "opt_out" in timeline_str:
            return True

    return False


async def record_event(
    session: AsyncSession,
    *,
    tenant: str,
    awb: str,
    event_type: str,
    detail: str,
    conversation_id: str | None = None,
) -> Event:
    evt = Event(
        tenant=tenant,
        awb=awb,
        conversation_id=conversation_id,
        type=event_type,
        detail=mask_text(detail),
        at=utcnow(),
    )
    session.add(evt)
    return evt


async def enqueue_and_send_outbox(
    session: AsyncSession,
    tms_client: TMSClient,
    *,
    tenant: str,
    awb: str,
    ndr_id: str,
    conversation_id: str | None,
    action: str,
    payload: dict[str, Any],
    api_key: str,
) -> OutboxResult:
    """Persist outbox row with stable idempotency key before sending, then send + verify."""
    payload_str = canonical_json(payload)
    idem_key = compute_idempotency_key(tenant, ndr_id, action, payload)

    # Check if this exact write was already created/succeeded
    existing = (
        await session.execute(select(OutboxItem).where(OutboxItem.idempotency_key == idem_key))
    ).scalar_one_or_none()

    if existing is None:
        # Enforce max one reattempt per NDR
        if action == "reattempt":
            prior_reattempt = (
                await session.execute(
                    select(OutboxItem).where(
                        OutboxItem.tenant == tenant,
                        OutboxItem.ndr_id == ndr_id,
                        OutboxItem.action == "reattempt",
                        OutboxItem.status == "succeeded",
                    )
                )
            ).scalar_one_or_none()
            if prior_reattempt is not None:
                return OutboxResult(
                    status="succeeded",
                    idempotency_key=prior_reattempt.idempotency_key,
                    attempts=prior_reattempt.attempts,
                    response=prior_reattempt.response_json,
                )

        item = OutboxItem(
            idempotency_key=idem_key,
            tenant=tenant,
            awb=awb,
            ndr_id=ndr_id,
            conversation_id=conversation_id,
            action=action,
            payload_json=payload_str,
            status="pending",
            attempts=0,
        )
        session.add(item)
        try:
            await session.flush()
            await record_event(
                session,
                tenant=tenant,
                awb=awb,
                conversation_id=conversation_id,
                event_type="tms.write_queued",
                detail=f"Queued {action} with key {idem_key[:12]}",
            )
            await session.commit()
        except IntegrityError:
            await session.rollback()
            existing = (
                await session.execute(select(OutboxItem).where(OutboxItem.idempotency_key == idem_key))
            ).scalar_one()
        else:
            existing = item

    if existing.status == "succeeded":
        return OutboxResult(
            status="succeeded",
            idempotency_key=existing.idempotency_key,
            attempts=existing.attempts,
            response=existing.response_json,
        )

    return await _attempt_outbox_item(session, tms_client, existing, api_key)


async def _attempt_outbox_item(
    session: AsyncSession,
    tms_client: TMSClient,
    item: OutboxItem,
    api_key: str,
) -> OutboxResult:
    payload = json.loads(item.payload_json)
    item.attempts += 1
    item.status = "in_flight"
    await session.commit()

    try:
        resp = await tms_client.post_shipment_action(
            api_key,
            item.awb,
            item.action,
            payload,
            item.idempotency_key,
        )
        item.status = "succeeded"
        item.response_json = resp
        item.last_error = None
        item.next_retry_at = None
        await record_event(
            session,
            tenant=item.tenant,
            awb=item.awb,
            conversation_id=item.conversation_id,
            event_type="tms.write_succeeded",
            detail=f"TMS {item.action} confirmed (key {item.idempotency_key[:12]})",
        )
        await _clear_attention_if_resolved(session, item.conversation_id)
        await session.commit()
        return OutboxResult(
            status="succeeded",
            idempotency_key=item.idempotency_key,
            attempts=item.attempts,
            response=resp,
        )
    except TMSClientError as exc:
        if not exc.retryable:
            item.status = "failed"
            item.last_error = mask_text(str(exc))
            item.next_retry_at = None
            await record_event(
                session,
                tenant=item.tenant,
                awb=item.awb,
                conversation_id=item.conversation_id,
                event_type="tms.write_failed",
                detail=f"TMS {item.action} rejected ({exc.status_code} {exc.code})",
            )
            await _flag_attention(session, item.conversation_id)
            await session.commit()
            return OutboxResult(
                status="failed",
                idempotency_key=item.idempotency_key,
                attempts=item.attempts,
                error=item.last_error,
            )

        # Retryable / lost-response error: read shipment from TMS to verify if write landed!
        try:
            shipment_data = await tms_client.get_shipment(api_key, item.awb)
            if shipment_confirms_action(shipment_data, item.action, payload):
                item.status = "succeeded"
                item.response_json = {"verified_via_get": True, "shipment": shipment_data}
                item.last_error = None
                item.next_retry_at = None
                await record_event(
                    session,
                    tenant=item.tenant,
                    awb=item.awb,
                    conversation_id=item.conversation_id,
                    event_type="tms.write_succeeded",
                    detail=f"TMS {item.action} confirmed via shipment read-back after lost response",
                )
                await _clear_attention_if_resolved(session, item.conversation_id)
                await session.commit()
                return OutboxResult(
                    status="succeeded",
                    idempotency_key=item.idempotency_key,
                    attempts=item.attempts,
                    response=item.response_json,
                )
        except TMSClientError:
            pass

        item.status = "uncertain"
        item.last_error = mask_text(str(exc))
        item.next_retry_at = utcnow() + timedelta(seconds=get_settings().outbox_retry_seconds)
        await record_event(
            session,
            tenant=item.tenant,
            awb=item.awb,
            conversation_id=item.conversation_id,
            event_type="tms.write_uncertain",
            detail=f"TMS {item.action} unconfirmed ({exc.code}); queued background retry",
        )
        await _flag_attention(session, item.conversation_id)
        await session.commit()
        return OutboxResult(
            status="uncertain",
            idempotency_key=item.idempotency_key,
            attempts=item.attempts,
            error=item.last_error,
        )


async def retry_pending_outbox(
    session: AsyncSession,
    tms_client: TMSClient,
    key_lookup: Callable[[str], str | None],
) -> int:
    """Retry pending/uncertain outbox rows whose next_retry_at has arrived."""
    now = utcnow()
    rows = (
        await session.execute(
            select(OutboxItem).where(
                OutboxItem.status.in_(("pending", "uncertain")),
                (OutboxItem.next_retry_at.is_(None)) | (OutboxItem.next_retry_at <= now),
            )
        )
    ).scalars().all()
    retried = 0
    for item in rows:
        api_key = key_lookup(item.tenant)
        if not api_key:
            continue
        retried += 1
        res = await _attempt_outbox_item(session, tms_client, item, api_key)
        if res.status == "succeeded" and item.conversation_id:
            conv = (
                await session.execute(select(Conversation).where(Conversation.id == item.conversation_id))
            ).scalar_one_or_none()
            if conv and conv.state == "writing":
                conv.state = "done"
                conv.outcome = "rto" if item.action == "rto" else item.action
                conv.resolved_at = conv.resolved_at or utcnow()
                conv.needs_attention = False
                await session.commit()
    return retried


async def _flag_attention(session: AsyncSession, conversation_id: str | None) -> None:
    if not conversation_id:
        return
    conv = (
        await session.execute(select(Conversation).where(Conversation.id == conversation_id))
    ).scalar_one_or_none()
    if conv:
        conv.needs_attention = True


async def _clear_attention_if_resolved(session: AsyncSession, conversation_id: str | None) -> None:
    if not conversation_id:
        return
    conv = (
        await session.execute(select(Conversation).where(Conversation.id == conversation_id))
    ).scalar_one_or_none()
    if conv and conv.state in ("writing", "done"):
        conv.needs_attention = False

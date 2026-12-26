"""Tests for TMS client: pagination, rate limiting, retries, 429 Retry-After, and idempotency."""

from __future__ import annotations

import asyncio
from datetime import datetime

import pytest

from app.dates import IST
from app.db import OutboxItem, build_engine, build_session_factory, init_db
from app.tms import (
    PerKeyRateLimiter,
    TMSClient,
    TMSClientError,
    enqueue_and_send_outbox,
    retry_pending_outbox,
)
from tests.fake_tms import FakeTMSState, make_fake_tms_http_client


async def _noop_sleep(_: float) -> None:
    return None


@pytest.mark.asyncio
async def test_pagination_and_500_retries():
    state = FakeTMSState(random_500_rate=0.35, rate_limit_per_min=200)
    state.ref_now = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
    for i in range(125):
        state.add_ndr(
            "default",
            {
                "ndr_id": f"NDR{i:05d}",
                "awb": f"DLV{100000 + i}",
                "brand": "Plum",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "attempted_at": "2026-12-21T08:00:00+05:30",
                "customer": {"name": "Test", "phone": "9876543210", "preferred_language": "en"},
                "address": {"line1": "12 MG Rd", "city": "Mumbai", "pincode": "400001"},
            },
        )
    client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=200, poll_cap_per_minute=200, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
        max_attempts=8,
    )
    items = await client.list_all_open_ndrs("test-key", per_page=50)
    assert len(items) == 125
    await client.aclose()


@pytest.mark.asyncio
async def test_429_respects_retry_after_and_4xx_does_not_retry():
    state = FakeTMSState(rate_limit_per_min=2)
    client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=100, poll_cap_per_minute=100, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
        max_attempts=4,
    )
    # 404 is non-retryable 4xx
    with pytest.raises(TMSClientError) as exc_info:
        await client.get_shipment("test-key", "DOES_NOT_EXIST")
    assert exc_info.value.status_code == 404
    # Only 1 attempt was sent for 404
    assert len(state.request_log) == 1

    # 2nd request hits rate limit (2 per min), 3rd hits 429 and stops after max_attempts
    await client.get_ndr_by_awb("test-key", "NONE")
    with pytest.raises(TMSClientError) as exc_rl:
        await client.get_ndr_by_awb("test-key", "NONE")
    assert exc_rl.value.status_code == 429
    await client.aclose()


@pytest.mark.asyncio
async def test_idempotent_write_under_lost_response(tmp_path):
    engine = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'tms.db'}")
    await init_db(engine)
    session_factory = build_session_factory(engine)

    state = FakeTMSState(rate_limit_per_min=100, drop_next_write_once=True)
    state.ref_now = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
    state.add_ndr(
        "default",
        {
            "ndr_id": "NDR00001",
            "awb": "DLV100001",
            "brand": "Plum",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "attempted_at": "2026-12-21T08:00:00+05:30",
            "customer": {"name": "Asha", "phone": "9876543210", "preferred_language": "en"},
            "address": {"line1": "12 MG Rd", "city": "Mumbai", "pincode": "400001"},
        },
    )
    client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=100, poll_cap_per_minute=100, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
        max_attempts=3,
    )

    async with session_factory() as session:
        # First call: server drops response on first attempt, retry sends same Idempotency-Key and succeeds
        res = await enqueue_and_send_outbox(
            session,
            client,
            tenant="default",
            awb="DLV100001",
            ndr_id="NDR00001",
            conversation_id=None,
            action="reattempt",
            payload={"date": "2026-12-22", "slot": "morning", "note": "Customer confirmed"},
            api_key="test-key",
        )
        assert res.status == "succeeded"

        # Second identical call must short-circuit locally via outbox without double-booking
        res2 = await enqueue_and_send_outbox(
            session,
            client,
            tenant="default",
            awb="DLV100001",
            ndr_id="NDR00001",
            conversation_id=None,
            action="reattempt",
            payload={"date": "2026-12-22", "slot": "morning", "note": "Customer confirmed"},
            api_key="test-key",
        )
        assert res2.status == "succeeded"
        assert res2.idempotency_key == res.idempotency_key

        # Even if a different date was attempted on same NDR, one-reattempt-per-NDR blocks double booking
        res3 = await enqueue_and_send_outbox(
            session,
            client,
            tenant="default",
            awb="DLV100001",
            ndr_id="NDR00001",
            conversation_id=None,
            action="reattempt",
            payload={"date": "2026-12-23", "slot": "evening", "note": "Second try"},
            api_key="test-key",
        )
        assert res3.status == "succeeded"
        assert state.write_counts[("default", "DLV100001", "reattempt")] == 1

    await client.aclose()
    await engine.dispose()


@pytest.mark.asyncio
async def test_lost_response_confirmed_by_get_shipment_or_background_retry(tmp_path):
    engine = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'tms2.db'}")
    await init_db(engine)
    session_factory = build_session_factory(engine)

    # Drop EVERY write response, so POST fails all 3 retries with 502 after applying write!
    state = FakeTMSState(rate_limit_per_min=100, drop_write_response_rate=1.0)
    state.ref_now = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
    state.add_ndr(
        "default",
        {
            "ndr_id": "NDR00002",
            "awb": "DLV100002",
            "brand": "boAt",
            "reason_code": "COD_NOT_READY",
            "attempted_at": "2026-12-21T08:00:00+05:30",
            "customer": {"name": "Ravi", "phone": "9876543211", "preferred_language": "en"},
            "address": {"line1": "12 MG Rd", "city": "Pune", "pincode": "411001"},
        },
    )
    client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=100, poll_cap_per_minute=100, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
        max_attempts=2,
    )

    async with session_factory() as session:
        res = await enqueue_and_send_outbox(
            session,
            client,
            tenant="default",
            awb="DLV100002",
            ndr_id="NDR00002",
            conversation_id=None,
            action="payment-mode",
            payload={"mode": "prepaid"},
            api_key="test-key",
        )
        # Confirmed via GET /v1/shipments/DLV100002 read-back!
        assert res.status == "succeeded"
        assert res.response["verified_via_get"] is True
        assert state.write_counts[("default", "DLV100002", "payment-mode")] == 1

    await client.aclose()
    await engine.dispose()

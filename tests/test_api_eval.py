"""End-to-end API tests: eval hooks, chat UI endpoints, webhook deduplication, ops console & metrics."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from app.dates import IST
from app.main import create_app
from app.tms import PerKeyRateLimiter, TMSClient
from tests.fake_tms import FakeTMSState, make_fake_tms_http_client


async def _noop_sleep(_: float) -> None:
    return None


@pytest.mark.asyncio
async def test_eval_hooks_end_to_end_with_fake_tms(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_HOOKS", "1")
    monkeypatch.setenv("CONSOLE_PASSWORD", "test-secret")
    state = FakeTMSState(rate_limit_per_min=200, drop_next_write_once=True)
    mon = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
    state.ref_now = mon
    state.add_ndr(
        "default",
        {
            "ndr_id": "NDR90001",
            "awb": "DLV900001",
            "brand": "boAt",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "attempted_at": "2026-12-21T07:30:00+05:30",
            "payment_mode": "COD",
            "cod_amount": 1299,
            "customer": {"name": "Priya", "phone": "9307819881", "preferred_language": None},
            "address": {"line1": "316 Station Rd", "city": "Lucknow", "pincode": "226087"},
        },
    )
    tms_client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=200, poll_cap_per_minute=200, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
    )
    app = create_app(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'api.db'}",
        tms_client=tms_client,
        start_background_loop=False,
    )

    async with app.router.lifespan_context(app):
        app.state.ref_now = mon
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app.local") as client:
            # 1. Eval hook opens conversation
            open_resp = await client.post(
                "/api/eval/conversations",
                json={"awb": "DLV900001", "tms_api_key": "test-key"},
            )
            assert open_resp.status_code == 200
            data = open_resp.json()
            conv_id = data["conversation_id"]
            assert len(data["messages"]) == 1

            # 2. Simulate serverless cold start / container restart clearing in-memory key cache
            app.state.conv_keys.clear()
            app.state.tenant_keys.clear()

            # Customer replies in Hinglish (empty preferred_language auto-switches to Hinglish)
            m1 = await client.post(
                f"/api/eval/conversations/{conv_id}/messages",
                json={"text": "Haan chahiye. kal shaam mein aa jao bhaiya"},
            )
            assert m1.status_code == 200
            assert "22 Dec" in m1.json()["messages"][0]["text"]

            # 3. Confirm -> writes reattempt to TMS despite one dropped write response!
            m2 = await client.post(
                f"/api/eval/conversations/{conv_id}/messages",
                json={"text": "Haan sahi hai"},
            )
            assert m2.status_code == 200
            assert "Done!" in m2.json()["messages"][0]["text"]
            assert state.shipments_by_tenant["default"]["DLV900001"]["reattempt"] == {
                "date": "2026-12-22",
                "slot": "evening",
                "note": "Customer confirmed via WhatsApp chat",
            }
            assert state.write_counts[("default", "DLV900001", "reattempt")] == 1

            # 4. Ops console requires password and returns metrics + masked timeline (never raw TMS key)
            assert (await client.get("/api/metrics")).status_code == 401
            metrics_resp = await client.get("/api/metrics", headers={"X-Console-Password": "test-secret"})
            assert metrics_resp.status_code == 200
            m_json = metrics_resp.json()
            assert m_json["total_ndrs"] == 1
            assert m_json["contacted"] == 1
            assert m_json["provisionally_rescued"] == 1

            detail_resp = await client.get(
                f"/api/conversations/{conv_id}",
                headers={"X-Console-Password": "test-secret"},
            )
            assert detail_resp.status_code == 200
            detail = detail_resp.json()
            assert "test-key" not in str(detail)
            assert "9307819881" not in str(detail)
            assert "******9881" in str(detail)
            assert len(detail["timeline"]) >= 4

            # 5. Customer chat UI link works via random token
            chat_url = detail["conversation"]["chat_url"]
            assert "DLV900001" not in chat_url
            assert (await client.get(chat_url)).status_code == 200

    await tms_client.aclose()


@pytest.mark.asyncio
async def test_eval_hooks_disabled_returns_404_and_webhook_dedupes(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_HOOKS", "0")
    state = FakeTMSState(rate_limit_per_min=200)
    tms_client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=200, poll_cap_per_minute=200, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
    )
    app = create_app(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'wh.db'}",
        tms_client=tms_client,
        start_background_loop=False,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app.local") as client:
            r = await client.post("/api/eval/conversations", json={"awb": "X", "tms_api_key": "k"})
            assert r.status_code == 404

            payload = {
                "event": "ndr.created",
                "data": {
                    "ndr_id": "NDRWH01",
                    "awb": "DLVWH01",
                    "brand": "Plum",
                    "reason_code": "COD_NOT_READY",
                    "customer": {"name": "Asha", "phone": "9876543210", "preferred_language": "en"},
                    "address": {"line1": "12 MG Rd", "city": "Bengaluru", "pincode": "560038"},
                },
            }
            w1 = await client.post("/webhooks/tms", json=payload)
            w2 = await client.post("/webhooks/tms", json=payload)
            assert w1.status_code == 200 and w2.status_code == 200
            assert w1.json()["conversation_id"] == w2.json()["conversation_id"]

    await tms_client.aclose()

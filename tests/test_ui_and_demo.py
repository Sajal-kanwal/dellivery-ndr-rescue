"""Integration tests for the product hub UI, static assets, DemoTMS sandbox, and console demo seeder."""

from __future__ import annotations

from datetime import datetime

import httpx
import pytest

from app.dates import IST
from app.main import create_app


@pytest.mark.asyncio
async def test_hub_static_assets_and_demo_launch_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_HOOKS", "0")
    monkeypatch.setenv("CONSOLE_PASSWORD", "test-secret")
    app = create_app(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'ui.db'}",
        start_background_loop=False,
    )
    mon = datetime(2026, 12, 21, 9, 0, tzinfo=IST)

    async with app.router.lifespan_context(app):
        app.state.ref_now = mon
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app.local") as client:
            # 1. Root product hub & static bundle assets
            root = await client.get("/")
            assert root.status_code == 200
            assert "Dellivery NDR Rescue" in root.text
            assert "/static/index.css" in root.text
            assert "/static/index.js" in root.text
            assert "/console" in root.text

            for asset in ("index.css", "index.js", "console.css", "console.js"):
                res = await client.get(f"/static/{asset}")
                assert res.status_code == 200

            assert (await client.get("/static/secret.env")).status_code == 404
            assert (await client.get("/console")).status_code == 200

            # 2. Session info respects non-default password cleanly
            sinfo = await client.get("/api/console/session-info")
            assert sinfo.status_code == 200
            assert sinfo.json()["using_dev_default_password"] is False

            # 3. Scenarios & interactive DemoTMS slot flow
            scen = await client.get("/api/demo/scenarios")
            assert scen.status_code == 200
            assert len(scen.json()["scenarios"]) >= 5

            launched = await client.post("/api/demo/launch", json={"scenario_id": "unreachable_hinglish"})
            assert launched.status_code == 200
            ldata = launched.json()
            token = ldata["chat_token"]
            assert len(ldata["messages"]) == 1

            r1 = await client.post(
                f"/api/chat/{token}/messages",
                json={"text": "Haan chahiye, kal shaam ko bhej do"},
            )
            assert r1.status_code == 200
            assert "22 Dec" in r1.json()["replies"][0]["text"]

            r2 = await client.post(f"/api/chat/{token}/messages", json={"text": "Haan sahi hai"})
            assert r2.status_code == 200
            assert "Done!" in r2.json()["replies"][0]["text"] or "booked" in r2.json()["replies"][0]["text"].lower()

            chat_state = (await client.get(f"/api/chat/{token}")).json()
            assert chat_state["state"] == "done"

            # 4. Address pincode check in DemoTMS mode (rejects 999999, accepts 560038)
            addr_launch = (await client.post("/api/demo/launch", json={"scenario_id": "address_en"})).json()
            atoken = addr_launch["chat_token"]
            bad_pin = await client.post(
                f"/api/chat/{atoken}/messages",
                json={"text": "42 Indiranagar 100ft Rd, near Sony Signal, 999999"},
            )
            assert bad_pin.status_code == 200
            assert "service" in bad_pin.json()["replies"][0]["text"].lower() or "pincode" in bad_pin.json()["replies"][0]["text"].lower()

            good_pin = await client.post(
                f"/api/chat/{atoken}/messages",
                json={"text": "42 Indiranagar 100ft Rd, near Sony Signal, Bengaluru 560038"},
            )
            assert good_pin.status_code == 200
            confirm_addr = await client.post(f"/api/chat/{atoken}/messages", json={"text": "Yes, correct"})
            assert confirm_addr.status_code == 200
            assert (await client.get(f"/api/chat/{atoken}")).json()["state"] == "done"


@pytest.mark.asyncio
async def test_console_demo_seed_endpoint_auth_and_metrics(tmp_path, monkeypatch):
    monkeypatch.setenv("CONSOLE_PASSWORD", "dellivery-ops-dev")
    app = create_app(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'seed.db'}",
        start_background_loop=False,
    )
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app.local") as client:
            assert (await client.get("/api/console/session-info")).json()["using_dev_default_password"] is True
            assert (await client.post("/api/console/demo-seed", json={"reset": True})).status_code == 401

            seed_res = await client.post(
                "/api/console/demo-seed",
                headers={"X-Console-Password": "dellivery-ops-dev"},
                json={"reset": True},
            )
            assert seed_res.status_code == 200
            assert seed_res.json()["seeded"] == 6

            overview = (await client.get("/api/overview")).json()
            assert overview["live"]["total_ndrs"] == 6
            assert overview["live"]["contacted"] == 6
            assert overview["live"]["provisionally_rescued"] == 3
            assert overview["live"]["needs_attention_count"] == 1
            assert overview["live"]["opted_out"] == 1

            # Verify console list, detail, outbox, and human takeover endpoints work on seeded data
            auth_hdr = {"X-Console-Password": "dellivery-ops-dev"}
            lst = (await client.get("/api/conversations?search=DLV70105", headers=auth_hdr)).json()
            assert lst["count"] == 1
            handoff_id = lst["items"][0]["id"]
            detail = (await client.get(f"/api/conversations/{handoff_id}", headers=auth_hdr)).json()
            assert detail["timeline"][0]["type"] == "ndr.ingested"
            assert (await client.post(f"/api/conversations/{handoff_id}/takeover", json={"owner": "ops-lead"}, headers=auth_hdr)).status_code == 200
            rep = await client.post(f"/api/conversations/{handoff_id}/reply", json={"text": "We will call you back"}, headers=auth_hdr)
            assert rep.status_code == 200
            assert "warning" in rep.json()

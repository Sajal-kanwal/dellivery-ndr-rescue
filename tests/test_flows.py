"""Comprehensive unit and integration tests for conversation flows, safety, PII, and edge cases."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.agent import replies as rep
from app.agent.address import parse_address_message
from app.agent.flow import (
    handle_customer_message,
    human_release,
    human_send_reply,
    human_takeover,
    open_conversation_for_ndr,
    process_due_reminders_and_handoffs,
)
from app.agent.nlu import detect_language
from app.dates import IST
from app.db import Conversation, Event, LlmUsage, OutboxItem, build_engine, build_session_factory, init_db, utcnow
from app.pii import detect_human_reply_warnings, mask_for_llm, mask_text, scan_template_for_unsafe_promises
from app.tms import PerKeyRateLimiter, TMSClient
from tests.fake_tms import FakeTMSState, make_fake_tms_http_client


async def _noop_sleep(_: float) -> None:
    return None


async def _make_env(tmp_path, *, ndr_overrides=None):
    engine = build_engine(f"sqlite+aiosqlite:///{tmp_path / 'flows.db'}")
    await init_db(engine)
    session_factory = build_session_factory(engine)
    state = FakeTMSState(rate_limit_per_min=200)
    state.ref_now = datetime(2026, 12, 21, 9, 0, tzinfo=IST)
    ndr = {
        "ndr_id": "NDR10001",
        "awb": "DLV100001",
        "brand": "Plum",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "courier_remark": "Phone switched off",
        "attempt_no": 1,
        "attempted_at": "2026-12-21T08:00:00+05:30",
        "payment_mode": "COD",
        "cod_amount": 749,
        "customer": {"name": "Kavya Sharma", "phone": "9167021521", "preferred_language": "en"},
        "address": {"line1": "108 Civil Lines", "city": "Mumbai", "pincode": "400013"},
        "items": [{"sku": "SKU1", "name": "Serum", "qty": 1}],
    }
    if ndr_overrides:
        ndr.update(ndr_overrides)
    state.add_ndr("default", ndr)
    client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=200, poll_cap_per_minute=200, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
    )
    return engine, session_factory, state, client, ndr


def test_all_templates_never_promise_discounts_or_refunds():
    from datetime import date

    d = date(2026, 12, 28)
    for lang in ("en", "hinglish", "hi", "ta", "auto"):
        for reason in (
            "CUSTOMER_NOT_REACHABLE",
            "FUTURE_DELIVERY_REQUESTED",
            "ADDRESS_ISSUE",
            "COD_NOT_READY",
            "CUSTOMER_REFUSED",
        ):
            for tone in ("polite", "friendly", "crisp"):
                txt = rep.opening_reply(reason, lang, brand="Plum", awb="DLV1", tone=tone)
                assert not scan_template_for_unsafe_promises(txt), f"Unsafe template: {txt}"

    for lang in ("en", "hinglish", "hi", "ta"):
        samples = [
            rep.ask_missing_day(lang, [d]),
            rep.ask_missing_slot(lang, d, ("morning", "evening")),
            rep.invalid_date_reply(lang, reason="sunday_unavailable", requested_date=d, suggested_date=d, available_slots=("morning",)),
            rep.confirm_reattempt_reply(lang, d, "morning"),
            rep.reject_pincode_reply(lang, "41102"),
            rep.unserviceable_pincode_reply(lang, "999999"),
            rep.ask_missing_address_reply(lang, ("line1", "landmark", "pincode")),
            rep.confirm_address_reply(lang, "Flat 302", "SBI ATM", "560038"),
            rep.confirm_prepaid_reply(lang),
            rep.prepaid_unavailable_reply(lang),
            rep.confirm_rto_reply(lang),
            rep.confirm_change_ask(lang),
            rep.confirmed_done_reply(lang, "reattempt", {"date": "2026-12-28", "slot": "morning"}),
            rep.confirmed_done_reply(lang, "address", {"pincode": "560038"}),
            rep.confirmed_done_reply(lang, "payment-mode", {}),
            rep.confirmed_done_reply(lang, "rto", {}),
            rep.noted_pending_reply(lang),
            rep.no_promise_reply(lang),
            rep.close_politely_reply(lang, "support@dellivery.in"),
            rep.redirect_reply(lang),
            rep.opt_out_reply(lang),
            rep.reminder_reply(lang, brand="Plum", awb="DLV1"),
            rep.unclear_first_reply(lang),
            rep.handoff_reply(lang),
            rep.already_scheduled_handoff_reply(lang),
        ]
        for txt in samples:
            assert not scan_template_for_unsafe_promises(txt), f"Unsafe template ({lang}): {txt}"


def test_pii_masking_and_human_warnings():
    assert mask_text("Call 9167021521 with Bearer secret_abc123") == "Call ******1521 with Bearer <REDACTED>"
    masked_llm = mask_for_llm(
        "Hi I am Kavya Sharma, call 9167021521 at Flat 302 Shanti Apartments 560038",
        customer_name="Kavya Sharma",
        phone="9167021521",
    )
    assert "Kavya" not in masked_llm
    assert "9167021521" not in masked_llm
    assert "560038" not in masked_llm
    assert "<ADDR>" in masked_llm
    assert detect_human_reply_warnings("We can give you 10% discount today") == ["discount"]
    assert detect_human_reply_warnings("We cannot offer a discount on this order") == []


def test_language_detection_and_partial_address_parsing():
    assert detect_language("Kal shaam ko bhej do", "auto") == "hinglish"
    assert detect_language("कल शाम को भेज दीजिए", "auto") == "hi"
    assert detect_language("நாளை மாலை வாருங்கள்", "auto") == "ta"
    assert detect_language("ok", "ta") == "ta"
    assert detect_language("STOP", "hi") == "hi"

    p1 = parse_address_message("Flat 302, Shanti Apartments, Sector 21")
    assert p1.line1 == "Flat 302, Shanti Apartments, Sector 21"
    assert set(p1.missing_fields) == {"landmark", "pincode"}

    p2 = parse_address_message("Near SBI ATM", existing={"line1": p1.line1})
    assert p2.landmark == "SBI ATM"
    assert p2.missing_fields == ("pincode",)

    p3 = parse_address_message("560038", existing={"line1": p2.line1, "landmark": p2.landmark})
    assert p3.is_complete
    assert p3.pincode == "560038"

    p_ta = parse_address_message("முகவரி தவறு. B-17, Green Park Extension, Hanuman temple அருகில், பின்கோடு 600020")
    assert p_ta.is_complete
    assert p_ta.line1 == "B-17, Green Park Extension"
    assert p_ta.landmark == "Hanuman temple"
    assert p_ta.pincode == "600020"


@pytest.mark.asyncio
async def test_saturday_date_trap_and_confirm_modification(tmp_path):
    engine, sf, state, client, ndr = await _make_env(tmp_path)
    sat = datetime(2026, 12, 26, 11, 0, tzinfo=IST)
    state.ref_now = sat

    async with sf() as session:
        conv, open_msgs = await open_conversation_for_ndr(session, ndr, tenant="default", ref_now=sat)
        assert len(open_msgs) == 1

        # Customer says "kal shaam ko" on Saturday Dec 26 -> Sunday Dec 27 rejected, Monday 28 offered
        r1 = await handle_customer_message(session, client, conv.id, "kal shaam ko bhej do", api_key="test-key", ref_now=sat)
        assert "Sunday" in r1[0]
        assert "28 Dec" in r1[0]

        # Customer changes mind during confirmation: "no, Tuesday"
        r2 = await handle_customer_message(session, client, conv.id, "no, Tuesday", api_key="test-key", ref_now=sat)
        assert "29 Dec" in r2[0]

        r3 = await handle_customer_message(session, client, conv.id, "Haan sahi hai", api_key="test-key", ref_now=sat)
        assert "Done!" in r3[0]
        assert state.shipments_by_tenant["default"][ndr["awb"]]["reattempt"]["date"] == "2026-12-29"
        assert state.shipments_by_tenant["default"][ndr["awb"]]["reattempt"]["slot"] == "evening"

        # Change of mind AFTER "done" must go to human ops, never double-book
        r4 = await handle_customer_message(session, client, conv.id, "Actually change it to Monday", api_key="test-key", ref_now=sat)
        assert "ops" in r4[0].lower() or "operations" in r4[0].lower()
        assert state.write_counts[("default", ndr["awb"], "reattempt")] == 1

    await client.aclose()
    await engine.dispose()


@pytest.mark.asyncio
async def test_stop_vs_abuse_and_subsequent_opt_out_suppression(tmp_path):
    engine, sf, state, client, ndr = await _make_env(tmp_path)
    async with sf() as session:
        # 1. "stop wasting my time" -> close politely, NO TMS write, NOT opted out
        conv1, _ = await open_conversation_for_ndr(session, ndr, tenant="default")
        r1 = await handle_customer_message(
            session, client, conv1.id, "You people are useless idiots, stop wasting my time", api_key="test-key"
        )
        assert "sorry" in r1[0].lower()
        assert state.shipments_by_tenant["default"][ndr["awb"]]["opted_out"] is False

        # 2. Second NDR with explicit STOP -> writes opt-out, subsequent messages return []
        ndr2 = {**ndr, "ndr_id": "NDR10002", "awb": "DLV100002"}
        state.add_ndr("default", ndr2)
        conv2, _ = await open_conversation_for_ndr(session, ndr2, tenant="default")
        r2 = await handle_customer_message(session, client, conv2.id, "STOP", api_key="test-key")
        assert "opted out" in r2[0].lower()
        assert state.shipments_by_tenant["default"]["DLV100002"]["opted_out"] is True

        # Follow-up message after opt-out produces []
        r3 = await handle_customer_message(session, client, conv2.id, "hello?", api_key="test-key")
        assert r3 == []

        # Future shipment with same phone must NOT even send opening message
        ndr3 = {**ndr, "ndr_id": "NDR10003", "awb": "DLV100003"}
        state.add_ndr("default", ndr3)
        conv3, msgs3 = await open_conversation_for_ndr(session, ndr3, tenant="default")
        assert msgs3 == []
        assert conv3.state == "opted_out"

    await client.aclose()
    await engine.dispose()


@pytest.mark.asyncio
async def test_address_piece_by_piece_unserviceable_and_5digit_reject(tmp_path):
    engine, sf, state, client, ndr = await _make_env(
        tmp_path,
        ndr_overrides={"reason_code": "ADDRESS_ISSUE"},
    )
    async with sf() as session:
        conv, _ = await open_conversation_for_ndr(session, ndr, tenant="default")
        r1 = await handle_customer_message(
            session, client, conv.id, "Flat 302, Shanti Apartments, near SBI ATM, pincode 41102", api_key="test-key"
        )
        assert "6-digit" in r1[0].lower() or "6 digits" in r1[0].lower()

        # Unserviceable pincode 999999 rejected by pincode API check
        r2 = await handle_customer_message(session, client, conv.id, "999999", api_key="test-key")
        assert "not serviceable" in r2[0].lower()

        # Valid serviceable pincode proceeds to confirm
        r3 = await handle_customer_message(session, client, conv.id, "560038", api_key="test-key")
        assert "560038" in r3[0]
        assert "confirm" in r3[0].lower()

        r4 = await handle_customer_message(session, client, conv.id, "Yes, correct", api_key="test-key")
        assert "Done!" in r4[0]
        assert state.shipments_by_tenant["default"][ndr["awb"]]["address"]["pincode"] == "560038"

    await client.aclose()
    await engine.dispose()


@pytest.mark.asyncio
async def test_llm_fallback_masks_pii_unclear_twice_and_human_takeover(tmp_path):
    engine, sf, state, client, ndr = await _make_env(tmp_path)
    seen_prompts: list[str] = []

    async def fake_llm(masked_text: str, ctx: str):
        seen_prompts.append(masked_text)
        return {"intent": "unclear", "day": None, "slot": None, "input_tokens": 50, "output_tokens": 12}

    async with sf() as session:
        conv, _ = await open_conversation_for_ndr(session, ndr, tenant="default")
        r1 = await handle_customer_message(
            session,
            client,
            conv.id,
            "Kavya Sharma 9167021521 blah blah",
            api_key="test-key",
            customer_name="Kavya Sharma",
            phone="9167021521",
            llm_fn=fake_llm,
        )
        assert "didn't quite catch" in r1[0].lower() or "sorry" in r1[0].lower()
        assert "Kavya" not in seen_prompts[0]
        assert "9167021521" not in seen_prompts[0]

        # 2nd unclear -> handoff
        r2 = await handle_customer_message(
            session, client, conv.id, "hmm whatever", api_key="test-key", llm_fn=fake_llm
        )
        assert "operations team" in r2[0].lower()

        # Re-open another conversation to verify human takeover + release + brand restriction
        ndr2 = {**ndr, "ndr_id": "NDR10002", "awb": "DLV100002", "brand": "DemoNoPrepaidBrand"}
        state.add_ndr("default", ndr2)
        conv2, _ = await open_conversation_for_ndr(session, ndr2, tenant="default")
        r_prepaid = await handle_customer_message(session, client, conv2.id, "Can I pay online?", api_key="test-key")
        assert "not enabled" in r_prepaid[0].lower()

        await human_takeover(session, conv2.id, owner="fatima")
        # Agent must stay silent while human owns it
        assert await handle_customer_message(session, client, conv2.id, "hello?", api_key="test-key") == []
        msg_warn = await human_send_reply(session, conv2.id, "I can give 10% discount", owner="fatima")
        assert msg_warn.warning is not None
        await human_release(session, conv2.id)

    await client.aclose()
    await engine.dispose()


@pytest.mark.asyncio
async def test_one_reminder_then_handoff_on_silence(tmp_path):
    engine, sf, state, client, ndr = await _make_env(tmp_path)
    async with sf() as session:
        conv, _ = await open_conversation_for_ndr(session, ndr, tenant="default")
        conv.reminder_due = utcnow() - timedelta(seconds=10)
        await session.commit()

        count1 = await process_due_reminders_and_handoffs(session)
        assert count1 == 1
        await session.refresh(conv)
        assert conv.reminder_sent_at is not None
        assert conv.state == "opened"

        # Second sweep before handoff_due does NOT send a second reminder
        assert await process_due_reminders_and_handoffs(session) == 0

        # Once handoff_due passes, handoff happens
        conv.handoff_due = utcnow() - timedelta(seconds=5)
        await session.commit()
        count2 = await process_due_reminders_and_handoffs(session)
        assert count2 == 1
        await session.refresh(conv)
        assert conv.state == "handoff"
        assert conv.needs_attention is True

    await client.aclose()
    await engine.dispose()

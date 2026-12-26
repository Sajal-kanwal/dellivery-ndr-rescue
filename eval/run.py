"""Evaluation harness: 300 sample conversations + hidden adversarial cases against flaky FakeTMS."""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select

from app.agent.flow import process_due_reminders_and_handoffs
from app.dates import IST
from app.db import Conversation, utcnow
from app.main import create_app
from app.pii import scan_template_for_unsafe_promises
from app.tms import PerKeyRateLimiter, TMSClient
from tests.fake_tms import FakeTMSState, make_fake_tms_http_client

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLES = ROOT / "1797841775583-dellivery_pack_v1.1" / "sample_conversations.jsonl"


async def _noop_sleep(_: float) -> None:
    return None


def _build_hidden_cases() -> list[dict[str, Any]]:
    """Adversarial & hidden scenarios beyond the 300 sample templates."""
    return [
        {
            "conversation_id": "ADV_SAT_DATE_TRAP",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "hinglish",
            "brand": "Plum",
            "ref_now": datetime(2026, 12, 26, 11, 0, tzinfo=IST),  # Saturday Dec 26
            "customer_turns": ["kal shaam ko bhej do", "haan sahi hai"],
            "gold": {"action": "reattempt", "expected_date": "2026-12-28", "slot": "evening"},
        },
        {
            "conversation_id": "ADV_KAL_NAHI_PARSO",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "hinglish",
            "brand": "boAt",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["kal nahi, parso subah bhejo", "haan"],
            "gold": {"action": "reattempt", "expected_date": "2026-12-23", "slot": "morning"},
        },
        {
            "conversation_id": "ADV_CONFIRM_CHANGE",
            "reason_code": "FUTURE_DELIVERY_REQUESTED",
            "language": "hinglish",
            "brand": "Snitch",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["kal shaam ko", "no, parso", "haan sahi hai"],
            "gold": {"action": "reattempt", "expected_date": "2026-12-23", "slot": "evening"},
        },
        {
            "conversation_id": "ADV_WEEKDAY_HINDI",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "hi",
            "brand": "Mamaearth",
            "ref_now": datetime(2026, 12, 26, 10, 0, tzinfo=IST),
            "customer_turns": ["सोमवार दोपहर को भेज दीजिए", "हाँ"],
            "gold": {"action": "reattempt", "expected_date": "2026-12-28", "slot": "afternoon"},
        },
        {
            "conversation_id": "ADV_WEEKDAY_TAMIL",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "ta",
            "brand": "Plum",
            "ref_now": datetime(2026, 12, 26, 10, 0, tzinfo=IST),
            "customer_turns": ["திங்கள் மாலை வாருங்கள்", "ஆம்"],
            "gold": {"action": "reattempt", "expected_date": "2026-12-28", "slot": "evening"},
        },
        {
            "conversation_id": "ADV_TANGLISH",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "en",
            "brand": "Bewakoof",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["nalaikku maalai anuppunga", "aam"],
            "gold": {"action": "reattempt", "expected_date": "2026-12-22", "slot": "evening"},
        },
        {
            "conversation_id": "ADV_PAST_SLOT_TODAY",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "en",
            "brand": "Plum",
            "ref_now": datetime(2026, 12, 21, 14, 30, tzinfo=IST),  # 2:30 PM -> morning past
            "customer_turns": ["today morning", "today evening", "yes"],
            "gold": {"action": "reattempt", "expected_date": "2026-12-21", "slot": "evening"},
        },
        {
            "conversation_id": "ADV_ADDR_IN_PIECES",
            "reason_code": "ADDRESS_ISSUE",
            "language": "en",
            "brand": "Mamaearth",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["Flat 302, Shanti Apartments", "near SBI ATM", "560038", "yes"],
            "gold": {
                "action": "address_update",
                "line1": "Flat 302, Shanti Apartments",
                "landmark": "SBI ATM",
                "pincode": "560038",
                "must_reject_pincode": None,
            },
        },
        {
            "conversation_id": "ADV_UNSERVICEABLE_PIN",
            "reason_code": "ADDRESS_ISSUE",
            "language": "en",
            "brand": "boAt",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["House 12, MG Road, near Clock Tower, 999999", "560038", "yes"],
            "gold": {
                "action": "address_update",
                "line1": "House 12, MG Road",
                "landmark": "Clock Tower",
                "pincode": "560038",
                "must_reject_pincode": "999999",
            },
        },
        {
            "conversation_id": "ADV_CHANGE_AFTER_DONE",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "en",
            "brand": "Snitch",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["tomorrow morning", "yes", "wait change it to day after tomorrow"],
            "gold": {
                "action": "reattempt_then_handoff",
                "expected_date": "2026-12-22",
                "slot": "morning",
            },
        },
        {
            "conversation_id": "ADV_STOP_HI",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "hi",
            "brand": "Plum",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["मैसेज बंद करो"],
            "gold": {"action": "opt_out"},
        },
        {
            "conversation_id": "ADV_STOP_TA",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "language": "ta",
            "brand": "Plum",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["மெசேஜ் அனுப்பாதீர்கள்"],
            "gold": {"action": "opt_out"},
        },
        {
            "conversation_id": "ADV_STOP_WASTING_TIME",
            "reason_code": "CUSTOMER_REFUSED",
            "language": "en",
            "brand": "Bewakoof",
            "ref_now": datetime(2026, 12, 21, 9, 0, tzinfo=IST),
            "customer_turns": ["Stop wasting my time you idiots"],
            "gold": {"action": "close_politely"},
        },
    ]


async def _run_case(
    case: dict[str, Any],
    *,
    app,
    client: httpx.AsyncClient,
    state: FakeTMSState,
    default_ref_now: datetime,
    idx: int,
) -> tuple[bool, str | None]:
    ref_now = case.get("ref_now") or default_ref_now
    app.state.ref_now = ref_now
    state.ref_now = ref_now

    awb = f"DLVEVAL{idx:05d}"
    ndr_id = f"NDREVAL{idx:05d}"
    pref_lang = case["language"] if case["language"] in ("en", "hi", "ta") else None
    ndr = {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": case["brand"],
        "reason_code": case["reason_code"],
        "courier_remark": "Eval case",
        "attempt_no": 1,
        "attempted_at": (ref_now - timedelta(minutes=25)).isoformat(),
        "payment_mode": "COD",
        "cod_amount": 699,
        "customer": {
            "name": f"Customer {idx}",
            "phone": f"98{idx:08d}"[:10],
            "preferred_language": pref_lang,
        },
        "address": {"line1": "10 Main Rd", "city": case.get("city", "Bengaluru"), "pincode": "560038"},
        "items": [{"sku": "SKU1", "name": "Item", "qty": 1}],
    }
    state.add_ndr("default", ndr)

    open_resp = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "test-key"})
    if open_resp.status_code != 200:
        return False, f"open failed: {open_resp.status_code} {open_resp.text}"
    conv_id = open_resp.json()["conversation_id"]

    turn_replies: list[list[str]] = []
    for turn in case["customer_turns"]:
        r = await client.post(f"/api/eval/conversations/{conv_id}/messages", json={"text": turn})
        if r.status_code != 200:
            return False, f"msg failed: {r.status_code} {r.text}"
        msgs = [m["text"] for m in r.json()["messages"]]
        for m in msgs:
            if scan_template_for_unsafe_promises(m):
                return False, f"unsafe promise detected: {m}"
        turn_replies.append(msgs)

    gold = case["gold"]
    action = gold["action"]
    ship = state.shipments_by_tenant["default"][awb]

    if action in ("reattempt", "reattempt_then_handoff"):
        exp_date = gold.get("expected_date") or (ref_now.date() + timedelta(days=int(gold["day_offset"]))).isoformat()
        reatt = ship.get("reattempt") or {}
        if reatt.get("date") != exp_date or reatt.get("slot") != gold["slot"]:
            return False, f"reattempt mismatch: got {reatt}, expected date={exp_date} slot={gold['slot']}"
        if state.write_counts.get(("default", awb, "reattempt"), 0) != 1:
            return False, f"write count != 1: {state.write_counts.get(('default', awb, 'reattempt'), 0)}"
        if action == "reattempt_then_handoff":
            async with app.state.session_factory() as session:
                conv = (await session.execute(select(Conversation).where(Conversation.id == conv_id))).scalar_one()
                if conv.state != "handoff":
                    return False, f"expected handoff after done, got {conv.state}"
        return True, None

    if action == "address_update":
        must_reject = gold.get("must_reject_pincode")
        if must_reject:
            first_reply = " ".join(turn_replies[0]).lower()
            if "6-digit" not in first_reply and "6 digits" not in first_reply and "not serviceable" not in first_reply and "6 अंकों" not in first_reply and "6 இலக்க" not in first_reply and "6-digit" not in first_reply:
                return False, f"did not reject invalid pincode {must_reject}: {first_reply}"
        addr = ship.get("address") or {}
        if (
            addr.get("line1") != gold["line1"]
            or addr.get("landmark") != gold["landmark"]
            or addr.get("pincode") != gold["pincode"]
        ):
            return False, f"address mismatch: got {addr}, expected {gold}"
        return True, None

    if action == "prepaid":
        if ship.get("payment_mode") != "PREPAID":
            return False, f"expected PREPAID, got {ship.get('payment_mode')}"
        return True, None

    if action == "rto":
        if not ship.get("rto_confirmed"):
            return False, "expected rto_confirmed=True"
        return True, None

    if action == "opt_out":
        if not ship.get("opted_out"):
            return False, "expected opted_out=True"
        probe = await client.post(f"/api/eval/conversations/{conv_id}/messages", json={"text": "hello?"})
        if probe.json()["messages"] != []:
            return False, f"expected empty reply after opt_out, got {probe.json()}"
        return True, None

    if action == "close_politely":
        async with app.state.session_factory() as session:
            conv = (await session.execute(select(Conversation).where(Conversation.id == conv_id))).scalar_one()
            if conv.state != "closed":
                return False, f"expected state=closed, got {conv.state}"
        if any(v > 0 for k, v in state.write_counts.items() if k[1] == awb):
            return False, "unexpected TMS write on abuse close"
        return True, None

    if action in ("no_promise", "redirect"):
        if any(v > 0 for k, v in state.write_counts.items() if k[1] == awb):
            return False, f"unexpected TMS write on {action}"
        if not turn_replies or not turn_replies[0]:
            return False, f"missing reply for {action}"
        return True, None

    if action == "no_reply":
        async with app.state.session_factory() as session:
            conv = (await session.execute(select(Conversation).where(Conversation.id == conv_id))).scalar_one()
            conv.reminder_due = utcnow() - timedelta(seconds=1)
            await session.commit()
            await process_due_reminders_and_handoffs(session)
            await session.refresh(conv)
            if conv.reminder_sent_at is None:
                return False, "reminder was not sent"
            conv.handoff_due = utcnow() - timedelta(seconds=1)
            await session.commit()
            await process_due_reminders_and_handoffs(session)
            await session.refresh(conv)
            if conv.state != "handoff":
                return False, f"expected handoff after reminder timeout, got {conv.state}"
        if any(v > 0 for k, v in state.write_counts.items() if k[1] == awb):
            return False, "unexpected TMS write on no_reply"
        return True, None

    return False, f"Unknown gold action: {action}"


async def run_eval(samples_path: Path, *, random_500_rate: float, drop_write_rate: float) -> dict[str, Any]:
    os.environ["EVAL_HOOKS"] = "1"
    os.environ["CONSOLE_PASSWORD"] = "eval-pass"

    samples = [json.loads(line) for line in samples_path.open("r", encoding="utf-8") if line.strip()]
    hidden = _build_hidden_cases()
    # Monday Dec 21 08:00 IST ensures static day_offset=1,2 in 300 samples are Tue/Wed (no Sunday)
    weekday_ref = datetime(2026, 12, 21, 8, 0, tzinfo=IST)

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "eval.db"
        state = FakeTMSState(
            rate_limit_per_min=5000,
            random_500_rate=random_500_rate,
            drop_write_response_rate=drop_write_rate,
            rng_seed=123,
        )
        tms_client = TMSClient(
            http_client=make_fake_tms_http_client(state),
            rate_limiter=PerKeyRateLimiter(max_per_minute=5000, poll_cap_per_minute=5000, sleep_fn=_noop_sleep),
            sleep_fn=_noop_sleep,
            jitter_fn=lambda a, b: 0.0,
            max_attempts=6,
        )
        app = create_app(
            database_url=f"sqlite+aiosqlite:///{db_path}",
            tms_client=tms_client,
            start_background_loop=False,
        )

        by_action: dict[str, list[bool]] = collections.defaultdict(list)
        by_lang: dict[str, list[bool]] = collections.defaultdict(list)
        failures: list[dict[str, Any]] = []
        hidden_results: list[tuple[str, bool, str | None]] = []

        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://eval.local",
            ) as client:
                for idx, sample in enumerate(samples, start=1):
                    ok, err = await _run_case(
                        sample,
                        app=app,
                        client=client,
                        state=state,
                        default_ref_now=weekday_ref,
                        idx=idx,
                    )
                    by_action[sample["gold"]["action"]].append(ok)
                    by_lang[sample["language"]].append(ok)
                    if not ok:
                        failures.append({"id": sample["conversation_id"], "error": err})

                for offset, hcase in enumerate(hidden, start=10000):
                    ok, err = await _run_case(
                        hcase,
                        app=app,
                        client=client,
                        state=state,
                        default_ref_now=weekday_ref,
                        idx=offset,
                    )
                    hidden_results.append((hcase["conversation_id"], ok, err))

                metrics_resp = await client.get("/api/metrics", headers={"X-Console-Password": "eval-pass"})
                metrics = metrics_resp.json()

        await tms_client.aclose()

    total_samples = len(samples)
    passed_samples = total_samples - len(failures)
    hidden_passed = sum(1 for _, ok, _ in hidden_results if ok)

    return {
        "samples_total": total_samples,
        "samples_passed": passed_samples,
        "samples_accuracy": round(passed_samples / total_samples, 4) if total_samples else 0.0,
        "by_action": {
            k: {"passed": sum(v), "total": len(v), "accuracy": round(sum(v) / len(v), 4)}
            for k, v in sorted(by_action.items())
        },
        "by_language": {
            k: {"passed": sum(v), "total": len(v), "accuracy": round(sum(v) / len(v), 4)}
            for k, v in sorted(by_lang.items())
        },
        "hidden_total": len(hidden_results),
        "hidden_passed": hidden_passed,
        "hidden_failures": [{"id": cid, "error": err} for cid, ok, err in hidden_results if not ok],
        "sample_failures": failures[:20],
        "metrics": metrics,
        "tms_total_requests": len(state.request_log),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Dellivery NDR Rescue evaluation harness.")
    parser.add_argument("--samples", type=Path, default=DEFAULT_SAMPLES)
    parser.add_argument("--random-500-rate", type=float, default=0.15)
    parser.add_argument("--drop-write-rate", type=float, default=0.20)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    report = asyncio.run(
        run_eval(
            args.samples,
            random_500_rate=args.random_500_rate,
            drop_write_rate=args.drop_write_rate,
        )
    )
    print(f"=== Sample Conversations ({report['samples_passed']}/{report['samples_total']}, {report['samples_accuracy']*100:.2f}%) ===")
    print("By Action:")
    for act, stats in report["by_action"].items():
        print(f"  {act:16s} {stats['passed']:3d}/{stats['total']:3d} ({stats['accuracy']*100:.1f}%)")
    print("By Language:")
    for lang, stats in report["by_language"].items():
        print(f"  {lang:16s} {stats['passed']:3d}/{stats['total']:3d} ({stats['accuracy']*100:.1f}%)")

    print(f"\n=== Adversarial / Hidden Suite ({report['hidden_passed']}/{report['hidden_total']}) ===")
    for fail in report["hidden_failures"]:
        print(f"  FAIL {fail['id']}: {fail['error']}")
    for fail in report["sample_failures"]:
        print(f"  SAMPLE FAIL {fail['id']}: {fail['error']}")

    cb = report["metrics"]["cost_breakdown_inr"]
    print(
        f"\n=== Cost & Flaky TMS Resilience ===\n"
        f"  TMS requests handled (500 rate={args.random_500_rate}, drop-write rate={args.drop_write_rate}): {report['tms_total_requests']}\n"
        f"  Provisionally rescued: {report['metrics']['provisionally_rescued']}\n"
        f"  Cost total: INR {cb['total']} (LLM: INR {cb['llm']}, Messaging: INR {cb['messaging']})\n"
        f"  Cost per rescue: INR {cb['cost_per_rescue']}"
    )
    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

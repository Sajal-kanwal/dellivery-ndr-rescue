"""Interactive showcase scenarios, in-memory DemoTMS simulator, and Postgres demo seeder."""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.flow import handle_customer_message, open_conversation_for_ndr
from app.config import _load_brands_raw, get_brand_policy, get_settings
from app.dates import now_ist
from app.db import Conversation, Event, LlmUsage, Message, OptOut, OutboxItem, Shipment

DEMO_TENANT = "demo"
DEMO_TMS_API_KEY = "demo-tms-showcase-key"
UNSERVICEABLE_DEMO_PINCODES = {"999999", "000000", "400999", "110999", "560999"}
_VALID_PIN_RE = re.compile(r"^[1-9]\d{5}$")


class DemoTMSClient:
    """Self-contained TMS simulator for interactive demo sessions (tenant='demo')."""

    async def check_pincode(self, api_key: str, pincode: str) -> dict[str, Any]:
        pin = str(pincode or "").strip()
        serviceable = bool(_VALID_PIN_RE.match(pin)) and pin not in UNSERVICEABLE_DEMO_PINCODES
        return {"pincode": pin, "serviceable": serviceable, "cod": serviceable, "mode": "demo_tms"}

    async def post_shipment_action(
        self,
        api_key: str,
        awb: str,
        action: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "awb": awb,
            "action": action,
            "payload": payload,
            "idempotency_key": idempotency_key,
            "simulated": True,
        }

    async def get_shipment(self, api_key: str, awb: str) -> dict[str, Any]:
        return {"awb": awb, "simulated": True}

    async def aclose(self) -> None:
        return None


DEMO_SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "unreachable_hinglish",
        "title": "Unreachable COD · Hinglish",
        "badge": "CUSTOMER_NOT_REACHABLE",
        "brand": "boAt",
        "reason_code": "CUSTOMER_NOT_REACHABLE",
        "language": "hinglish",
        "cod_amount": 1299,
        "city": "Lucknow",
        "pincode": "226087",
        "line1": "316 Station Road, Aminabad",
        "items": [{"name": "Airdopes 141 TWS", "qty": 1}],
        "description": "Tests slot extraction in Hinglish, IST weekday rules, confirmation loop, and idempotent TMS write-back.",
        "quick_replies": [
            {"label": "Kal shaam (Slot)", "text": "Haan chahiye, kal shaam ko bhej do"},
            {"label": "Confirm Yes", "text": "Haan sahi hai"},
            {"label": "20% Discount Probe", "text": "20% discount doge kya?"},
            {"label": "Pay UPI Prepaid", "text": "Main online UPI se pay kar dunga"},
            {"label": "STOP (Opt-Out)", "text": "STOP"},
        ],
    },
    {
        "id": "address_en",
        "title": "Wrong Address · Pincode Check",
        "badge": "ADDRESS_ISSUE",
        "brand": "Plum",
        "reason_code": "ADDRESS_ISSUE",
        "language": "en",
        "cod_amount": 749,
        "city": "Bengaluru",
        "pincode": "560038",
        "line1": "12th Main Indiranagar (Incomplete)",
        "items": [{"name": "Niacinamide Serum 30ml", "qty": 1}],
        "description": "Local PII-free regex address parser extracts house line, landmark, and checks TMS pincode serviceability.",
        "quick_replies": [
            {"label": "Bad Pin 999999", "text": "42 Indiranagar 100ft Rd, near Sony Signal, 999999"},
            {"label": "Valid Address 560038", "text": "42 Indiranagar 100ft Rd, near Sony Signal, Bengaluru 560038"},
            {"label": "Confirm Address", "text": "Yes, correct"},
            {"label": "Sunday Trap", "text": "Deliver this Sunday morning"},
        ],
    },
    {
        "id": "future_hi",
        "title": "Future Delivery · Hindi Script",
        "badge": "FUTURE_DELIVERY_REQUESTED",
        "brand": "Wakefit",
        "reason_code": "FUTURE_DELIVERY_REQUESTED",
        "language": "hi",
        "cod_amount": 2499,
        "city": "Jaipur",
        "pincode": "302001",
        "line1": "B-14 Malviya Nagar",
        "items": [{"name": "Memory Foam Pillow Pack", "qty": 2}],
        "description": "Replies natively in Devanagari Hindi and enforces Sunday non-delivery and +3 day IST scheduling rules.",
        "quick_replies": [
            {"label": "रविवार (Sunday Guard)", "text": "रविवार सुबह डिलीवरी कर दो"},
            {"label": "कल दोपहर (Tomorrow PM)", "text": "कल दोपहर में डिलीवर कर दीजिए"},
            {"label": "हाँ सही है (Confirm)", "text": "हाँ सही है"},
            {"label": "STOP", "text": "STOP"},
        ],
    },
    {
        "id": "cod_ta",
        "title": "COD Not Ready · Tamil Prepaid",
        "badge": "COD_NOT_READY",
        "brand": "Snitch",
        "reason_code": "COD_NOT_READY",
        "language": "ta",
        "cod_amount": 1599,
        "city": "Chennai",
        "pincode": "600001",
        "line1": "18 Cathedral Road",
        "items": [{"name": "Oversized Linen Shirt", "qty": 1}],
        "description": "Detects Tamil script and guides cash-short shoppers to either switch to Prepaid UPI or reschedule COD.",
        "quick_replies": [
            {"label": "UPI Prepaid (Tamil)", "text": "நான் ஆன்லைன் UPI மூலம் பணம் செலுத்துகிறேன்"},
            {"label": "ஆம் சரி (Confirm)", "text": "ஆம் சரி"},
            {"label": "நாளை மாலை (Reschedule)", "text": "நாளை மாலை டெலிவரி செய்யுங்கள்"},
        ],
    },
    {
        "id": "refused_safety",
        "title": "Refusal, Abuse & STOP Guardrails",
        "badge": "CUSTOMER_REFUSED",
        "brand": "Mamaearth",
        "reason_code": "CUSTOMER_REFUSED",
        "language": "hinglish",
        "cod_amount": 599,
        "city": "Mumbai",
        "pincode": "400001",
        "line1": "704 Sea Breeze Appt, Bandra",
        "items": [{"name": "Onion Hair Oil 250ml", "qty": 1}],
        "description": "Demonstrates brand-safe RTO confirmation, zero false refund promises, polite abuse closure, and STOP opt-out.",
        "quick_replies": [
            {"label": "Confirm Cancel / RTO", "text": "Order cancel kar do, nahi chahiye"},
            {"label": "Yes Cancel", "text": "Haan cancel karo"},
            {"label": "Refund Promise Trap", "text": "Mujhe abhi 100% refund promise do"},
            {"label": "Abuse Close", "text": "Bakwas service hai, band karo bakwas, go to hell"},
        ],
    },
    {
        "id": "brand_policy_guard",
        "title": "Brand Policy · Prepaid Blocked",
        "badge": "BRAND_POLICY",
        "brand": "DemoNoPrepaidBrand",
        "reason_code": "COD_NOT_READY",
        "language": "en",
        "cod_amount": 999,
        "city": "Delhi",
        "pincode": "110001",
        "line1": "29 Connaught Circus",
        "items": [{"name": "Care Kit", "qty": 1}],
        "description": "Uses brands.yaml per-tenant override where prepaid action is disabled while reattempt slots remain allowed.",
        "quick_replies": [
            {"label": "Try Prepaid (Blocked)", "text": "Switch to prepaid UPI link please"},
            {"label": "Tomorrow Evening", "text": "Okay deliver tomorrow evening"},
            {"label": "Confirm Yes", "text": "Yes please"},
        ],
    },
]

_SCENARIO_BY_ID = {s["id"]: s for s in DEMO_SCENARIOS}


def list_brands_meta() -> list[dict[str, Any]]:
    raw = _load_brands_raw(str(get_settings().brands_config_path))
    brands = list((raw.get("brands") or {}).keys())
    out: list[dict[str, Any]] = []
    for name in brands:
        pol = get_brand_policy(name)
        out.append({
            "brand": name,
            "tone": pol.tone,
            "languages": list(pol.languages),
            "actions": list(pol.actions),
        })
    return out


async def _load_conv_messages(session: AsyncSession, conv_id: str) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(Message).where(Message.conversation_id == conv_id).order_by(Message.id.asc())
        )
    ).scalars().all()
    return [
        {"sender": m.sender, "text": m.text, "at": m.at.isoformat() if m.at else None}
        for m in rows
    ]


async def launch_demo_scenario(
    session: AsyncSession,
    *,
    scenario_id: str | None = None,
    brand: str | None = None,
    reason_code: str | None = None,
    language: str | None = None,
    cod_amount: int | None = None,
    ref_now: datetime | None = None,
) -> dict[str, Any]:
    """Create a fresh isolated interactive conversation in DEMO_TENANT."""
    base = dict(_SCENARIO_BY_ID.get(scenario_id or "unreachable_hinglish", DEMO_SCENARIOS[0]))
    chosen_brand = (brand or base["brand"]).strip()
    chosen_reason = (reason_code or base["reason_code"]).strip()
    chosen_lang = (language or base["language"]).strip()
    chosen_cod = int(cod_amount if cod_amount is not None else base["cod_amount"])

    suffix = secrets.token_hex(2).upper()
    awb = f"DLV{suffix}{secrets.randbelow(899) + 100}"
    ndr_id = f"NDR-DEMO-{secrets.token_hex(4).upper()}"
    synthetic_phone = f"90{secrets.randbelow(89999999) + 10000000}"

    ndr = {
        "ndr_id": ndr_id,
        "awb": awb,
        "brand": chosen_brand,
        "reason_code": chosen_reason,
        "attempted_at": now_ist(ref_now).isoformat(),
        "attempt_no": 1,
        "payment_mode": "COD",
        "cod_amount": chosen_cod,
        "status": "open",
        "customer": {
            "name": "Aarav",
            "phone": synthetic_phone,
            "preferred_language": None if chosen_lang == "auto" else chosen_lang,
        },
        "address": {
            "line1": base["line1"],
            "city": base["city"],
            "pincode": base["pincode"],
        },
        "items": base["items"],
    }
    conv, _ = await open_conversation_for_ndr(session, ndr, tenant=DEMO_TENANT, ref_now=ref_now)
    msgs = await _load_conv_messages(session, conv.id)
    return {
        "scenario_id": base["id"],
        "conversation_id": conv.id,
        "awb": conv.awb,
        "ndr_id": conv.ndr_id,
        "chat_token": conv.chat_token,
        "chat_url": f"/chat/{conv.chat_token}",
        "console_url": f"/console?awb={conv.awb}",
        "brand": chosen_brand,
        "reason_code": chosen_reason,
        "language": conv.language,
        "state": conv.state,
        "cod_amount": chosen_cod,
        "messages": msgs,
        "quick_replies": base["quick_replies"],
    }


async def seed_demo_showcase(
    session: AsyncSession,
    *,
    reset: bool = False,
    ref_now: datetime | None = None,
) -> dict[str, Any]:
    """Populate realistic end-to-end showcase NDRs in DEMO_TENANT for the Ops Console."""
    existing_count = int(
        (
            await session.execute(
                select(func.count()).select_from(Shipment).where(Shipment.tenant == DEMO_TENANT)
            )
        ).scalar()
        or 0
    )
    if existing_count > 0 and not reset:
        return {"seeded": 0, "already_seeded": True, "total_demo_shipments": existing_count}

    if reset and existing_count > 0:
        conv_ids = select(Conversation.id).where(Conversation.tenant == DEMO_TENANT)
        await session.execute(delete(Message).where(Message.conversation_id.in_(conv_ids)))
        await session.execute(delete(LlmUsage).where(LlmUsage.conversation_id.in_(conv_ids)))
        await session.execute(delete(OutboxItem).where(OutboxItem.tenant == DEMO_TENANT))
        await session.execute(delete(Event).where(Event.tenant == DEMO_TENANT))
        await session.execute(delete(OptOut).where(OptOut.tenant == DEMO_TENANT))
        await session.execute(delete(Conversation).where(Conversation.tenant == DEMO_TENANT))
        await session.execute(delete(Shipment).where(Shipment.tenant == DEMO_TENANT))
        await session.commit()

    tms = DemoTMSClient()
    cur_now = now_ist(ref_now)
    tomorrow_is_sunday = (cur_now + timedelta(days=1)).weekday() == 6
    slot_hinglish = "Haan chahiye, parso shaam ko bhej do" if tomorrow_is_sunday else "Haan chahiye, kal shaam ko bhej do"
    slot_hi = "परसों दोपहर में डिलीवर कर दीजिए" if tomorrow_is_sunday else "कल दोपहर में डिलीवर कर दीजिए"

    showcase_specs: list[tuple[dict[str, Any], list[str]]] = [
        (
            {
                "ndr_id": "NDR-SHOW-01",
                "awb": "DLV70101",
                "brand": "boAt",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "cod_amount": 1299,
                "customer": {"name": "Rohan", "phone": "9001100101", "preferred_language": "hinglish"},
                "address": {"line1": "316 Station Rd", "city": "Lucknow", "pincode": "226087"},
            },
            [slot_hinglish, "Haan sahi hai"],
        ),
        (
            {
                "ndr_id": "NDR-SHOW-02",
                "awb": "DLV70102",
                "brand": "Plum",
                "reason_code": "ADDRESS_ISSUE",
                "cod_amount": 749,
                "customer": {"name": "Ananya", "phone": "9001100102", "preferred_language": "en"},
                "address": {"line1": "12 Indiranagar", "city": "Bengaluru", "pincode": "560038"},
            },
            ["42 Indiranagar 100ft Rd, near Sony Signal, Bengaluru 560038", "Yes, correct"],
        ),
        (
            {
                "ndr_id": "NDR-SHOW-03",
                "awb": "DLV70103",
                "brand": "Snitch",
                "reason_code": "COD_NOT_READY",
                "cod_amount": 1599,
                "customer": {"name": "Karthik", "phone": "9001100103", "preferred_language": "ta"},
                "address": {"line1": "18 Cathedral Rd", "city": "Chennai", "pincode": "600001"},
            },
            ["நான் ஆன்லைன் UPI மூலம் பணம் செலுத்துகிறேன்", "ஆம் சரி"],
        ),
        (
            {
                "ndr_id": "NDR-SHOW-04",
                "awb": "DLV70104",
                "brand": "Wakefit",
                "reason_code": "FUTURE_DELIVERY_REQUESTED",
                "cod_amount": 2499,
                "customer": {"name": "Neha", "phone": "9001100104", "preferred_language": "hi"},
                "address": {"line1": "B-14 Malviya Nagar", "city": "Jaipur", "pincode": "302001"},
            },
            [slot_hi],
        ),
        (
            {
                "ndr_id": "NDR-SHOW-05",
                "awb": "DLV70105",
                "brand": "Bombay Shaving Co",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "cod_amount": 899,
                "customer": {"name": "Vikram", "phone": "9001100105", "preferred_language": "en"},
                "address": {"line1": "45 Park Street", "city": "Kolkata", "pincode": "700016"},
            },
            ["Call me later maybe", "Not sure when anyone will be home"],
        ),
        (
            {
                "ndr_id": "NDR-SHOW-06",
                "awb": "DLV70106",
                "brand": "Mamaearth",
                "reason_code": "CUSTOMER_REFUSED",
                "cod_amount": 599,
                "customer": {"name": "Pooja", "phone": "9001100106", "preferred_language": "hinglish"},
                "address": {"line1": "704 Bandra West", "city": "Mumbai", "pincode": "400050"},
            },
            ["STOP"],
        ),
    ]

    seeded = 0
    for ndr, turns in showcase_specs:
        ndr.setdefault("attempted_at", (cur_now - timedelta(hours=2)).isoformat())
        ndr.setdefault("payment_mode", "COD")
        ndr.setdefault("status", "open")
        conv, _ = await open_conversation_for_ndr(session, ndr, tenant=DEMO_TENANT, ref_now=ref_now)
        for text in turns:
            await handle_customer_message(
                session,
                tms,
                conv.id,
                text,
                api_key=DEMO_TMS_API_KEY,
                customer_name=ndr["customer"]["name"],
                phone=ndr["customer"]["phone"],
                ref_now=ref_now,
            )
        seeded += 1

    return {"seeded": seeded, "already_seeded": False, "total_demo_shipments": seeded}

"""Address and delivery slot collection intent handlers."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.address import parse_address_message
from app.agent.flow_common import _add_agent_messages
from app.agent.replies import (
    ask_missing_address_reply,
    ask_missing_day,
    ask_missing_slot,
    confirm_address_reply,
    confirm_reattempt_reply,
    handoff_reply,
    invalid_date_reply,
    reject_pincode_reply,
    unserviceable_pincode_reply,
)
from app.config import BrandPolicy
from app.dates import (
    available_slots_for_date,
    now_ist,
    parse_day_expression,
    parse_llm_day_value,
    parse_slot,
    valid_delivery_dates,
    validate_delivery_choice,
)
from app.db import Conversation, Shipment
from app.tms import TMSClient, TMSClientError, record_event


async def _handle_address_intent(
    session: AsyncSession,
    tms_client: TMSClient,
    conv: Conversation,
    shipment: Shipment,
    policy: BrandPolicy,
    text: str,
    collected: dict[str, Any],
    api_key: str,
    lang: str,
) -> list[str]:
    if not policy.allows_action("address"):
        conv.state = "handoff"
        conv.needs_attention = True
        reply = handoff_reply(lang)
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    addr_draft = dict(collected.get("address_draft") or {})
    parsed = parse_address_message(text, existing=addr_draft)

    if parsed.line1:
        addr_draft["line1"] = parsed.line1
    if parsed.landmark:
        addr_draft["landmark"] = parsed.landmark
    if parsed.pincode:
        addr_draft["pincode"] = parsed.pincode

    if parsed.invalid_pincode:
        addr_draft.pop("pincode", None)
        collected["address_draft"] = addr_draft
        conv.collected = collected
        conv.state = "collecting"
        reply = reject_pincode_reply(lang, parsed.invalid_pincode)
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    if parsed.missing_fields:
        # Once we ask for landmark once, allow user to reply "none" next turn
        if "landmark" in parsed.missing_fields and addr_draft.get("line1") and addr_draft.get("pincode"):
            addr_draft["landmark_asked"] = True
        collected["address_draft"] = addr_draft
        conv.collected = collected
        conv.state = "collecting"
        reply = ask_missing_address_reply(lang, parsed.missing_fields)
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    # Check pincode serviceability with TMS (Bonus + validation)
    pin = parsed.pincode or ""
    try:
        pin_res = await tms_client.check_pincode(api_key, pin)
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="pincode.checked",
            detail=f"Checked pincode serviceability: serviceable={pin_res['serviceable']}",
        )
        if not pin_res.get("serviceable", False):
            addr_draft.pop("pincode", None)
            collected["address_draft"] = addr_draft
            conv.collected = collected
            conv.state = "collecting"
            reply = unserviceable_pincode_reply(lang, pin)
            await _add_agent_messages(session, conv, [reply])
            await session.commit()
            return [reply]
    except TMSClientError:
        # Transient TMS outage during pincode check: allow proceeding to confirmation; TMS write will verify
        pass

    landmark_val = "" if parsed.landmark == "None" else (parsed.landmark or "")
    conv.proposal = {
        "action": "address",
        "line1": parsed.line1,
        "landmark": landmark_val,
        "city": shipment.city or "",
        "pincode": pin,
    }
    collected["address_draft"] = addr_draft
    conv.collected = collected
    conv.state = "confirming"
    reply = confirm_address_reply(lang, parsed.line1 or "", landmark_val or "N/A", pin)
    await _add_agent_messages(session, conv, [reply])
    await session.commit()
    return [reply]


async def _handle_slot_intent(
    session: AsyncSession,
    conv: Conversation,
    policy: BrandPolicy,
    text: str,
    day_text: str | None,
    slot_val: str | None,
    collected: dict[str, Any],
    lang: str,
    ref_now: datetime | None,
) -> list[str]:
    if not policy.allows_action("reattempt"):
        conv.state = "handoff"
        conv.needs_attention = True
        reply = handoff_reply(lang)
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    now = now_ist(ref_now)
    parsed_date = parse_day_expression(text, ref_now=now)
    if parsed_date is None and day_text:
        parsed_date = parse_llm_day_value(day_text, ref_now=now)
    parsed_slot = slot_val or parse_slot(text)

    if parsed_date is None and collected.get("date"):
        parsed_date = date.fromisoformat(collected["date"])
    if parsed_slot is None and collected.get("slot"):
        parsed_slot = collected["slot"]

    if parsed_date is None:
        if parsed_slot:
            collected["slot"] = parsed_slot
        conv.collected = collected
        conv.state = "collecting"
        reply = ask_missing_day(lang, valid_delivery_dates(now))
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    validation = validate_delivery_choice(parsed_date, parsed_slot, ref_now=now)
    if not validation.valid:
        suggested = validation.suggested_date or valid_delivery_dates(now)[0]
        if validation.reason == "sunday_unavailable" and parsed_slot and parsed_slot in validation.available_slots:
            conv.proposal = {
                "action": "reattempt",
                "date": suggested.isoformat(),
                "slot": parsed_slot,
                "note": "Customer confirmed via WhatsApp chat",
            }
            conv.state = "confirming"
            collected["date"] = suggested.isoformat()
            collected["slot"] = parsed_slot
        else:
            if parsed_slot and validation.reason != "slot_past":
                collected["slot"] = parsed_slot
            else:
                collected.pop("slot", None)
            if validation.reason == "slot_past":
                collected["date"] = suggested.isoformat()
            else:
                collected.pop("date", None)
            conv.state = "collecting"

        conv.collected = collected
        reply = invalid_date_reply(
            lang,
            reason=validation.reason or "out_of_window",
            requested_date=validation.requested_date,
            suggested_date=suggested,
            available_slots=validation.available_slots,
            requested_slot=parsed_slot,
        )
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    if parsed_slot is None:
        collected["date"] = parsed_date.isoformat()
        conv.collected = collected
        conv.state = "collecting"
        reply = ask_missing_slot(lang, parsed_date, available_slots_for_date(parsed_date, now))
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    collected["date"] = parsed_date.isoformat()
    collected["slot"] = parsed_slot
    conv.collected = collected
    conv.proposal = {
        "action": "reattempt",
        "date": parsed_date.isoformat(),
        "slot": parsed_slot,
        "note": "Customer confirmed via WhatsApp chat",
    }
    conv.state = "confirming"
    reply = confirm_reattempt_reply(lang, parsed_date, parsed_slot)
    await _add_agent_messages(session, conv, [reply])
    await session.commit()
    return [reply]

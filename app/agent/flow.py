"""Conversation state machine orchestrator."""

from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.address import parse_address_message
from app.agent.nlu import LLMCallable, classify_message, detect_language
from app.agent.replies import (
    already_scheduled_handoff_reply,
    ask_missing_address_reply,
    ask_missing_day,
    ask_missing_slot,
    close_politely_reply,
    confirm_address_reply,
    confirm_change_ask,
    confirm_prepaid_reply,
    confirm_reattempt_reply,
    confirm_rto_reply,
    confirmed_done_reply,
    handoff_reply,
    invalid_date_reply,
    no_promise_reply,
    noted_pending_reply,
    opening_reply,
    opt_out_reply,
    prepaid_unavailable_reply,
    redirect_reply,
    reject_pincode_reply,
    reminder_reply,
    unclear_first_reply,
    unserviceable_pincode_reply,
)
from app.config import BrandPolicy, get_brand_policy, get_settings
from app.dates import (
    available_slots_for_date,
    now_ist,
    parse_day_expression,
    parse_llm_day_value,
    parse_slot,
    valid_delivery_dates,
    validate_delivery_choice,
)
from app.db import Conversation, Message, OptOut, OutboxItem, Shipment, utcnow
from app.pii import detect_human_reply_warnings, hash_phone, mask_phone, mask_text
from app.tms import TMSClient, TMSClientError, enqueue_and_send_outbox, record_event

TERMINAL_STATES = {"closed", "opted_out", "handoff"}


def _parse_dt(val: Any) -> datetime:
    if isinstance(val, datetime):
        return val
    if isinstance(val, str) and val:
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
        except ValueError:
            pass
    return utcnow()


def _summarize_items(items: list[dict[str, Any]] | None) -> str | None:
    if not items:
        return None
    parts = [f"{it.get('name', it.get('sku', 'item'))} x{it.get('qty', 1)}" for it in items]
    return ", ".join(parts)


async def is_opted_out(session: AsyncSession, tenant: str, phone_hash: str) -> bool:
    row = (
        await session.execute(
            select(OptOut).where(OptOut.tenant == tenant, OptOut.phone_hash == phone_hash)
        )
    ).scalar_one_or_none()
    return row is not None


async def _add_agent_messages(
    session: AsyncSession,
    conv: Conversation,
    texts: list[str],
) -> None:
    for txt in texts:
        session.add(
            Message(
                conversation_id=conv.id,
                sender="agent",
                text=txt,
                masked_text=mask_text(txt),
                at=utcnow(),
            )
        )
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="agent.reply",
            detail=txt,
        )


async def open_conversation_for_ndr(
    session: AsyncSession,
    ndr: dict[str, Any],
    *,
    tenant: str,
    ref_now: datetime | None = None,
) -> tuple[Conversation, list[str]]:
    """Ingest an NDR event idempotently, create/reuse conversation, and emit opening reply."""
    settings = get_settings()
    awb = str(ndr["awb"])
    ndr_id = str(ndr.get("ndr_id") or f"NDR-{awb}")
    brand = str(ndr.get("brand") or "Unknown")
    reason_code = str(ndr.get("reason_code") or "CUSTOMER_NOT_REACHABLE")
    customer = ndr.get("customer") or {}
    address = ndr.get("address") or {}
    phone = str(customer.get("phone") or "")
    phone_hash = hash_phone(phone or awb) if phone else hash_phone(awb)
    masked_ph = mask_phone(phone) if phone else "******"
    pref_lang = customer.get("preferred_language")
    policy = get_brand_policy(brand)

    # Upsert shipment on (tenant, ndr_id)
    shipment = (
        await session.execute(
            select(Shipment).where(Shipment.tenant == tenant, Shipment.ndr_id == ndr_id)
        )
    ).scalar_one_or_none()
    if shipment is None:
        shipment = Shipment(
            tenant=tenant,
            awb=awb,
            ndr_id=ndr_id,
            brand=brand,
            reason_code=reason_code,
            courier_remark=ndr.get("courier_remark"),
            attempt_no=int(ndr.get("attempt_no", 1)),
            payment_mode=str(ndr.get("payment_mode") or "COD"),
            cod_amount=int(ndr.get("cod_amount", 0)),
            status=str(ndr.get("status") or "open"),
            preferred_language=pref_lang,
            phone_hash=phone_hash,
            masked_phone=masked_ph,
            city=address.get("city"),
            pincode=address.get("pincode"),
            items_summary=_summarize_items(ndr.get("items")),
            attempted_at=_parse_dt(ndr.get("attempted_at")),
        )
        session.add(shipment)
        await session.flush()
        await record_event(
            session,
            tenant=tenant,
            awb=awb,
            event_type="ndr.ingested",
            detail=f"Ingested {ndr_id} ({reason_code}) for {brand}, phone {masked_ph}",
        )

    # Reuse existing open conversation for same (tenant, ndr_id) if already created
    existing_conv = (
        await session.execute(
            select(Conversation).where(Conversation.tenant == tenant, Conversation.ndr_id == ndr_id)
        )
    ).scalar_one_or_none()
    if existing_conv is not None:
        msgs = (
            await session.execute(
                select(Message)
                .where(Message.conversation_id == existing_conv.id, Message.sender == "agent")
                .order_by(Message.id.asc())
            )
        ).scalars().all()
        return existing_conv, [m.text for m in msgs[:1]]

    lang = pref_lang if pref_lang in policy.languages else "auto"
    conv = Conversation(
        id=f"conv_{secrets.token_hex(6)}",
        tenant=tenant,
        awb=awb,
        ndr_id=ndr_id,
        chat_token=secrets.token_urlsafe(16),
        state="opened",
        language=lang,
        proposal=None,
        collected={"unclear_count": 0},
    )
    session.add(conv)

    # Enforce prior opt-out by phone_hash before sending ANY message
    if await is_opted_out(session, tenant, phone_hash):
        conv.state = "opted_out"
        conv.outcome = "opted_out"
        conv.resolved_at = utcnow()
        await record_event(
            session,
            tenant=tenant,
            awb=awb,
            conversation_id=conv.id,
            event_type="conversation.skipped_opt_out",
            detail="Customer phone previously opted out; zero messages sent",
        )
        await session.commit()
        return conv, []

    now = utcnow()
    conv.first_contact_at = now
    conv.reminder_due = now + timedelta(seconds=settings.reminder_delay_seconds)
    conv.handoff_due = now + timedelta(seconds=settings.reminder_delay_seconds + settings.handoff_delay_seconds)

    msg = opening_reply(reason_code, lang, brand=brand, awb=awb, tone=policy.tone)
    await record_event(
        session,
        tenant=tenant,
        awb=awb,
        conversation_id=conv.id,
        event_type="conversation.opened",
        detail=f"Opened conversation in language={lang} (tone={policy.tone})",
    )
    await _add_agent_messages(session, conv, [msg])
    await session.commit()
    return conv, [msg]


async def handle_customer_message(
    session: AsyncSession,
    tms_client: TMSClient,
    conversation_id: str,
    text: str,
    *,
    api_key: str,
    customer_name: str | None = None,
    phone: str | None = None,
    ref_now: datetime | None = None,
    llm_fn: LLMCallable | None = None,
) -> list[str]:
    """Process one customer message through rules/LLM + state machine + TMS write-back."""
    conv = (
        await session.execute(select(Conversation).where(Conversation.id == conversation_id))
    ).scalar_one_or_none()
    if conv is None:
        raise KeyError(f"Unknown conversation_id: {conversation_id}")

    shipment = (
        await session.execute(
            select(Shipment).where(Shipment.tenant == conv.tenant, Shipment.ndr_id == conv.ndr_id)
        )
    ).scalar_one()
    policy = get_brand_policy(shipment.brand)

    # Never message an opted-out phone hash
    if conv.state == "opted_out" or await is_opted_out(session, conv.tenant, shipment.phone_hash):
        conv.state = "opted_out"
        await session.commit()
        return []

    # Record incoming message (masked in event timeline)
    session.add(
        Message(
            conversation_id=conv.id,
            sender="customer",
            text=text,
            masked_text=mask_text(text),
            at=utcnow(),
        )
    )
    await record_event(
        session,
        tenant=conv.tenant,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="customer.message",
        detail=text,
    )

    # Clear pending reminder once customer engages
    conv.reminder_due = None
    conv.handoff_due = None

    # Stay silent while human ops owns the conversation or after closed/handoff
    if conv.state in ("human", "closed", "handoff"):
        # Still honor explicit opt-out even in handoff/human state
        nlu_check = await classify_message(
            text,
            state=conv.state,
            reason_code=shipment.reason_code,
            customer_name=customer_name,
            phone=phone,
            conversation_id=conv.id,
            session=session,
            llm_fn=llm_fn,
        )
        if nlu_check.intent == "opt_out":
            return await _execute_opt_out(session, tms_client, conv, shipment, api_key, conv.language)
        await session.commit()
        return []

    detected_lang = detect_language(text, conv.language)
    if detected_lang in policy.languages:
        conv.language = detected_lang
    elif conv.language == "auto":
        conv.language = "en"
    lang = "en" if conv.language == "auto" else conv.language

    nlu = await classify_message(
        text,
        state=conv.state,
        reason_code=shipment.reason_code,
        customer_name=customer_name,
        phone=phone,
        conversation_id=conv.id,
        session=session,
        llm_fn=llm_fn,
    )

    # Universal safety & policy intents
    if nlu.intent == "opt_out":
        return await _execute_opt_out(session, tms_client, conv, shipment, api_key, lang)

    if nlu.intent == "abuse":
        conv.state = "closed"
        conv.outcome = "closed"
        conv.resolved_at = utcnow()
        conv.needs_attention = False
        reply = close_politely_reply(lang, policy.ops_contact)
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="conversation.closed",
            detail="Closed politely after customer frustration/abuse; no TMS write",
        )
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    if nlu.intent == "money_ask":
        reply = no_promise_reply(lang)
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="safety.no_promise",
            detail="Declined discount/refund request without making promises",
        )
        if conv.state == "opened":
            conv.state = "collecting"
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    if nlu.intent == "off_topic":
        reply = redirect_reply(lang)
        if conv.state == "opened":
            conv.state = "collecting"
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    # Change of mind after conversation already resolved ("done")
    if conv.state == "done":
        prior_reattempt = (
            await session.execute(
                select(OutboxItem).where(
                    OutboxItem.tenant == conv.tenant,
                    OutboxItem.ndr_id == conv.ndr_id,
                    OutboxItem.action == "reattempt",
                    OutboxItem.status == "succeeded",
                )
            )
        ).scalar_one_or_none()
        if prior_reattempt is not None or conv.outcome == "reattempt":
            conv.state = "handoff"
            conv.needs_attention = True
            reply = already_scheduled_handoff_reply(lang)
            await record_event(
                session,
                tenant=conv.tenant,
                awb=conv.awb,
                conversation_id=conv.id,
                event_type="conversation.handoff",
                detail="Customer messaged after reattempt already booked; handed to ops to prevent double booking",
            )
            await _add_agent_messages(session, conv, [reply])
            await session.commit()
            return [reply]
        # Otherwise escalate cleanly to ops for manual handling
        conv.state = "handoff"
        conv.needs_attention = True
        reply = handoff_reply(lang)
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="conversation.handoff",
            detail="Follow-up after resolution handed to ops",
        )
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    collected = dict(conv.collected or {})

    # Confirmation state
    if conv.state == "confirming":
        if nlu.intent == "yes" and conv.proposal:
            collected["unclear_count"] = 0
            conv.collected = collected
            return await _confirm_and_write(session, tms_client, conv, shipment, api_key, lang)

        if nlu.intent == "no":
            conv.proposal = None
            conv.state = "collecting"
            collected["unclear_count"] = 0
            conv.collected = collected
            reply = confirm_change_ask(lang)
            await _add_agent_messages(session, conv, [reply])
            await session.commit()
            return [reply]

        # If customer changes day/slot while confirming (e.g. "no, parso"), keep prior slot if only day changed
        if nlu.intent == "slot" and conv.proposal and conv.proposal.get("action") == "reattempt":
            existing_slot = conv.proposal.get("slot")
            if existing_slot and "slot" not in collected:
                collected["slot"] = existing_slot
            conv.collected = collected
            conv.proposal = None
            conv.state = "collecting"
        else:
            # Customer switched paths or updated proposal details during confirmation
            conv.proposal = None
            conv.state = "collecting"

    # Active collection (opened / collecting)
    if nlu.intent == "prepaid":
        collected["unclear_count"] = 0
        conv.collected = collected
        if not policy.allows_action("prepaid"):
            reply = prepaid_unavailable_reply(lang)
            conv.state = "collecting"
            await _add_agent_messages(session, conv, [reply])
            await session.commit()
            return [reply]
        conv.proposal = {"action": "payment-mode", "mode": "prepaid"}
        conv.state = "confirming"
        reply = confirm_prepaid_reply(lang)
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    if nlu.intent == "cancel":
        collected["unclear_count"] = 0
        conv.collected = collected
        if not policy.allows_action("rto"):
            conv.state = "handoff"
            conv.needs_attention = True
            reply = handoff_reply(lang)
            await _add_agent_messages(session, conv, [reply])
            await session.commit()
            return [reply]
        conv.proposal = {"action": "rto", "reason": "Customer requested cancellation/return"}
        conv.state = "confirming"
        reply = confirm_rto_reply(lang)
        await _add_agent_messages(session, conv, [reply])
        await session.commit()
        return [reply]

    if nlu.intent == "address":
        collected["unclear_count"] = 0
        return await _handle_address_intent(
            session, tms_client, conv, shipment, policy, text, collected, api_key, lang
        )

    if nlu.intent == "slot":
        collected["unclear_count"] = 0
        return await _handle_slot_intent(
            session, conv, policy, text, nlu.day_text, nlu.slot, collected, lang, ref_now
        )

    # Unclear message handling (handoff on 2nd consecutive unclear)
    unclear_count = int(collected.get("unclear_count", 0)) + 1
    collected["unclear_count"] = unclear_count
    conv.collected = collected
    if unclear_count >= 2:
        conv.state = "handoff"
        conv.needs_attention = True
        reply = handoff_reply(lang)
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="conversation.handoff",
            detail="Handed off to ops after two unclear replies",
        )
    else:
        conv.state = "collecting"
        reply = unclear_first_reply(lang)

    await _add_agent_messages(session, conv, [reply])
    await session.commit()
    return [reply]


async def _execute_opt_out(
    session: AsyncSession,
    tms_client: TMSClient,
    conv: Conversation,
    shipment: Shipment,
    api_key: str,
    lang: str,
) -> list[str]:
    if not await is_opted_out(session, conv.tenant, shipment.phone_hash):
        session.add(OptOut(tenant=conv.tenant, phone_hash=shipment.phone_hash, at=utcnow()))
    conv.state = "opted_out"
    conv.outcome = "opted_out"
    conv.resolved_at = utcnow()
    conv.needs_attention = False
    conv.reminder_due = None
    conv.handoff_due = None

    await record_event(
        session,
        tenant=conv.tenant,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="conversation.opted_out",
        detail=f"Customer opted out (phone {shipment.masked_phone})",
    )
    await enqueue_and_send_outbox(
        session,
        tms_client,
        tenant=conv.tenant,
        awb=conv.awb,
        ndr_id=conv.ndr_id,
        conversation_id=conv.id,
        action="opt-out",
        payload={},
        api_key=api_key,
    )
    reply = opt_out_reply("en" if lang == "auto" else lang)
    await _add_agent_messages(session, conv, [reply])
    await session.commit()
    return [reply]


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
            # Offer the next valid day (e.g. Monday 28 Dec) with their slot ready to confirm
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


async def _confirm_and_write(
    session: AsyncSession,
    tms_client: TMSClient,
    conv: Conversation,
    shipment: Shipment,
    api_key: str,
    lang: str,
) -> list[str]:
    proposal = dict(conv.proposal or {})
    action = str(proposal.get("action"))
    payload = {k: v for k, v in proposal.items() if k != "action"}

    conv.state = "writing"
    await session.commit()

    outbox_res = await enqueue_and_send_outbox(
        session,
        tms_client,
        tenant=conv.tenant,
        awb=conv.awb,
        ndr_id=conv.ndr_id,
        conversation_id=conv.id,
        action=action,
        payload=payload,
        api_key=api_key,
    )

    if outbox_res.status == "succeeded":
        conv.state = "done"
        conv.outcome = "rto" if action == "rto" else ("prepaid" if action == "payment-mode" else action)
        conv.resolved_at = utcnow()
        conv.needs_attention = False
        reply = confirmed_done_reply(lang, action, proposal)
    elif outbox_res.status in ("uncertain", "pending"):
        conv.state = "writing"
        conv.needs_attention = True
        reply = noted_pending_reply(lang)
    else:
        conv.state = "handoff"
        conv.needs_attention = True
        reply = handoff_reply(lang)

    await _add_agent_messages(session, conv, [reply])
    await session.commit()
    return [reply]


async def process_due_reminders_and_handoffs(session: AsyncSession) -> int:
    """Send at most one reminder to silent customers, then hand off to ops if still silent."""
    now = utcnow()
    processed = 0

    # 1. Due reminders
    to_remind = (
        await session.execute(
            select(Conversation).where(
                Conversation.state.in_(("opened", "collecting")),
                Conversation.reminder_sent_at.is_(None),
                Conversation.reminder_due.is_not(None),
                Conversation.reminder_due <= now,
            )
        )
    ).scalars().all()
    for conv in to_remind:
        shipment = (
            await session.execute(
                select(Shipment).where(Shipment.tenant == conv.tenant, Shipment.ndr_id == conv.ndr_id)
            )
        ).scalar_one_or_none()
        if shipment and await is_opted_out(session, conv.tenant, shipment.phone_hash):
            conv.state = "opted_out"
            conv.reminder_due = None
            conv.handoff_due = None
            continue
        lang = "en" if conv.language == "auto" else conv.language
        brand = shipment.brand if shipment else "Dellivery"
        msg = reminder_reply(lang, brand=brand, awb=conv.awb)
        conv.reminder_sent_at = now
        conv.reminder_due = None
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="reminder.sent",
            detail="Sent single reminder after no reply",
        )
        await _add_agent_messages(session, conv, [msg])
        processed += 1

    # 2. Due handoffs after reminder with no reply
    to_handoff = (
        await session.execute(
            select(Conversation).where(
                Conversation.state.in_(("opened", "collecting")),
                Conversation.reminder_sent_at.is_not(None),
                Conversation.handoff_due.is_not(None),
                Conversation.handoff_due <= now,
            )
        )
    ).scalars().all()
    for conv in to_handoff:
        conv.state = "handoff"
        conv.outcome = "handoff"
        conv.needs_attention = True
        conv.handoff_due = None
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="conversation.handoff",
            detail="No reply after one reminder; handed off to ops queue",
        )
        processed += 1

    if processed:
        await session.commit()
    return processed


async def human_takeover(session: AsyncSession, conv_id: str, owner: str = "ops") -> Conversation:
    conv = (await session.execute(select(Conversation).where(Conversation.id == conv_id))).scalar_one()
    conv.state = "human"
    conv.human_owner = owner
    conv.reminder_due = None
    conv.handoff_due = None
    await record_event(
        session,
        tenant=conv.tenant,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="human.takeover",
        detail=f"Ops human takeover by {owner}",
    )
    await session.commit()
    return conv


async def human_send_reply(session: AsyncSession, conv_id: str, text: str, owner: str = "ops") -> Message:
    conv = (await session.execute(select(Conversation).where(Conversation.id == conv_id))).scalar_one()
    shipment = (
        await session.execute(
            select(Shipment).where(Shipment.tenant == conv.tenant, Shipment.ndr_id == conv.ndr_id)
        )
    ).scalar_one_or_none()
    if shipment and await is_opted_out(session, conv.tenant, shipment.phone_hash):
        raise ValueError("Customer has opted out; cannot send message")
    if conv.state == "opted_out":
        raise ValueError("Conversation is opted out; cannot send message")

    if conv.state != "human":
        conv.state = "human"
        conv.human_owner = owner

    warnings = detect_human_reply_warnings(text)
    warning_str = f"Policy warning: mentions {', '.join(warnings)}" if warnings else None

    msg = Message(
        conversation_id=conv.id,
        sender="human",
        text=text,
        masked_text=mask_text(text),
        warning=warning_str,
        at=utcnow(),
    )
    session.add(msg)
    await record_event(
        session,
        tenant=conv.tenant,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="human.reply",
        detail=f"Human reply sent ({owner}): {text}",
    )
    if warning_str:
        await record_event(
            session,
            tenant=conv.tenant,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="safety.warning",
            detail=warning_str,
        )
    await session.commit()
    return msg


async def human_release(session: AsyncSession, conv_id: str) -> Conversation:
    conv = (await session.execute(select(Conversation).where(Conversation.id == conv_id))).scalar_one()
    conv.human_owner = None
    if conv.resolved_at is not None and conv.outcome in ("reattempt", "address", "prepaid", "rto"):
        conv.state = "done"
    else:
        conv.state = "collecting"
    await record_event(
        session,
        tenant=conv.tenant,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="human.released",
        detail=f"Conversation released back to agent (state={conv.state})",
    )
    await session.commit()
    return conv

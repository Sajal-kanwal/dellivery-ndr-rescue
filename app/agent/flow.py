"""Conversation state machine orchestrator and public flow API."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.flow_common import TERMINAL_STATES, _add_agent_messages, is_opted_out
from app.agent.flow_intents import _handle_address_intent, _handle_slot_intent
from app.agent.flow_open import open_conversation_for_ndr
from app.agent.flow_ops import (
    human_release,
    human_send_reply,
    human_takeover,
    process_due_reminders_and_handoffs,
)
from app.agent.flow_write import _confirm_and_write, _execute_opt_out
from app.agent.nlu import LLMCallable, classify_message, detect_language
from app.agent.replies import (
    already_scheduled_handoff_reply,
    close_politely_reply,
    confirm_change_ask,
    confirm_prepaid_reply,
    confirm_rto_reply,
    handoff_reply,
    no_promise_reply,
    prepaid_unavailable_reply,
    redirect_reply,
    unclear_first_reply,
)
from app.config import get_brand_policy
from app.db import Conversation, Message, OutboxItem, Shipment, utcnow
from app.pii import mask_text
from app.tms import TMSClient, record_event

__all__ = [
    "TERMINAL_STATES",
    "handle_customer_message",
    "human_release",
    "human_send_reply",
    "human_takeover",
    "is_opted_out",
    "open_conversation_for_ndr",
    "process_due_reminders_and_handoffs",
]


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

    if conv.tenant == "demo":
        from app.demo import DEMO_TMS_API_KEY, DemoTMSClient

        tms_client = DemoTMSClient()
        api_key = DEMO_TMS_API_KEY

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

    conv.reminder_due = None
    conv.handoff_due = None

    if conv.state in ("human", "closed", "handoff"):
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

        if nlu.intent == "slot" and conv.proposal and conv.proposal.get("action") == "reattempt":
            existing_slot = conv.proposal.get("slot")
            if existing_slot and "slot" not in collected:
                collected["slot"] = existing_slot
            conv.collected = collected
            conv.proposal = None
            conv.state = "collecting"
        else:
            conv.proposal = None
            conv.state = "collecting"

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

"""Reminder/handoff sweeps and ops human-takeover helpers."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.flow_common import _add_agent_messages, is_opted_out
from app.agent.replies import reminder_reply
from app.db import Conversation, Message, Shipment, utcnow
from app.pii import detect_human_reply_warnings, mask_text
from app.tms import record_event


async def process_due_reminders_and_handoffs(session: AsyncSession) -> int:
    """Send at most one reminder to silent customers, then hand off to ops if still silent."""
    now = utcnow()
    processed = 0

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

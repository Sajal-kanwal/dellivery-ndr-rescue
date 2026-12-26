"""Opt-out and confirmation TMS write-back execution helpers."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.flow_common import _add_agent_messages, is_opted_out
from app.agent.replies import (
    confirmed_done_reply,
    handoff_reply,
    noted_pending_reply,
    opt_out_reply,
)
from app.db import Conversation, OptOut, Shipment, utcnow
from app.tms import TMSClient, enqueue_and_send_outbox, record_event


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

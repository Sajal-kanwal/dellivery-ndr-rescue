"""Idempotent NDR ingestion and conversation opening."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.flow_common import _add_agent_messages, _parse_dt, _summarize_items, is_opted_out
from app.agent.replies import opening_reply
from app.config import get_brand_policy, get_settings
from app.db import Conversation, Message, Shipment, utcnow
from app.pii import hash_phone, mask_phone
from app.tms import record_event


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

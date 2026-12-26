"""Shipment state verification and masked timeline helpers."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Conversation, Event, utcnow
from app.pii import mask_text


def shipment_confirms_action(shipment_data: dict[str, Any], action: str, payload: dict[str, Any]) -> bool:
    """Verify via GET /v1/shipments/{awb} whether a write whose response was lost actually landed."""
    if not shipment_data:
        return False

    status = str(shipment_data.get("status", "")).lower()
    timeline = shipment_data.get("timeline") or shipment_data.get("events") or []
    timeline_str = json.dumps(timeline, ensure_ascii=False).lower() if timeline else ""

    if action == "reattempt":
        target_date = str(payload.get("date", ""))
        target_slot = str(payload.get("slot", ""))
        reattempt = shipment_data.get("reattempt") or shipment_data.get("scheduled_reattempt") or {}
        if isinstance(reattempt, dict):
            if reattempt.get("date") == target_date and reattempt.get("slot") == target_slot:
                return True
        if shipment_data.get("reattempt_date") == target_date and shipment_data.get("reattempt_slot") == target_slot:
            return True
        if target_date and target_date in timeline_str and target_slot in timeline_str:
            return True
        if "reattempt" in status and target_date in json.dumps(shipment_data):
            return True

    elif action == "address":
        pin = str(payload.get("pincode", ""))
        line1 = str(payload.get("line1", "")).lower()
        addr = shipment_data.get("address") or {}
        if isinstance(addr, dict):
            if str(addr.get("pincode", "")) == pin and line1 and line1 in str(addr.get("line1", "")).lower():
                return True
        if pin and line1 and pin in timeline_str and line1 in timeline_str:
            return True

    elif action == "payment-mode":
        if str(shipment_data.get("payment_mode", "")).lower() == "prepaid":
            return True
        if "prepaid" in timeline_str:
            return True

    elif action == "rto":
        if "rto" in status or shipment_data.get("rto_confirmed") is True:
            return True
        if "rto" in timeline_str:
            return True

    elif action == "opt-out":
        if shipment_data.get("opted_out") is True or "opt_out" in status or "opt-out" in status:
            return True
        if "opt-out" in timeline_str or "opt_out" in timeline_str:
            return True

    return False


async def record_event(
    session: AsyncSession,
    *,
    tenant: str,
    awb: str,
    event_type: str,
    detail: str,
    conversation_id: str | None = None,
) -> Event:
    evt = Event(
        tenant=tenant,
        awb=awb,
        conversation_id=conversation_id,
        type=event_type,
        detail=mask_text(detail),
        at=utcnow(),
    )
    session.add(evt)
    return evt


async def _flag_attention(session: AsyncSession, conversation_id: str | None) -> None:
    if not conversation_id:
        return
    conv = (
        await session.execute(select(Conversation).where(Conversation.id == conversation_id))
    ).scalar_one_or_none()
    if conv:
        conv.needs_attention = True


async def _clear_attention_if_resolved(session: AsyncSession, conversation_id: str | None) -> None:
    if not conversation_id:
        return
    conv = (
        await session.execute(select(Conversation).where(Conversation.id == conversation_id))
    ).scalar_one_or_none()
    if conv and conv.state in ("writing", "done"):
        conv.needs_attention = False

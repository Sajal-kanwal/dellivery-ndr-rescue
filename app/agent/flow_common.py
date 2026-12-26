"""Shared helpers for conversation state machine orchestrator."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Conversation, Message, OptOut, utcnow
from app.pii import mask_text
from app.tms import record_event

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

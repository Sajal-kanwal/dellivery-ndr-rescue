"""Operational metrics and unit-economics computation for the ops console."""

from __future__ import annotations

import statistics
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import Conversation, LlmUsage, Message, Shipment, utcnow


async def compute_metrics(session: AsyncSession) -> dict[str, Any]:
    """Compute funnel rates, median resolution latency, INR costs, and breakdowns."""
    settings = get_settings()
    total_ndrs = (await session.execute(select(func.count(Shipment.id)))).scalar_one() or 0
    convs = (await session.execute(select(Conversation))).scalars().all()
    ships = (await session.execute(select(Shipment))).scalars().all()
    ship_map = {(s.tenant, s.ndr_id): s for s in ships}

    contacted_convs = [c for c in convs if c.first_contact_at is not None]
    contacted = len(contacted_convs)

    resolved_outcomes = {"reattempt", "address", "prepaid", "rto"}
    rescued_outcomes = {"reattempt", "address", "prepaid"}

    resolved_convs = [c for c in convs if c.outcome in resolved_outcomes]
    rescued_convs = [c for c in convs if c.outcome in rescued_outcomes]
    rto_count = sum(1 for c in convs if c.outcome == "rto")
    opt_out_count = sum(1 for c in convs if c.outcome == "opted_out" or c.state == "opted_out")
    needs_attention_count = sum(1 for c in convs if c.needs_attention)

    resolve_minutes: list[float] = []
    for c in resolved_convs:
        ship = ship_map.get((c.tenant, c.ndr_id))
        if ship and c.resolved_at and ship.attempted_at:
            ra = c.resolved_at
            aa = ship.attempted_at
            if ra.tzinfo is None:
                ra = ra.replace(tzinfo=utcnow().tzinfo)
            if aa.tzinfo is None:
                aa = aa.replace(tzinfo=utcnow().tzinfo)
            delta_min = max(0.0, (ra - aa).total_seconds() / 60.0)
            resolve_minutes.append(delta_min)

    median_resolve = round(statistics.median(resolve_minutes), 1) if resolve_minutes else None

    llm_cost = float((await session.execute(select(func.coalesce(func.sum(LlmUsage.cost_inr), 0.0)))).scalar_one() or 0.0)
    outbound_count = (
        await session.execute(select(func.count(Message.id)).where(Message.sender.in_(("agent", "human"))))
    ).scalar_one() or 0
    msg_cost = round(outbound_count * settings.messaging_cost_per_msg_inr, 2)
    hosting_cost = round(len(rescued_convs) * settings.hosting_cost_per_rescue_inr, 2)
    total_cost = round(llm_cost + msg_cost + hosting_cost, 2)
    cost_per_rescue = round(total_cost / len(rescued_convs), 2) if rescued_convs else None

    by_brand: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    by_language: dict[str, int] = {}
    for s in ships:
        by_brand[s.brand] = by_brand.get(s.brand, 0) + 1
        by_reason[s.reason_code] = by_reason.get(s.reason_code, 0) + 1
    for c in convs:
        by_language[c.language] = by_language.get(c.language, 0) + 1

    return {
        "total_ndrs": total_ndrs,
        "contacted": contacted,
        "contacted_rate": round(contacted / total_ndrs, 4) if total_ndrs else 0.0,
        "resolved": len(resolved_convs),
        "resolved_rate": round(len(resolved_convs) / contacted, 4) if contacted else 0.0,
        "provisionally_rescued": len(rescued_convs),
        "rescued_rate": round(len(rescued_convs) / contacted, 4) if contacted else 0.0,
        "rto_confirmed": rto_count,
        "opted_out": opt_out_count,
        "needs_attention_count": needs_attention_count,
        "median_time_to_resolve_minutes": median_resolve,
        "cost_breakdown_inr": {
            "llm": round(llm_cost, 4),
            "messaging": msg_cost,
            "hosting": hosting_cost,
            "total": total_cost,
            "cost_per_rescue": cost_per_rescue,
        },
        "breakdowns": {
            "brand": by_brand,
            "reason": by_reason,
            "language": by_language,
        },
    }

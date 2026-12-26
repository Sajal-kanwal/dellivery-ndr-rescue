"""Transactional outbox for idempotent TMS write-backs and retries."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import Conversation, OutboxItem, utcnow
from app.pii import mask_text
from app.tms_client import TMSClient
from app.tms_limiter import TMSClientError, canonical_json, compute_idempotency_key
from app.tms_verify import (
    _clear_attention_if_resolved,
    _flag_attention,
    record_event,
    shipment_confirms_action,
)


@dataclass
class OutboxResult:
    status: str  # succeeded | uncertain | failed
    idempotency_key: str
    attempts: int
    response: dict[str, Any] | None = None
    error: str | None = None


async def enqueue_and_send_outbox(
    session: AsyncSession,
    tms_client: TMSClient,
    *,
    tenant: str,
    awb: str,
    ndr_id: str,
    conversation_id: str | None,
    action: str,
    payload: dict[str, Any],
    api_key: str,
) -> OutboxResult:
    """Persist outbox row with stable idempotency key before sending, then send + verify."""
    payload_str = canonical_json(payload)
    idem_key = compute_idempotency_key(tenant, ndr_id, action, payload)

    existing = (
        await session.execute(select(OutboxItem).where(OutboxItem.idempotency_key == idem_key))
    ).scalar_one_or_none()

    if existing is None:
        if action == "reattempt":
            prior_reattempt = (
                await session.execute(
                    select(OutboxItem).where(
                        OutboxItem.tenant == tenant,
                        OutboxItem.ndr_id == ndr_id,
                        OutboxItem.action == "reattempt",
                        OutboxItem.status == "succeeded",
                    )
                )
            ).scalar_one_or_none()
            if prior_reattempt is not None:
                return OutboxResult(
                    status="succeeded",
                    idempotency_key=prior_reattempt.idempotency_key,
                    attempts=prior_reattempt.attempts,
                    response=prior_reattempt.response_json,
                )

        item = OutboxItem(
            idempotency_key=idem_key,
            tenant=tenant,
            awb=awb,
            ndr_id=ndr_id,
            conversation_id=conversation_id,
            action=action,
            payload_json=payload_str,
            status="pending",
            attempts=0,
        )
        session.add(item)
        try:
            await session.flush()
            await record_event(
                session,
                tenant=tenant,
                awb=awb,
                conversation_id=conversation_id,
                event_type="tms.write_queued",
                detail=f"Queued {action} with key {idem_key[:12]}",
            )
            await session.commit()
        except IntegrityError:
            await session.rollback()
            existing = (
                await session.execute(select(OutboxItem).where(OutboxItem.idempotency_key == idem_key))
            ).scalar_one()
        else:
            existing = item

    if existing.status == "succeeded":
        return OutboxResult(
            status="succeeded",
            idempotency_key=existing.idempotency_key,
            attempts=existing.attempts,
            response=existing.response_json,
        )

    return await _attempt_outbox_item(session, tms_client, existing, api_key)


async def _attempt_outbox_item(
    session: AsyncSession,
    tms_client: TMSClient,
    item: OutboxItem,
    api_key: str,
) -> OutboxResult:
    payload = json.loads(item.payload_json)
    item.attempts += 1
    item.status = "in_flight"
    await session.commit()

    try:
        resp = await tms_client.post_shipment_action(
            api_key,
            item.awb,
            item.action,
            payload,
            item.idempotency_key,
        )
        item.status = "succeeded"
        item.response_json = resp
        item.last_error = None
        item.next_retry_at = None
        await record_event(
            session,
            tenant=item.tenant,
            awb=item.awb,
            conversation_id=item.conversation_id,
            event_type="tms.write_succeeded",
            detail=f"TMS {item.action} confirmed (key {item.idempotency_key[:12]})",
        )
        await _clear_attention_if_resolved(session, item.conversation_id)
        await session.commit()
        return OutboxResult(
            status="succeeded",
            idempotency_key=item.idempotency_key,
            attempts=item.attempts,
            response=resp,
        )
    except TMSClientError as exc:
        if not exc.retryable:
            item.status = "failed"
            item.last_error = mask_text(str(exc))
            item.next_retry_at = None
            await record_event(
                session,
                tenant=item.tenant,
                awb=item.awb,
                conversation_id=item.conversation_id,
                event_type="tms.write_failed",
                detail=f"TMS {item.action} rejected ({exc.status_code} {exc.code})",
            )
            await _flag_attention(session, item.conversation_id)
            await session.commit()
            return OutboxResult(
                status="failed",
                idempotency_key=item.idempotency_key,
                attempts=item.attempts,
                error=item.last_error,
            )

        # Retryable / lost-response error: read shipment from TMS to verify if write landed!
        try:
            shipment_data = await tms_client.get_shipment(api_key, item.awb)
            if shipment_confirms_action(shipment_data, item.action, payload):
                item.status = "succeeded"
                item.response_json = {"verified_via_get": True, "shipment": shipment_data}
                item.last_error = None
                item.next_retry_at = None
                await record_event(
                    session,
                    tenant=item.tenant,
                    awb=item.awb,
                    conversation_id=item.conversation_id,
                    event_type="tms.write_succeeded",
                    detail=f"TMS {item.action} confirmed via shipment read-back after lost response",
                )
                await _clear_attention_if_resolved(session, item.conversation_id)
                await session.commit()
                return OutboxResult(
                    status="succeeded",
                    idempotency_key=item.idempotency_key,
                    attempts=item.attempts,
                    response=item.response_json,
                )
        except TMSClientError:
            pass

        item.status = "uncertain"
        item.last_error = mask_text(str(exc))
        item.next_retry_at = utcnow() + timedelta(seconds=get_settings().outbox_retry_seconds)
        await record_event(
            session,
            tenant=item.tenant,
            awb=item.awb,
            conversation_id=item.conversation_id,
            event_type="tms.write_uncertain",
            detail=f"TMS {item.action} unconfirmed ({exc.code}); queued background retry",
        )
        await _flag_attention(session, item.conversation_id)
        await session.commit()
        return OutboxResult(
            status="uncertain",
            idempotency_key=item.idempotency_key,
            attempts=item.attempts,
            error=item.last_error,
        )


async def retry_pending_outbox(
    session: AsyncSession,
    tms_client: TMSClient,
    key_lookup: Callable[[str], str | None],
) -> int:
    """Retry pending/uncertain outbox rows whose next_retry_at has arrived."""
    now = utcnow()
    rows = (
        await session.execute(
            select(OutboxItem).where(
                OutboxItem.status.in_(("pending", "uncertain")),
                (OutboxItem.next_retry_at.is_(None)) | (OutboxItem.next_retry_at <= now),
            )
        )
    ).scalars().all()
    retried = 0
    for item in rows:
        api_key = key_lookup(item.tenant)
        if not api_key:
            continue
        retried += 1
        res = await _attempt_outbox_item(session, tms_client, item, api_key)
        if res.status == "succeeded" and item.conversation_id:
            conv = (
                await session.execute(select(Conversation).where(Conversation.id == item.conversation_id))
            ).scalar_one_or_none()
            if conv and conv.state == "writing":
                conv.state = "done"
                conv.outcome = "rto" if item.action == "rto" else item.action
                conv.resolved_at = conv.resolved_at or utcnow()
                conv.needs_attention = False
                await session.commit()
    return retried

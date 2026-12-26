"""Protected Ops Console routes: queue filtering, detail inspection, human takeover, and metrics."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.flow import human_release, human_send_reply, human_takeover
from app.api_schemas import HumanReplyRequest, TakeoverRequest
from app.config import get_settings
from app.db import Conversation, Event, Message, OutboxItem, Shipment, utcnow
from app.metrics import compute_metrics


def register_console_routes(
    app: FastAPI,
    get_session: Any,
    require_console_auth: Any,
    static_dir: Path,
) -> None:
    """Attach the Ops Console UI page, login endpoint, and protected management APIs."""

    @app.get("/console")
    async def console_page() -> FileResponse:
        return FileResponse(static_dir / "console.html")

    @app.post("/api/console/login")
    async def console_login(body: dict[str, str]) -> JSONResponse:
        expected = get_settings().console_password
        if body.get("password") != expected:
            raise HTTPException(status_code=401, detail="Wrong password")
        resp = JSONResponse({"ok": True})
        resp.set_cookie("console_auth", expected, httponly=True, samesite="lax")
        return resp

    @app.get("/api/conversations", dependencies=[Depends(require_console_auth)])
    async def list_conversations(
        brand: str | None = Query(default=None),
        reason: str | None = Query(default=None),
        state: str | None = Query(default=None),
        needs_attention: bool | None = Query(default=None),
        search: str | None = Query(default=None),
        limit: int = Query(default=200, ge=1, le=500),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        stmt = (
            select(Conversation, Shipment)
            .join(
                Shipment,
                (Conversation.tenant == Shipment.tenant) & (Conversation.ndr_id == Shipment.ndr_id),
            )
            .order_by(Conversation.updated_at.desc())
        )
        if brand:
            stmt = stmt.where(Shipment.brand == brand)
        if reason:
            stmt = stmt.where(Shipment.reason_code == reason)
        if state:
            stmt = stmt.where(Conversation.state == state)
        if needs_attention is not None:
            stmt = stmt.where(Conversation.needs_attention == needs_attention)
        if search:
            stmt = stmt.where(Conversation.awb.ilike(f"%{search.strip()}%"))

        rows = (await session.execute(stmt.limit(limit))).all()
        now = utcnow()
        items = []
        for conv, ship in rows:
            created = conv.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=now.tzinfo)
            age_min = max(0, int((now - created).total_seconds() // 60))
            items.append(
                {
                    "id": conv.id,
                    "awb": conv.awb,
                    "ndr_id": conv.ndr_id,
                    "brand": ship.brand,
                    "reason_code": ship.reason_code,
                    "language": conv.language,
                    "state": conv.state,
                    "outcome": conv.outcome,
                    "needs_attention": conv.needs_attention,
                    "human_owner": conv.human_owner,
                    "masked_phone": ship.masked_phone,
                    "city": ship.city,
                    "age_minutes": age_min,
                    "chat_url": f"/chat/{conv.chat_token}",
                    "updated_at": conv.updated_at.isoformat(),
                }
            )
        return {"items": items, "count": len(items)}

    @app.get("/api/conversations/{conversation_id}", dependencies=[Depends(require_console_auth)])
    async def get_conversation_detail(
        conversation_id: str,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        conv = (
            await session.execute(select(Conversation).where(Conversation.id == conversation_id))
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        ship = (
            await session.execute(
                select(Shipment).where(Shipment.tenant == conv.tenant, Shipment.ndr_id == conv.ndr_id)
            )
        ).scalar_one()
        msgs = (
            await session.execute(
                select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.asc())
            )
        ).scalars().all()
        timeline = (
            await session.execute(
                select(Event)
                .where(Event.tenant == conv.tenant, Event.awb == conv.awb)
                .order_by(Event.id.asc())
            )
        ).scalars().all()
        outbox_rows = (
            await session.execute(
                select(OutboxItem)
                .where(OutboxItem.tenant == conv.tenant, OutboxItem.awb == conv.awb)
                .order_by(OutboxItem.id.asc())
            )
        ).scalars().all()
        return {
            "conversation": {
                "id": conv.id,
                "awb": conv.awb,
                "ndr_id": conv.ndr_id,
                "state": conv.state,
                "language": conv.language,
                "outcome": conv.outcome,
                "proposal": conv.proposal,
                "needs_attention": conv.needs_attention,
                "human_owner": conv.human_owner,
                "chat_url": f"/chat/{conv.chat_token}",
                "created_at": conv.created_at.isoformat(),
                "resolved_at": conv.resolved_at.isoformat() if conv.resolved_at else None,
            },
            "shipment": {
                "brand": ship.brand,
                "reason_code": ship.reason_code,
                "courier_remark": ship.courier_remark,
                "attempt_no": ship.attempt_no,
                "payment_mode": ship.payment_mode,
                "cod_amount": ship.cod_amount,
                "masked_phone": ship.masked_phone,
                "city": ship.city,
                "pincode": ship.pincode,
                "items_summary": ship.items_summary,
                "attempted_at": ship.attempted_at.isoformat(),
            },
            "messages": [
                {
                    "id": m.id,
                    "sender": m.sender,
                    "text": m.masked_text if m.sender == "customer" else m.text,
                    "warning": m.warning,
                    "at": m.at.isoformat(),
                }
                for m in msgs
            ],
            "timeline": [
                {"id": e.id, "type": e.type, "detail": e.detail, "at": e.at.isoformat()}
                for e in timeline
            ],
            "outbox": [
                {
                    "idempotency_key": o.idempotency_key,
                    "action": o.action,
                    "status": o.status,
                    "attempts": o.attempts,
                    "last_error": o.last_error,
                }
                for o in outbox_rows
            ],
        }

    @app.post("/api/conversations/{conversation_id}/takeover", dependencies=[Depends(require_console_auth)])
    async def api_takeover(
        conversation_id: str,
        body: TakeoverRequest,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        conv = (
            await session.execute(select(Conversation).where(Conversation.id == conversation_id))
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        updated = await human_takeover(session, conversation_id, owner=body.owner)
        return {"ok": True, "state": updated.state, "human_owner": updated.human_owner}

    @app.post("/api/conversations/{conversation_id}/reply", dependencies=[Depends(require_console_auth)])
    async def api_human_reply(
        conversation_id: str,
        body: HumanReplyRequest,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        conv = (
            await session.execute(select(Conversation).where(Conversation.id == conversation_id))
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        try:
            msg = await human_send_reply(session, conversation_id, body.text, owner=body.owner)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return {"ok": True, "message_id": msg.id, "warning": msg.warning}

    @app.post("/api/conversations/{conversation_id}/release", dependencies=[Depends(require_console_auth)])
    async def api_release(
        conversation_id: str,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        conv = (
            await session.execute(select(Conversation).where(Conversation.id == conversation_id))
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        updated = await human_release(session, conversation_id)
        return {"ok": True, "state": updated.state}

    @app.get("/api/metrics", dependencies=[Depends(require_console_auth)])
    async def get_metrics(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        return await compute_metrics(session)

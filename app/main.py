"""FastAPI application: customer chat, ops console, TMS webhook/polling, background jobs, and eval hooks."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import statistics
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.agent.flow import (
    handle_customer_message,
    human_release,
    human_send_reply,
    human_takeover,
    open_conversation_for_ndr,
    process_due_reminders_and_handoffs,
)
from app.config import get_settings
from app.db import (
    Conversation,
    Event,
    LlmUsage,
    Message,
    OutboxItem,
    Shipment,
    build_engine,
    build_session_factory,
    init_db,
    utcnow,
)
from app.pii import decrypt_secret, encrypt_secret, install_log_masking_filter
from app.tms import TMSClient, TMSClientError, retry_pending_outbox

STATIC_DIR = Path(__file__).resolve().parent / "static"
logger = logging.getLogger("dellivery.app")


class EvalOpenRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str


class TakeoverRequest(BaseModel):
    owner: str = "ops"


class HumanReplyRequest(BaseModel):
    text: str
    owner: str = "ops"


def _tenant_for_key(api_key: str) -> str:
    settings = get_settings()
    if settings.tms_api_key and api_key == settings.tms_api_key:
        return settings.tms_tenant_id
    return f"t_{hashlib.sha256(api_key.encode('utf-8')).hexdigest()[:12]}"


def create_app(
    *,
    database_url: str | None = None,
    tms_client: TMSClient | None = None,
    start_background_loop: bool = True,
) -> FastAPI:
    install_log_masking_filter()

    async def _ensure_ready(app: FastAPI) -> None:
        if getattr(app.state, "initialized", False):
            return
        lock: asyncio.Lock = app.state.init_lock
        async with lock:
            if getattr(app.state, "initialized", False):
                return
            settings = get_settings()
            db_url = database_url or settings.database_url
            engine: AsyncEngine = build_engine(db_url)
            await init_db(engine)
            session_factory: async_sessionmaker[AsyncSession] = build_session_factory(engine)
            client = tms_client or TMSClient(base_url=settings.tms_base_url)
            app.state.engine = engine
            app.state.session_factory = session_factory
            app.state.tms_client = client
            app.state.owns_tms_client = tms_client is None
            if settings.tms_api_key:
                app.state.tenant_keys[settings.tms_tenant_id] = settings.tms_api_key
            app.state.initialized = True

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await _ensure_ready(app)
        bg_task: asyncio.Task[None] | None = None
        if start_background_loop and not os.getenv("VERCEL"):
            bg_task = asyncio.create_task(_background_worker(app))

        try:
            yield
        finally:
            if bg_task is not None:
                bg_task.cancel()
                with suppress(asyncio.CancelledError):
                    await bg_task
            if getattr(app.state, "owns_tms_client", False) and getattr(app.state, "tms_client", None):
                await app.state.tms_client.aclose()
            if getattr(app.state, "engine", None):
                await app.state.engine.dispose()
            app.state.initialized = False

    app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
    app.state.initialized = False
    app.state.init_lock = asyncio.Lock()
    app.state.tenant_keys = {}
    app.state.conv_keys = {}
    app.state.ref_now = None
    app.state.llm_fn = None

    async def get_session(request: Request):
        await _ensure_ready(request.app)
        sf: async_sessionmaker[AsyncSession] = request.app.state.session_factory
        async with sf() as session:
            yield session

    def require_console_auth(
        request: Request,
        x_console_password: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ) -> None:
        expected = get_settings().console_password
        if x_console_password and x_console_password == expected:
            return
        if authorization:
            if authorization.startswith("Bearer ") and authorization.split(" ", 1)[1].strip() == expected:
                return
            if authorization.startswith("Basic "):
                try:
                    raw = base64.b64decode(authorization.split(" ", 1)[1].strip()).decode("utf-8")
                    _, pw = raw.split(":", 1)
                    if pw == expected:
                        return
                except Exception:
                    pass
        cookie_pw = request.cookies.get("console_auth")
        if cookie_pw and cookie_pw == expected:
            return
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing console password",
            headers={"WWW-Authenticate": 'Basic realm="Dellivery Ops Console"'},
        )

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse(
            "<html><body style='font-family:system-ui;max-width:680px;margin:40px auto;padding:16px'>"
            "<h1>Dellivery NDR Rescue</h1>"
            "<p>Automated WhatsApp-style NDR recovery agent &amp; ops desk.</p>"
            "<ul><li><a href='/console'>Ops Console</a></li>"
            "<li><a href='/health'>Health Check</a></li></ul>"
            "</body></html>"
        )

    # ------------------------------------------------------------------
    # Eval hooks (strictly gated by EVAL_HOOKS=1)
    # ------------------------------------------------------------------
    @app.post("/api/eval/conversations")
    async def eval_open_conversation(
        body: EvalOpenRequest,
        request: Request,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        if not get_settings().eval_hooks:
            raise HTTPException(status_code=404, detail="Eval hooks disabled")

        api_key = body.tms_api_key
        tenant = _tenant_for_key(api_key)
        request.app.state.tenant_keys[tenant] = api_key
        tms: TMSClient = request.app.state.tms_client

        try:
            ndr = await tms.get_ndr_by_awb(api_key, body.awb)
        except TMSClientError as exc:
            raise HTTPException(status_code=502 if exc.retryable else exc.status_code, detail=exc.message)

        if not ndr:
            raise HTTPException(status_code=404, detail=f"NDR not found for AWB {body.awb}")

        conv, opening_msgs = await open_conversation_for_ndr(
            session,
            ndr,
            tenant=tenant,
            ref_now=request.app.state.ref_now,
        )
        conv.encrypted_tms_key = encrypt_secret(api_key)
        await session.commit()
        request.app.state.conv_keys[conv.id] = api_key
        return {
            "conversation_id": conv.id,
            "messages": [{"text": m} for m in opening_msgs],
        }

    @app.post("/api/eval/conversations/{conversation_id}/messages")
    async def eval_post_message(
        conversation_id: str,
        body: MessageRequest,
        request: Request,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        if not get_settings().eval_hooks:
            raise HTTPException(status_code=404, detail="Eval hooks disabled")

        conv = (
            await session.execute(select(Conversation).where(Conversation.id == conversation_id))
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

        api_key = (
            request.app.state.conv_keys.get(conversation_id)
            or decrypt_secret(conv.encrypted_tms_key)
            or request.app.state.tenant_keys.get(conv.tenant)
            or get_settings().tms_api_key
        )
        if not api_key:
            raise HTTPException(status_code=400, detail="Missing TMS API key for conversation")

        replies = await handle_customer_message(
            session,
            request.app.state.tms_client,
            conversation_id,
            body.text,
            api_key=api_key,
            ref_now=request.app.state.ref_now,
            llm_fn=request.app.state.llm_fn,
        )
        return {"messages": [{"text": m} for m in replies]}

    # ------------------------------------------------------------------
    # Customer WhatsApp-style Web Chat (/chat/{token})
    # ------------------------------------------------------------------
    @app.get("/chat/{token}")
    async def chat_page(token: str) -> FileResponse:
        return FileResponse(STATIC_DIR / "chat.html")

    @app.get("/api/chat/{token}")
    async def get_chat_state(token: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
        conv = (
            await session.execute(select(Conversation).where(Conversation.chat_token == token))
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Invalid chat link")
        ship = (
            await session.execute(
                select(Shipment).where(Shipment.tenant == conv.tenant, Shipment.ndr_id == conv.ndr_id)
            )
        ).scalar_one_or_none()
        msgs = (
            await session.execute(
                select(Message).where(Message.conversation_id == conv.id).order_by(Message.id.asc())
            )
        ).scalars().all()
        return {
            "conversation_id": conv.id,
            "awb": conv.awb,
            "brand": ship.brand if ship else "Dellivery",
            "reason_code": ship.reason_code if ship else "",
            "cod_amount": ship.cod_amount if ship else 0,
            "state": conv.state,
            "language": conv.language,
            "outcome": conv.outcome,
            "messages": [
                {"id": m.id, "sender": m.sender, "text": m.text, "at": m.at.isoformat()}
                for m in msgs
            ],
        }

    @app.post("/api/chat/{token}/messages")
    async def post_chat_message(
        token: str,
        body: MessageRequest,
        request: Request,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        conv = (
            await session.execute(select(Conversation).where(Conversation.chat_token == token))
        ).scalar_one_or_none()
        if conv is None:
            raise HTTPException(status_code=404, detail="Invalid chat link")

        api_key = (
            request.app.state.conv_keys.get(conv.id)
            or decrypt_secret(conv.encrypted_tms_key)
            or request.app.state.tenant_keys.get(conv.tenant)
            or get_settings().tms_api_key
            or "test-key"
        )
        replies = await handle_customer_message(
            session,
            request.app.state.tms_client,
            conv.id,
            body.text,
            api_key=api_key,
            ref_now=request.app.state.ref_now,
            llm_fn=request.app.state.llm_fn,
        )
        return {"replies": [{"text": m} for m in replies]}

    # ------------------------------------------------------------------
    # TMS Webhook ingestion
    # ------------------------------------------------------------------
    @app.post("/webhooks/tms")
    async def tms_webhook(
        payload: dict[str, Any],
        request: Request,
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        settings = get_settings()
        ndr = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        if not ndr.get("awb"):
            raise HTTPException(status_code=400, detail="Missing AWB in webhook payload")
        tenant = settings.tms_tenant_id
        conv, msgs = await open_conversation_for_ndr(
            session,
            ndr,
            tenant=tenant,
            ref_now=request.app.state.ref_now,
        )
        return {"ok": True, "conversation_id": conv.id, "opened_messages": len(msgs)}

    # ------------------------------------------------------------------
    # Ops Console UI & Protected APIs
    # ------------------------------------------------------------------
    @app.get("/console")
    async def console_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "console.html")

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

    return app


async def _background_worker(app: FastAPI) -> None:
    """Periodic loop: poll open NDRs, send due reminders/handoffs, and retry uncertain outbox writes."""
    last_poll = 0.0
    while True:
        settings = get_settings()
        try:
            sf: async_sessionmaker[AsyncSession] = app.state.session_factory
            tms: TMSClient = app.state.tms_client
            now_mono = asyncio.get_running_loop().time()

            # 1. Poll open NDRs when configured
            if settings.enable_polling and settings.tms_api_key and (now_mono - last_poll >= settings.poll_interval_seconds):
                last_poll = now_mono
                try:
                    ndrs = await tms.list_all_open_ndrs(settings.tms_api_key, per_page=50)
                    async with sf() as session:
                        for ndr in ndrs:
                            await open_conversation_for_ndr(
                                session,
                                ndr,
                                tenant=settings.tms_tenant_id,
                                ref_now=app.state.ref_now,
                            )
                except Exception as exc:
                    logger.warning("Polling sweep failed: %s", type(exc).__name__)

            # 2. Reminders & handoffs
            async with sf() as session:
                await process_due_reminders_and_handoffs(session)

            # 3. Retry pending / uncertain outbox writes
            async with sf() as session:
                await retry_pending_outbox(
                    session,
                    tms,
                    lambda tenant: app.state.tenant_keys.get(tenant) or settings.tms_api_key or None,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Background loop tick error: %s", type(exc).__name__)

        await asyncio.sleep(min(settings.outbox_retry_seconds, 5))


app = create_app()

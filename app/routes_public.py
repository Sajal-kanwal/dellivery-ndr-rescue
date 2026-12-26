"""Public, customer chat, TMS webhook, and eval-hook routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.flow import handle_customer_message, open_conversation_for_ndr
from app.api_schemas import EvalOpenRequest, MessageRequest, _tenant_for_key
from app.config import get_settings
from app.db import Conversation, Message, Shipment
from app.pii import decrypt_secret, encrypt_secret
from app.tms import TMSClient, TMSClientError

STATIC_ASSETS = {
    "console.css": "text/css; charset=utf-8",
    "console.js": "application/javascript; charset=utf-8",
}


def register_public_routes(app: FastAPI, get_session: Any, static_dir: Path) -> None:
    """Attach health, landing, static assets, eval hooks, chat UI, and webhook routes."""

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

    @app.get("/static/{asset_name}")
    async def static_asset(asset_name: str) -> FileResponse:
        media_type = STATIC_ASSETS.get(asset_name)
        if not media_type:
            raise HTTPException(status_code=404, detail="Static asset not found")
        return FileResponse(static_dir / asset_name, media_type=media_type)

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
        return FileResponse(static_dir / "chat.html")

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

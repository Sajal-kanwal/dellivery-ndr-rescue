"""FastAPI application: customer chat, ops console, TMS webhook/polling, background jobs, and eval hooks."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.agent.flow import open_conversation_for_ndr, process_due_reminders_and_handoffs
from app.api_schemas import (  # noqa: F401
    EvalOpenRequest,
    HumanReplyRequest,
    MessageRequest,
    TakeoverRequest,
    _tenant_for_key,
)
from app.config import get_settings
from app.db import build_engine, build_session_factory, init_db
from app.pii import install_log_masking_filter
from app.routes_console import register_console_routes
from app.routes_public import register_public_routes
from app.tms import TMSClient, retry_pending_outbox

STATIC_DIR = Path(__file__).resolve().parent / "static"
logger = logging.getLogger("dellivery.app")


def create_app(
    *,
    database_url: str | None = None,
    tms_client: TMSClient | None = None,
    start_background_loop: bool = True,
) -> FastAPI:
    """Create and configure the FastAPI application instance."""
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

    from app.routes_demo import register_demo_routes

    register_demo_routes(app, get_session, require_console_auth)
    register_public_routes(app, get_session, STATIC_DIR)
    register_console_routes(app, get_session, require_console_auth, STATIC_DIR)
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

            async with sf() as session:
                await process_due_reminders_and_handoffs(session)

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

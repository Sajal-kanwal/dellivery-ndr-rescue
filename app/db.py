"""Async SQLAlchemy engine normalization, session helpers, and model re-exports."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db_models import (
    Base,
    Conversation,
    Event,
    LlmUsage,
    Message,
    OptOut,
    OutboxItem,
    Shipment,
    utcnow,
)

__all__ = [
    "Base",
    "Conversation",
    "Event",
    "LlmUsage",
    "Message",
    "OptOut",
    "OutboxItem",
    "Shipment",
    "build_engine",
    "build_session_factory",
    "init_db",
    "normalize_database_url",
    "utcnow",
]


def normalize_database_url(url: str) -> str:
    u = url.strip()
    if u.startswith("postgres://"):
        u = "postgresql+asyncpg://" + u[len("postgres://"):]
    elif u.startswith("postgresql://") and "+asyncpg" not in u:
        u = "postgresql+asyncpg://" + u[len("postgresql://"):]
    elif u.startswith("sqlite:///") and "+aiosqlite" not in u:
        return "sqlite+aiosqlite:///" + u[len("sqlite:///"):]

    if u.startswith("postgresql+asyncpg://"):
        parsed = urlparse(u)
        if parsed.query:
            # asyncpg rejects psycopg-style query parameters such as sslmode or pgbouncer
            filtered = [
                (k, v)
                for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                if k.lower() not in {"sslmode", "pgbouncer", "channel_binding"}
            ]
            u = urlunparse(parsed._replace(query=urlencode(filtered)))
    return u


def build_engine(database_url: str) -> AsyncEngine:
    norm = normalize_database_url(database_url)
    kwargs: dict[str, Any] = {"future": True}
    if norm.startswith("sqlite+aiosqlite://"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        connect_args: dict[str, Any] = {}
        if "pooler.supabase.com" in norm or os.getenv("VERCEL"):
            # Disabling statement cache ensures compatibility with Supavisor transaction pooling (port 6543)
            connect_args["statement_cache_size"] = 0
        if "supabase." in norm or "sslmode=require" in database_url.lower():
            connect_args["ssl"] = "require"
        if connect_args:
            kwargs["connect_args"] = connect_args
        if os.getenv("VERCEL"):
            kwargs["poolclass"] = NullPool
    return create_async_engine(norm, **kwargs)


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

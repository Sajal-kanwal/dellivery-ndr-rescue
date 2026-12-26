"""Shared API request schemas and tenant helpers."""

from __future__ import annotations

import hashlib

from pydantic import BaseModel

from app.config import get_settings


class EvalOpenRequest(BaseModel):
    """Payload for starting a conversation from an eval harness AWB."""

    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    """Customer or eval message payload."""

    text: str


class TakeoverRequest(BaseModel):
    """Human ops takeover owner payload."""

    owner: str = "ops"


class HumanReplyRequest(BaseModel):
    """Human ops outbound reply payload."""

    text: str
    owner: str = "ops"


def _tenant_for_key(api_key: str) -> str:
    """Derive a stable tenant identifier from a TMS API key."""
    settings = get_settings()
    if settings.tms_api_key and api_key == settings.tms_api_key:
        return settings.tms_tenant_id
    return f"t_{hashlib.sha256(api_key.encode('utf-8')).hexdigest()[:12]}"

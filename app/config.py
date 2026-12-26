"""Application configuration and per-brand policy loader."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import load_dotenv

    load_dotenv(override=False)
except ImportError:
    pass


DEFAULT_BRANDS_YAML = Path(__file__).resolve().parent / "config" / "brands.yaml"


@dataclass(frozen=True)
class Settings:
    database_url: str
    tms_base_url: str
    tms_api_key: str
    tms_tenant_id: str
    eval_hooks: bool
    console_password: str
    pii_salt: str
    enable_polling: bool
    poll_interval_seconds: int
    reminder_delay_seconds: int
    handoff_delay_seconds: int
    outbox_retry_seconds: int
    llm_provider: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_input_cost_per_1m_inr: float
    llm_output_cost_per_1m_inr: float
    messaging_cost_per_msg_inr: float
    hosting_cost_per_rescue_inr: float
    ops_contact: str
    brands_config_path: Path


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def get_settings() -> Settings:
    tms_key = os.getenv("TMS_API_KEY", "").strip()
    llm_key = (
        os.getenv("LLM_API_KEY", "").strip()
        or os.getenv("OPENAI_API_KEY", "").strip()
        or os.getenv("GEMINI_API_KEY", "").strip()
    )
    provider = os.getenv("LLM_PROVIDER", "").strip().lower()
    if not provider:
        if os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY"):
            provider = "openai"
        elif os.getenv("GEMINI_API_KEY"):
            provider = "gemini"
        else:
            provider = "none"

    default_db = "sqlite+aiosqlite:////tmp/dellivery_ndr.db" if os.getenv("VERCEL") else "sqlite+aiosqlite:///./dellivery_ndr.db"
    default_model = "gemini-2.0-flash" if provider == "gemini" else "gpt-4o-mini"
    return Settings(
        database_url=os.getenv("DATABASE_URL", default_db).strip(),
        tms_base_url=os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").strip().rstrip("/"),
        tms_api_key=tms_key,
        tms_tenant_id=os.getenv("TMS_TENANT_ID", "default").strip() or "default",
        eval_hooks=_env_bool("EVAL_HOOKS", default=False),
        console_password=os.getenv("CONSOLE_PASSWORD", "dellivery-ops-dev").strip(),
        pii_salt=os.getenv("PII_SALT", "dev-only-pii-salt-change-me").strip(),
        enable_polling=_env_bool("ENABLE_POLLING", default=bool(tms_key)),
        poll_interval_seconds=max(5, int(os.getenv("POLL_INTERVAL_SECONDS", "60"))),
        reminder_delay_seconds=max(1, int(os.getenv("REMINDER_DELAY_SECONDS", "1800"))),
        handoff_delay_seconds=max(1, int(os.getenv("HANDOFF_DELAY_SECONDS", "3600"))),
        outbox_retry_seconds=max(2, int(os.getenv("OUTBOX_RETRY_SECONDS", "15"))),
        llm_provider=provider,
        llm_api_key=llm_key,
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/"),
        llm_model=os.getenv("LLM_MODEL", default_model).strip(),
        llm_input_cost_per_1m_inr=float(os.getenv("LLM_INPUT_COST_PER_1M_INR", "12.75")),
        llm_output_cost_per_1m_inr=float(os.getenv("LLM_OUTPUT_COST_PER_1M_INR", "51.00")),
        messaging_cost_per_msg_inr=float(os.getenv("MESSAGING_COST_PER_MSG_INR", "0.25")),
        hosting_cost_per_rescue_inr=float(os.getenv("HOSTING_COST_PER_RESCUE_INR", "0.0")),
        ops_contact=os.getenv("OPS_CONTACT", "support@dellivery.in / 1800-200-3355").strip(),
        brands_config_path=Path(os.getenv("BRANDS_CONFIG_PATH", str(DEFAULT_BRANDS_YAML))),
    )


@dataclass(frozen=True)
class BrandPolicy:
    brand: str
    tone: str = "polite"
    languages: tuple[str, ...] = ("en", "hi", "hinglish", "ta")
    actions: tuple[str, ...] = ("reattempt", "address", "prepaid", "rto")
    ops_contact: str = "support@dellivery.in / 1800-200-3355"
    extra: dict[str, Any] = field(default_factory=dict)

    def allows_action(self, action: str) -> bool:
        return action in self.actions

    def allows_language(self, lang: str) -> bool:
        return lang in self.languages


@lru_cache(maxsize=8)
def _load_brands_raw(path_str: str) -> dict[str, Any]:
    path = Path(path_str)
    if not path.exists():
        return {"default": {}, "brands": {}}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    return data


def clear_brand_cache() -> None:
    _load_brands_raw.cache_clear()


def get_brand_policy(brand: str | None, config_path: Path | None = None) -> BrandPolicy:
    cfg_path = config_path or get_settings().brands_config_path
    raw = _load_brands_raw(str(cfg_path))
    defaults = raw.get("default") or {}
    brands = raw.get("brands") or {}
    override = {}
    if brand:
        if brand in brands:
            override = brands[brand] or {}
        else:
            # Case-insensitive fallback lookup
            lower = brand.lower()
            for k, v in brands.items():
                if str(k).lower() == lower:
                    override = v or {}
                    break

    merged = {**defaults, **override}
    return BrandPolicy(
        brand=brand or "default",
        tone=str(merged.get("tone", "polite")),
        languages=tuple(merged.get("languages", ["en", "hi", "hinglish", "ta"])),
        actions=tuple(merged.get("actions", ["reattempt", "address", "prepaid", "rto"])),
        ops_contact=str(merged.get("ops_contact", get_settings().ops_contact)),
    )

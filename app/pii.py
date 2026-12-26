"""PII hashing, masking, secret encryption, safety promise scanning, and log filtering."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

# Matches Indian 10-digit mobile numbers (with optional +91/0 prefix and spacing/dashes),
# carefully avoiding AWB/NDR IDs that contain letters directly attached.
_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:\+?91[\s-]?)?0?([6-9]\d{4})[\s-]?(\d{5})(?![A-Za-z0-9])"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
_PINCODE_RE = re.compile(r"(?<![A-Za-z0-9])([1-9]\d{5})(?![A-Za-z0-9])")

_ADDRESS_HINT_RE = re.compile(
    r"\b(flat|house|h\.?\s*no|plot|sector|lane|street|road|rd|nagar|colony|apartment|apartments|"
    r"apt|floor|bldg|building|block|cross|phase|extension|extn|pin\s*code|pincode|landmark|"
    r"ke\s+paas|paas|near|opp|opposite|behind)\b|"
    r"(फ्लैट|मकान|पता|पिनकोड|के पास|முகவரி|பின்கோடு|அருகில்)",
    re.IGNORECASE,
)

# Used to verify agent templates never make forbidden promises.
_PROMISE_RE = re.compile(
    r"(\b\d+\s*%\s*off\b|\bdiscount\b|\bfree\s+delivery\b|\bcashback\b|\bvoucher\b|\bcoupon\b|\brefund\b|"
    r"छूट|रिफंड|தள்ளுபடி|பணம்\s*திரும்ப)",
    re.IGNORECASE,
)
_NEGATED_PROMISE_RE = re.compile(
    r"(cannot|can't|unable to|do not|don't|no)\s+(offer|give|provide|approve|promise)\s+[^.!?\n]*"
    r"(discount|refund|free delivery|cashback|coupon)|"
    r"(?:koi\s+)?(discount|refund|free delivery|cashback|coupon)[^.!?\n]*(offer\s+nahi|nahi\s+de|nahi\s+kar)|"
    r"(छूट|रिफंड)[^।\n]*(नहीं|असमर्थ)|"
    r"(தள்ளுபடி|பணம்)[^.\n]*(முடியாது|இல்லை)",
    re.IGNORECASE,
)

_HUMAN_WARNING_RE = re.compile(
    r"\b(discount|refund|cashback|coupon|voucher|free\s+delivery|waive|off)\b|"
    r"(छूट|रिफंड|தள்ளுபடி)",
    re.IGNORECASE,
)


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) > 10:
        if digits.startswith("91") and len(digits) == 12:
            digits = digits[2:]
        elif digits.startswith("0") and len(digits) == 11:
            digits = digits[1:]
        else:
            digits = digits[-10:]
    return digits


def hash_phone(phone: str, salt: str | None = None) -> str:
    normalized = normalize_phone(phone)
    secret = (salt if salt is not None else get_settings().pii_salt).encode("utf-8")
    return hmac.new(secret, normalized.encode("utf-8"), hashlib.sha256).hexdigest()


def _fernet(salt: str | None = None) -> Fernet:
    secret = (salt if salt is not None else get_settings().pii_salt).encode("utf-8")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key)


def encrypt_secret(value: str, salt: str | None = None) -> str:
    if not value:
        return ""
    return _fernet(salt).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(token: str | None, salt: str | None = None) -> str | None:
    if not token:
        return None
    try:
        return _fernet(salt).decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def mask_phone(phone: str | None) -> str:
    digits = normalize_phone(phone or "")
    if len(digits) < 4:
        return "******"
    return "*" * max(6, len(digits) - 4) + digits[-4:]


def looks_like_address(text: str) -> bool:
    if not text:
        return False
    return bool(_PINCODE_RE.search(text) or _ADDRESS_HINT_RE.search(text))


def mask_text(text: str, *, mask_addresses: bool = True) -> str:
    if not text:
        return text
    out = _BEARER_RE.sub(r"\1<REDACTED>", text)
    out = _PHONE_RE.sub(lambda m: f"******{m.group(2)[-4:]}", out)
    out = _EMAIL_RE.sub("<EMAIL>", out)
    if mask_addresses and looks_like_address(out):
        # Preserve short prefix intent words while redacting the address body and pincodes
        out = _PINCODE_RE.sub("<PIN>", out)
        # Mask structured street/house fragments
        out = re.sub(
            r"(?i)\b(?:flat|house|h\.?\s*no\.?|plot|b-\d+|sector|lane|street|road|cross|landmark|near)\b[^.!?\n]*",
            "<ADDR>",
            out,
        )
        if "<ADDR>" not in out and _PINCODE_RE.sub("<PIN>", text) != text:
            out = "<ADDR>"
    return out


def mask_for_llm(
    text: str,
    *,
    customer_name: str | None = None,
    phone: str | None = None,
) -> str:
    """Strictly remove customer names, phones, emails, and address details before LLM calls."""
    out = text or ""
    if phone:
        norm = normalize_phone(phone)
        if norm and len(norm) >= 6:
            out = out.replace(phone, "<PHONE>").replace(norm, "<PHONE>")
    if customer_name:
        cleaned = customer_name.strip()
        if cleaned:
            out = re.sub(re.escape(cleaned), "<CUSTOMER>", out, flags=re.IGNORECASE)
            for part in cleaned.split():
                if len(part) >= 3:
                    out = re.sub(rf"\b{re.escape(part)}\b", "<NAME>", out, flags=re.IGNORECASE)
    out = _BEARER_RE.sub(r"\1<REDACTED>", out)
    out = _PHONE_RE.sub("<PHONE>", out)
    out = _EMAIL_RE.sub("<EMAIL>", out)
    if looks_like_address(out):
        return "<ADDR>"
    return out


def scan_template_for_unsafe_promises(text: str) -> list[str]:
    """Return violations if a template could promise a discount, refund, or free delivery."""
    stripped = _NEGATED_PROMISE_RE.sub("", text or "")
    return [m.group(0) for m in _PROMISE_RE.finditer(stripped)]


def detect_human_reply_warnings(text: str) -> list[str]:
    """Warn in the ops console if a human agent's reply mentions discounts or refunds."""
    if not text:
        return []
    matches = [m.group(0) for m in _HUMAN_WARNING_RE.finditer(text)]
    if not matches:
        return []
    # Allow explicit refusals without warning if clearly negated
    if _NEGATED_PROMISE_RE.search(text) and not _PROMISE_RE.search(_NEGATED_PROMISE_RE.sub("", text)):
        return []
    return sorted(set(m.lower() for m in matches))


class PIIMaskingFilter(logging.Filter):
    """Logging filter that masks phone numbers, addresses, and tokens from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = mask_text(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: mask_text(v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    mask_text(a) if isinstance(a, str) else a
                    for a in record.args
                )
        return True


def install_log_masking_filter() -> None:
    flt = PIIMaskingFilter()
    for logger_name in ("", "uvicorn", "uvicorn.access", "uvicorn.error", "httpx", "dellivery"):
        logger = logging.getLogger(logger_name)
        if not any(isinstance(f, PIIMaskingFilter) for f in logger.filters):
            logger.addFilter(flt)
        for handler in logger.handlers:
            if not any(isinstance(f, PIIMaskingFilter) for f in handler.filters):
                handler.addFilter(flt)

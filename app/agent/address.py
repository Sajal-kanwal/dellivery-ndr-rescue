"""Local address parser for ADDRESS_ISSUE flows. Addresses are parsed locally and never sent to an LLM."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_VALID_PIN_RE = re.compile(r"(?<![A-Za-z0-9])([1-9]\d{5})(?![A-Za-z0-9])")
_BAD_PIN_CONTEXT_RE = re.compile(
    r"(?:pin\s*code|pincode|pin|पिनकोड|पिन|பின்கோடு)\s*(?:is|hai|:|-|=)?\s*(\d{3,8})\b",
    re.IGNORECASE,
)
_BARE_BAD_PIN_RE = re.compile(r"(?<![A-Za-z0-9])(\d{4,5}|\d{7,8})(?![A-Za-z0-9])")

_PREAMBLE_RE = re.compile(
    r"^\s*(?:"
    r"the\s+address\s+is\s+wrong\.?\s*(?:it\s+is\s*)?|"
    r"my\s+(?:correct|new)?\s*address\s*(?:is|:)\s*|"
    r"house\s+no\.?\s+is\s+missing\.?\s*(?:full\s+address\s*:?\s*)?|"
    r"address\s+galat\s+hai\.?\s*|"
    r"ghar\s+ka\s+number\s+missing\s+tha\.?\s*|"
    r"mera\s+pata\s*(?:hai|:)?\s*|"
    r"full\s+address\s*:?\s*|"
    r"पता\s+गलत\s+है[।.]?\s*|"
    r"घर\s+का\s+नंबर\s+नहीं\s+था[।.]?\s*|"
    r"முகவரி\s+தவறு[.]?\s*|"
    r"வீட்டு\s+எண்\s+இல்லை[.]?\s*"
    r")+",
    re.IGNORECASE,
)

# Landmark patterns in English, Hinglish, Hindi, and Tamil
_LANDMARK_KEYWORD_RE = re.compile(
    r"(?:,|\s|^)(?:landmark|near|opp(?:osite)?|behind|beside|next\s+to)\s+(.+?)(?=,|\s+(?:pin\s*code|pincode|pin|पिनकोड|பின்கோடு|[1-9]\d{4,6})\b|$)",
    re.IGNORECASE,
)
_POSTPOSITION_LANDMARK_RE = re.compile(
    r",\s*([^,]+?)\s+(?:ke\s+paas|k\s+paas|के\s*पास|அருகில்|பக்கத்தில்)(?=\s|,|$)",
    re.IGNORECASE,
)

_PIN_TAIL_RE = re.compile(
    r"(?:,|\s)*(?:pin\s*code|pincode|pin|पिनकोड|पिन|பின்கோடு)?\s*(?:is|hai|:|-|=)?\s*\b\d{4,8}\b\s*(?:hai|है)?[.!\s]*$",
    re.IGNORECASE,
)

_NO_LANDMARK_RE = re.compile(
    r"^\s*(?:no\s+landmark|none|na|n/a|nahi\s+hai|koi\s+nahi|नहीं\s+है|இல்லை)\s*[.!\s]*$",
    re.IGNORECASE,
)


@dataclass
class ParsedAddressResult:
    line1: str | None = None
    landmark: str | None = None
    pincode: str | None = None
    invalid_pincode: str | None = None
    missing_fields: tuple[str, ...] = ()

    @property
    def is_complete(self) -> bool:
        return bool(self.line1 and self.pincode and not self.invalid_pincode and not self.missing_fields)


def _clean_part(val: str | None) -> str | None:
    if not val:
        return None
    cleaned = re.sub(r"\s+", " ", val).strip(" ,.;:-।")
    return cleaned or None


def _looks_like_pincode_correction_only(text: str) -> bool:
    stripped = re.sub(
        r"(?i)\b(?:sorry|maaf\s+kijiye|actually|it\s+is|hai|pin\s*code|pincode|pin)\b|"
        r"(?:माफ़\s+कीजिए|है|पिनकोड|மன்னிக்கவும்|பின்கோடு|\d+|[,.\s:;-])",
        "",
        text,
    )
    return len(stripped.strip()) == 0


def parse_address_message(
    text: str,
    existing: dict[str, Any] | None = None,
) -> ParsedAddressResult:
    """Extract line1, landmark, and 6-digit Indian pincode locally without any LLM."""
    prev = dict(existing or {})
    line1: str | None = prev.get("line1")
    landmark: str | None = prev.get("landmark")
    pincode: str | None = prev.get("pincode")
    invalid_pincode: str | None = None

    raw = (text or "").strip()

    # 1. Extract pincode (valid 6-digit or invalid length like 5-digit)
    valid_pins = _VALID_PIN_RE.findall(raw)
    bad_ctx_pins = _BAD_PIN_CONTEXT_RE.findall(raw)
    bare_bad_pins = _BARE_BAD_PIN_RE.findall(raw)

    if valid_pins:
        pincode = valid_pins[-1]
    else:
        for cand in bad_ctx_pins + bare_bad_pins:
            if len(cand) != 6 or cand.startswith("0"):
                invalid_pincode = cand
                pincode = None
                break

    # If user replied only with a pincode correction (e.g. "Sorry, 411021 hai")
    if _looks_like_pincode_correction_only(raw):
        missing = _compute_missing(line1, landmark, pincode, prev.get("landmark_optional", False))
        return ParsedAddressResult(
            line1=line1,
            landmark=landmark,
            pincode=pincode,
            invalid_pincode=invalid_pincode,
            missing_fields=missing,
        )

    # Check explicit "no landmark" reply when line1 already collected
    if line1 and _NO_LANDMARK_RE.match(raw):
        landmark = landmark or "None"
        missing = _compute_missing(line1, landmark, pincode, True)
        return ParsedAddressResult(
            line1=line1,
            landmark=landmark,
            pincode=pincode,
            invalid_pincode=invalid_pincode,
            missing_fields=missing,
        )

    # 2. Strip preamble and trailing pincode phrase
    body = _PREAMBLE_RE.sub("", raw).strip()
    body_wo_pin = _PIN_TAIL_RE.sub("", body).strip(" ,.;:-।")
    body_wo_pin = re.sub(
        r"(?:,|\s)*(?:pin\s*code|pincode|pin|पिनकोड|पिन|பின்கோடு)\s*(?:is|hai|:|-|=)?\s*$",
        "",
        body_wo_pin,
        flags=re.IGNORECASE,
    ).strip(" ,.;:-।")

    # 3. Extract landmark
    extracted_landmark: str | None = None
    m_post = _POSTPOSITION_LANDMARK_RE.search(body_wo_pin)
    if m_post:
        extracted_landmark = _clean_part(m_post.group(1))
        body_wo_landmark = (body_wo_pin[: m_post.start()] + body_wo_pin[m_post.end() :]).strip(" ,.;:-।")
    else:
        m_kw = _LANDMARK_KEYWORD_RE.search(body_wo_pin)
        if m_kw:
            extracted_landmark = _clean_part(m_kw.group(1))
            body_wo_landmark = (body_wo_pin[: m_kw.start()] + body_wo_pin[m_kw.end() :]).strip(" ,.;:-।")
        else:
            body_wo_landmark = body_wo_pin

    if extracted_landmark:
        landmark = extracted_landmark

    cleaned_line1 = _clean_part(body_wo_landmark)
    if cleaned_line1 and not _NO_LANDMARK_RE.match(cleaned_line1):
        # Avoid overwriting a good line1 if the turn ONLY gave a landmark (e.g. "near SBI ATM")
        if not (line1 and extracted_landmark and len(cleaned_line1) < 3):
            line1 = cleaned_line1

    missing = _compute_missing(line1, landmark, pincode, prev.get("landmark_optional", False))
    return ParsedAddressResult(
        line1=line1,
        landmark=landmark,
        pincode=pincode,
        invalid_pincode=invalid_pincode,
        missing_fields=missing,
    )


def _compute_missing(
    line1: str | None,
    landmark: str | None,
    pincode: str | None,
    landmark_optional: bool,
) -> tuple[str, ...]:
    missing: list[str] = []
    if not line1:
        missing.append("line1")
    if not landmark and not landmark_optional:
        missing.append("landmark")
    if not pincode:
        missing.append("pincode")
    return tuple(missing)

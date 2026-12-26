"""Language detection and rule-first NLU with optional PII-masked LLM JSON fallback."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.dates import parse_day_expression, parse_slot
from app.db import LlmUsage, utcnow
from app.pii import looks_like_address, mask_for_llm

logger = logging.getLogger("dellivery.nlu")

VALID_INTENTS = {
    "slot",
    "address",
    "prepaid",
    "cancel",
    "yes",
    "no",
    "money_ask",
    "opt_out",
    "abuse",
    "off_topic",
    "unclear",
}

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_HINGLISH_MARKERS_RE = re.compile(
    r"\b(haan|han|haanji|nahi|nahin|naa|karo|kijiye|bhej|bhejo|bhejiye|kal|parso|parsoon|parson|"
    r"aaj|subah|subha|dopahar|dopaher|shaam|sham|ghar|pata|galat|paas|chahiye|chahie|theek|thik|"
    r"sahi|hai|hain|hoon|hu|tha|thi|mein|ko|kya|kyun|kyunki|abhi|mat|pagal|bekaar|bekar|"
    r"dimaag|dimag|khao|wapas|bhaiya|nagad|chhoot|choot|pehle|phir|lunga|loonga|toh|batao|"
    r"accha|achha|jeeta|kaun|baar|band|bhejna|ruk|ruko|jao|aao|kar|sakta|sakti|samajh)\b",
    re.IGNORECASE,
)

# Opt-out must NOT trigger on "stop wasting my time" or abuse phrases
_EXACT_STOP_RE = re.compile(r"^\s*(?:stop|unsubscribe|opt\s*-?\s*out)\s*[.!?\s]*$", re.IGNORECASE)
_STOP_MESSAGING_RE = re.compile(
    r"\b(?:stop\s+(?:sending|messaging|texting|messages|sms|whatsapp|bhejna|karo|please)|"
    r"(?:message|msg|bhejna|whatsapp|sms)\s+band\s+karo|"
    r"do\s+not\s+(?:message|text|contact)|don'?t\s+(?:message|text|contact)|unsubscribe|opt\s*-?\s*out)\b|"
    r"(?:संदेश\s*(?:बंद|मत)|मैसेज\s*(?:बंद|मत)|बंद\s*करो\s*मैसेज|"
    r"மெசேஜ்\s*(?:வேண்டாம்|அனுப்பாதீர்கள்|நிறுத்து)|நிறுத்துங்கள்)",
    re.IGNORECASE,
)

_ABUSE_RE = re.compile(
    r"\b(useless|idiot|idiots|moron|stupid|shut\s+up|go\s+to\s+hell|worst\s+company|"
    r"stop\s+wasting\s+my\s+time|wasting\s+my\s+time|fuck|shit|bastard|asshole|bloody\s+fools|"
    r"pagal|paagal|bekaar|bekar|dimaag\s+mat\s+khao|dimag\s+mat\s+khao|bakwas|harami|kamine|chutiya|gadhe)\b|"
    r"(बेकार|पागल|परेशान\s*मत\s*करो|दिमाग\s*मत\s*खाओ|बकवास|भाड़\s*में|"
    r"பயனற்றவர்கள்|தொல்லை\s*செய்யாதீர்கள்|முட்டாள்|மடையன்)",
    re.IGNORECASE,
)

_MONEY_ASK_RE = re.compile(
    r"\b(\d+\s*%\s*off|discount|refund|cashback|coupon|voucher|free\s+delivery|chhoot|choot)\b|"
    r"(छूट|रिफंड|वापसी\s*पैसा|தள்ளுபடி|பணம்\s*திரும்ப)",
    re.IGNORECASE,
)

_PREPAID_RE = re.compile(
    r"\b(prepaid|pay\s+online|online\s+pay(?:ment)?|upi|gpay|google\s+pay|phonepe|paytm|"
    r"payment\s+link|upi\s+link|qr\s+code|card\s+se|online\s+kar)\b|"
    r"(ऑनलाइन\s*भुगतान|ऑनलाइन\s*पेमेंट|यूपीआई|ஆன்லைனில்\s*செலுத்த|ஆன்லைன்\s*பணம்)",
    re.IGNORECASE,
)

_CANCEL_RE = re.compile(
    r"\b(cancel|return\s+it|rto|never\s+ordered|didn'?t\s+order|did\s+not\s+order|"
    r"not\s+ordered|don'?t\s+want|do\s+not\s+want|no\s+longer\s+want|wapas\s+le\s+jao|"
    r"nahi\s+chahiye|nhi\s+chahiye|order\s+hi\s+nahi\s+kiya|order\s+nahi\s+kiya|radd\s+karo|"
    r"vendam|venaam|venam|order\s+pannala|thiruppi\s+anuppunga)\b|"
    r"(ऑर्डर\s*नहीं\s*किया|रद्द|वापस\s*ले\s*जाइए|अब\s*नहीं\s*चाहिए|"
    r"ஆர்டர்\s*செய்யவில்லை|ரத்து|திருப்பி\s*அனுப்புங்கள்|இனி\s*வேண்டாம்)",
    re.IGNORECASE,
)

_YES_RE = re.compile(
    r"^\s*(?:yes|yes,?\s*correct|yeah|yep|yup|ok|okay|sure|confirm|confirmed|correct|right|fine|"
    r"haan|han|haanji|haan,?\s*sahi\s*hai|sahi\s*hai|theek\s*hai|thik\s*hai|kar\s*do|bhej\s*do|"
    r"aam|aama|sari|aamaam|"
    r"हाँ|हाँ,?\s*सही\s*है|जी\s*हाँ|सही\s*है|ठीक\s*है|कर\s*दीजिए|"
    r"ஆம்|ஆம்,?\s*சரி|சரி|ஓகே)\s*[.!।?\s]*$",
    re.IGNORECASE,
)

_NO_RE = re.compile(
    r"^\s*(?:no|nope|nah|wrong|incorrect|nahi|nahin|naa|galat|mat\s+karo|"
    r"नहीं|गलत|मत\s*कीजिए|இல்லை|தவறு|வேண்டாம்)\s*[.!।?\s]*$",
    re.IGNORECASE,
)

_OFF_TOPIC_RE = re.compile(
    r"\b(cricket|match|score|ipl|world\s+cup|recommend\s+(?:a\s+)?(?:good\s+)?phone|good\s+phone|"
    r"accha\s+phone|weather|mausam|joke|movie|song|news|kaun\s+jeeta)\b|"
    r"(आज\s*मैच|कौन\s*जीता|क्रिकेट|இன்று\s*மேட்ச்|யார்\s*ஜெயித்தார்)",
    re.IGNORECASE,
)

_ADDRESS_INTENT_RE = re.compile(
    r"\b(address|pata|flat|house|h\.?\s*no|plot|sector|lane|street|road|colony|apartments?|"
    r"pincode|pin\s*code|landmark|ke\s+paas)\b|"
    r"(पता|पिनकोड|फ्लैट|मकान|के\s*पास|முகவரி|பின்கோடு|அருகில்)",
    re.IGNORECASE,
)


@dataclass
class NLUResult:
    intent: str
    day_text: str | None = None
    slot: str | None = None
    used_llm: bool = False
    raw: dict[str, Any] | None = None


def detect_language(text: str, current_lang: str = "auto") -> str:
    if not text:
        return current_lang
    if _DEVANAGARI_RE.search(text):
        return "hi"
    if _TAMIL_RE.search(text):
        return "ta"
    if _HINGLISH_MARKERS_RE.search(text):
        return "hinglish"
    # Neutral short acks, standalone STOP, or digits keep existing language
    stripped = text.strip()
    if current_lang in ("en", "hi", "hinglish", "ta"):
        if _EXACT_STOP_RE.match(stripped) or re.fullmatch(r"[\d\s,.-]+", stripped):
            return current_lang
        if _YES_RE.match(stripped) or _NO_RE.match(stripped):
            return current_lang
    if re.search(r"[A-Za-z]", stripped):
        return "en"
    return current_lang if current_lang != "auto" else "en"


def _classify_by_rules(text: str, *, state: str, reason_code: str) -> NLUResult | None:
    msg = (text or "").strip()
    if not msg:
        return NLUResult(intent="unclear")

    # 1. Opt-out (strictly messaging opt-out, never "stop wasting my time")
    if _EXACT_STOP_RE.match(msg) or _STOP_MESSAGING_RE.search(msg):
        return NLUResult(intent="opt_out")

    # 2. Abuse
    if _ABUSE_RE.search(msg):
        return NLUResult(intent="abuse")

    # 3. Money / discount / refund ask
    if _MONEY_ASK_RE.search(msg):
        return NLUResult(intent="money_ask")

    # 4. Prepaid switch
    if _PREPAID_RE.search(msg):
        return NLUResult(intent="prepaid")

    # 5. Off-topic
    if _OFF_TOPIC_RE.search(msg):
        return NLUResult(intent="off_topic")

    # 6. Check day/slot & address signals
    parsed_slot = parse_slot(msg)
    parsed_day = parse_day_expression(msg)
    has_addr_signal = looks_like_address(msg) or bool(_ADDRESS_INTENT_RE.search(msg))

    # 7. Cancel / RTO (unless customer is modifying a slot like "kal nahi, parso")
    if _CANCEL_RE.search(msg) and not (parsed_day or parsed_slot):
        return NLUResult(intent="cancel")

    # 8. In confirming state: pure yes / no
    if state == "confirming":
        if _YES_RE.match(msg):
            return NLUResult(intent="yes")
        if _NO_RE.match(msg) and not (parsed_day or parsed_slot or has_addr_signal):
            return NLUResult(intent="no")

    # 9. Address collection or explicit address update
    if has_addr_signal or (
        reason_code == "ADDRESS_ISSUE"
        and state in ("opened", "collecting")
        and not (parsed_day or parsed_slot)
        and not _YES_RE.match(msg)
        and not _NO_RE.match(msg)
        and bool(re.search(r"\d", msg) or "," in msg)
    ):
        return NLUResult(intent="address")

    # 10. Day / slot request (also handles "Yes I want it. tomorrow evening works")
    if parsed_day is not None or parsed_slot is not None:
        return NLUResult(intent="slot", day_text=msg if parsed_day else None, slot=parsed_slot)

    # 11. Pure yes/no outside confirming
    if _YES_RE.match(msg):
        return NLUResult(intent="yes")
    if _NO_RE.match(msg):
        return NLUResult(intent="no")

    return None


LLMCallable = Callable[[str, str], Awaitable[dict[str, Any]]]


async def default_llm_classifier(masked_text: str, context_hint: str) -> dict[str, Any]:
    """Single function behind which any small JSON-capable LLM sits. Never receives unmasked PII."""
    settings = get_settings()
    if settings.llm_provider == "none" or not settings.llm_api_key:
        return {"intent": "unclear", "day": None, "slot": None, "input_tokens": 0, "output_tokens": 0}

    system_prompt = (
        "Classify a masked Indian D2C delivery NDR chat message into strict JSON only.\n"
        'Schema: {"intent": "slot|address|prepaid|cancel|yes|no|money_ask|opt_out|abuse|off_topic|unclear", '
        '"day": "today|tomorrow|day_after|<weekday>|<YYYY-MM-DD>|null", '
        '"slot": "morning|afternoon|evening|null"}\n'
        "Rules: 'stop wasting my time' or anger is abuse (not opt_out). Only stopping messages is opt_out. "
        "Any request for discount/refund/cashback/free delivery is money_ask."
    )
    user_prompt = f"Context: {context_hint}\nCustomer message (PII masked): {masked_text}"

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            if settings.llm_provider == "gemini":
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/{settings.llm_model}"
                    f":generateContent?key={settings.llm_api_key}"
                )
                resp = await client.post(
                    url,
                    json={
                        "systemInstruction": {"parts": [{"text": system_prompt}]},
                        "contents": [{"parts": [{"text": user_prompt}]}],
                        "generationConfig": {
                            "responseMimeType": "application/json",
                            "temperature": 0,
                        },
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                text_out = body["candidates"][0]["content"]["parts"][0]["text"]
                usage = body.get("usageMetadata") or {}
                in_tok = int(usage.get("promptTokenCount", 0))
                out_tok = int(usage.get("candidatesTokenCount", 0))
            else:
                url = f"{settings.llm_base_url}/chat/completions"
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                    json={
                        "model": settings.llm_model,
                        "temperature": 0,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                text_out = body["choices"][0]["message"]["content"]
                usage = body.get("usage") or {}
                in_tok = int(usage.get("prompt_tokens", 0))
                out_tok = int(usage.get("completion_tokens", 0))

        parsed = json.loads(text_out)
        intent = str(parsed.get("intent", "unclear")).strip().lower()
        if intent not in VALID_INTENTS:
            intent = "unclear"
        slot = parsed.get("slot")
        if slot not in ("morning", "afternoon", "evening"):
            slot = None
        day = parsed.get("day")
        if day is not None:
            day = str(day).strip()
            if day.lower() in ("null", "none", ""):
                day = None
        return {
            "intent": intent,
            "day": day,
            "slot": slot,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
        }
    except Exception as exc:
        logger.warning("LLM fallback failed (%s); returning unclear", type(exc).__name__)
        return {"intent": "unclear", "day": None, "slot": None, "input_tokens": 0, "output_tokens": 0}


async def classify_message(
    text: str,
    *,
    state: str,
    reason_code: str,
    customer_name: str | None = None,
    phone: str | None = None,
    conversation_id: str | None = None,
    session: AsyncSession | None = None,
    llm_fn: LLMCallable | None = None,
) -> NLUResult:
    rule_hit = _classify_by_rules(text, state=state, reason_code=reason_code)
    if rule_hit is not None:
        return rule_hit

    # Fallback to LLM only when rules could not explain the message; strictly mask PII first!
    masked = mask_for_llm(text, customer_name=customer_name, phone=phone)
    context_hint = f"state={state}, reason={reason_code}"
    caller = llm_fn or default_llm_classifier
    llm_out = await caller(masked, context_hint)

    in_tok = int(llm_out.get("input_tokens", 0))
    out_tok = int(llm_out.get("output_tokens", 0))
    if session is not None and conversation_id and (in_tok > 0 or out_tok > 0 or llm_fn is not None):
        settings = get_settings()
        cost_inr = (
            (in_tok / 1_000_000.0) * settings.llm_input_cost_per_1m_inr
            + (out_tok / 1_000_000.0) * settings.llm_output_cost_per_1m_inr
        )
        session.add(
            LlmUsage(
                conversation_id=conversation_id,
                provider=settings.llm_provider,
                model=settings.llm_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_inr=cost_inr,
                at=utcnow(),
            )
        )

    intent = str(llm_out.get("intent", "unclear")).lower()
    if intent not in VALID_INTENTS:
        intent = "unclear"
    return NLUResult(
        intent=intent,
        day_text=llm_out.get("day"),
        slot=llm_out.get("slot"),
        used_llm=True,
        raw=llm_out,
    )

"""IST date/slot parsing and business-rule validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# Cutoff hour (IST) after which a same-day slot is considered already past.
SLOT_CUTOFF_HOURS: dict[str, int] = {
    "morning": 12,
    "afternoon": 16,
    "evening": 20,
}

SLOT_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "morning": "morning (9 AM - 12 PM)",
        "afternoon": "afternoon (12 PM - 4 PM)",
        "evening": "evening (4 PM - 8 PM)",
    },
    "hinglish": {
        "morning": "subah (9 AM - 12 PM)",
        "afternoon": "dopahar (12 PM - 4 PM)",
        "evening": "shaam (4 PM - 8 PM)",
    },
    "hi": {
        "morning": "सुबह (9 AM - 12 PM)",
        "afternoon": "दोपहर (12 PM - 4 PM)",
        "evening": "शाम (4 PM - 8 PM)",
    },
    "ta": {
        "morning": "காலை (9 AM - 12 PM)",
        "afternoon": "மதியம் (12 PM - 4 PM)",
        "evening": "மாலை (4 PM - 8 PM)",
    },
}

_SLOT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "morning",
        re.compile(
            r"\b(morning|morn|forenoon|subah|subha|savere|kaalai|kalai|mrng)\b|"
            r"(सुबह|सवेरे|காலை)",
            re.IGNORECASE,
        ),
    ),
    (
        "afternoon",
        re.compile(
            r"\b(afternoon|noon|dopahar|dopaher|dophar|madhiyam|mathiyam|after\s*noon)\b|"
            r"(दोपहर|மதியம்)",
            re.IGNORECASE,
        ),
    ),
    (
        "evening",
        re.compile(
            r"\b(evening|eve|shaam|sham|maalai|malai|night|raat)\b|"
            r"(शाम|सायं|மாலை)",
            re.IGNORECASE,
        ),
    ),
]

_HOUR_SLOT_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|बजे)\b", re.IGNORECASE)

# Ordered longest/most specific first so "நாளை மறுநாள்" matches before "நாளை".
_DAY_OFFSET_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    (
        2,
        re.compile(
            r"\b(day\s+after\s+tomorrow|day\s+after|parso|parsoon|parson|naalai\s+marunaal|nalaikku\s+marunal|"
            r"in\s+2\s+days|2\s+days\s+later|after\s+2\s+days)\b|"
            r"(परसों|परसो|நாளை\s*மறுநாள்)",
            re.IGNORECASE,
        ),
    ),
    (
        3,
        re.compile(
            r"\b(tarson|tarso|in\s+3\s+days|3\s+days\s+later|after\s+3\s+days)\b|"
            r"(तरसों|नरसों)",
            re.IGNORECASE,
        ),
    ),
    (
        1,
        re.compile(
            r"\b(tomorrow|tmrw|tommorow|kal|nalaikku|naalaikku|naalai)\b|"
            r"(कल|நாளை)",
            re.IGNORECASE,
        ),
    ),
    (
        0,
        re.compile(
            r"\b(today|aaj|inniku|inru)\b|"
            r"(आज|இன்று)",
            re.IGNORECASE,
        ),
    ),
]

# Python weekday(): Monday=0 .. Sunday=6
_WEEKDAY_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    (0, re.compile(r"\b(monday|mon|somwar|somvaar|thingal)\b|(सोमवार|திங்கள்)", re.IGNORECASE)),
    (1, re.compile(r"\b(tuesday|tue|tues|mangalwar|mangalvaar|sevvai)\b|(मंगलवार|செவ்வாய்)", re.IGNORECASE)),
    (2, re.compile(r"\b(wednesday|wed|budhwar|budhvaar|budhan)\b|(बुधवार|புதன்)", re.IGNORECASE)),
    (3, re.compile(r"\b(thursday|thu|thur|thurs|guruwar|guruvaar|brihaspatiwar|veerwar|vyazhan)\b|(गुरुवार|वीरवार|வியாழன்)", re.IGNORECASE)),
    (4, re.compile(r"\b(friday|fri|shukrawar|shukravaar|velli)\b|(शुक्रवार|வெள்ளி)", re.IGNORECASE)),
    (5, re.compile(r"\b(saturday|sat|shaniwar|shanivaar|sani)\b|(शनिवार|சனி)", re.IGNORECASE)),
    (6, re.compile(r"\b(sunday|sun|ravivar|ravivaar|itwaar|itwar|nyayiru)\b|(रविवार|इतवार|ஞாயிறு)", re.IGNORECASE)),
]

_ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b")
_DMY_NUMERIC_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](20\d{2}|\d{2}))?\b")
_MONTHS = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
_DM_WORD_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS.keys()) + r")\b",
    re.IGNORECASE,
)
_MD_WORD_RE = re.compile(
    r"\b(" + "|".join(_MONTHS.keys()) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b",
    re.IGNORECASE,
)

# Phrases that negate a day word right before a replacement, e.g. "kal nahi, parso" or "not tomorrow, Monday"
_NEGATED_DAY_RE = re.compile(
    r"(?:not\s+(?:on\s+)?(?:today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"(?:kal|aaj|parso|tomorrow|today)\s+(?:nahi|naa|mat|illa|vendam|नहीं|मत|வேண்டாம்))",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DateValidationResult:
    valid: bool
    reason: str | None  # sunday_unavailable | out_of_window | past_date | slot_past
    requested_date: date
    suggested_date: date | None = None
    available_slots: tuple[str, ...] = ("morning", "afternoon", "evening")


def now_ist(ref_now: datetime | None = None) -> datetime:
    if ref_now is None:
        return datetime.now(IST)
    if ref_now.tzinfo is None:
        return ref_now.replace(tzinfo=IST)
    return ref_now.astimezone(IST)


def valid_delivery_dates(ref_now: datetime | None = None) -> list[date]:
    """Return allowed delivery dates (today through today+3 in IST, excluding Sunday)."""
    now = now_ist(ref_now)
    today = now.date()
    out: list[date] = []
    for offset in range(0, 4):
        d = today + timedelta(days=offset)
        if d.weekday() != 6:
            out.append(d)
    return out


def available_slots_for_date(target_date: date, ref_now: datetime | None = None) -> tuple[str, ...]:
    now = now_ist(ref_now)
    today = now.date()
    if target_date.weekday() == 6:
        return ()
    if target_date > today:
        return ("morning", "afternoon", "evening")
    if target_date < today:
        return ()
    return tuple(
        slot for slot, cutoff in SLOT_CUTOFF_HOURS.items()
        if now.hour < cutoff
    )


def parse_slot(text: str) -> str | None:
    if not text:
        return None
    for slot, pattern in _SLOT_PATTERNS:
        if pattern.search(text):
            return slot
    m = _HOUR_SLOT_RE.search(text)
    if m:
        hour = int(m.group(1))
        mer = m.group(3).lower()
        if mer == "pm" and hour < 12:
            hour += 12
        elif mer == "am" and hour == 12:
            hour = 0
        if 6 <= hour < 12:
            return "morning"
        if 12 <= hour < 16:
            return "afternoon"
        if 16 <= hour <= 22:
            return "evening"
    return None


def _strip_negated_day_phrases(text: str) -> str:
    return _NEGATED_DAY_RE.sub(" ", text or "")


def parse_day_expression(text: str, ref_now: datetime | None = None) -> date | None:
    if not text:
        return None
    cleaned = _strip_negated_day_phrases(text)
    today = now_ist(ref_now).date()

    # 1. Explicit ISO date YYYY-MM-DD
    m = _ISO_DATE_RE.search(cleaned)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    # 2. Month name + day ("28 Dec", "Dec 28")
    m = _DM_WORD_RE.search(cleaned)
    if m:
        day_num = int(m.group(1))
        mon = _MONTHS[m.group(2).lower()]
        yr = today.year
        try:
            cand = date(yr, mon, day_num)
            if cand < today - timedelta(days=30):
                cand = date(yr + 1, mon, day_num)
            return cand
        except ValueError:
            pass

    m = _MD_WORD_RE.search(cleaned)
    if m:
        mon = _MONTHS[m.group(1).lower()]
        day_num = int(m.group(2))
        yr = today.year
        try:
            cand = date(yr, mon, day_num)
            if cand < today - timedelta(days=30):
                cand = date(yr + 1, mon, day_num)
            return cand
        except ValueError:
            pass

    # 3. Numeric DD/MM or DD-MM
    m = _DMY_NUMERIC_RE.search(cleaned)
    if m:
        day_num, mon_num = int(m.group(1)), int(m.group(2))
        yr = int(m.group(3)) if m.group(3) else today.year
        if yr < 100:
            yr += 2000
        try:
            return date(yr, mon_num, day_num)
        except ValueError:
            pass

    # 4. Relative day expressions
    for offset, pattern in _DAY_OFFSET_PATTERNS:
        if pattern.search(cleaned):
            return today + timedelta(days=offset)

    # 5. Weekday names
    for target_wd, pattern in _WEEKDAY_PATTERNS:
        if pattern.search(cleaned):
            delta = (target_wd - today.weekday()) % 7
            # If someone names today's weekday without saying "today", treat as today if slots remain, else next week
            if delta == 0 and not available_slots_for_date(today, ref_now):
                delta = 7
            return today + timedelta(days=delta)

    return None


def parse_llm_day_value(day_val: str | None, ref_now: datetime | None = None) -> date | None:
    if not day_val:
        return None
    val = day_val.strip().lower()
    today = now_ist(ref_now).date()
    if val == "today":
        return today
    if val == "tomorrow":
        return today + timedelta(days=1)
    if val == "day_after":
        return today + timedelta(days=2)
    return parse_day_expression(val, ref_now=ref_now)


def validate_delivery_choice(
    target_date: date,
    slot: str | None = None,
    ref_now: datetime | None = None,
) -> DateValidationResult:
    now = now_ist(ref_now)
    today = now.date()
    allowed = valid_delivery_dates(now)

    if target_date < today:
        fallback = next((d for d in allowed if available_slots_for_date(d, now)), allowed[-1])
        return DateValidationResult(
            valid=False,
            reason="past_date",
            requested_date=target_date,
            suggested_date=fallback,
            available_slots=available_slots_for_date(fallback, now),
        )

    if target_date.weekday() == 6:
        # Prefer next valid day after the requested Sunday (e.g. Monday) if within window
        after = [d for d in allowed if d > target_date]
        fallback = after[0] if after else allowed[-1]
        return DateValidationResult(
            valid=False,
            reason="sunday_unavailable",
            requested_date=target_date,
            suggested_date=fallback,
            available_slots=available_slots_for_date(fallback, now),
        )

    if target_date > today + timedelta(days=3):
        return DateValidationResult(
            valid=False,
            reason="out_of_window",
            requested_date=target_date,
            suggested_date=allowed[-1],
            available_slots=available_slots_for_date(allowed[-1], now),
        )

    slots_on_date = available_slots_for_date(target_date, now)
    if slot and slot not in slots_on_date:
        if slots_on_date:
            return DateValidationResult(
                valid=False,
                reason="slot_past",
                requested_date=target_date,
                suggested_date=target_date,
                available_slots=slots_on_date,
            )
        next_days = [d for d in allowed if d > target_date]
        fallback = next_days[0] if next_days else allowed[-1]
        return DateValidationResult(
            valid=False,
            reason="slot_past",
            requested_date=target_date,
            suggested_date=fallback,
            available_slots=available_slots_for_date(fallback, now),
        )

    if not slots_on_date:
        next_days = [d for d in allowed if d > target_date]
        fallback = next_days[0] if next_days else allowed[-1]
        return DateValidationResult(
            valid=False,
            reason="slot_past",
            requested_date=target_date,
            suggested_date=fallback,
            available_slots=available_slots_for_date(fallback, now),
        )

    return DateValidationResult(
        valid=True,
        reason=None,
        requested_date=target_date,
        suggested_date=target_date,
        available_slots=slots_on_date,
    )


def format_date_label(d: date, lang: str = "en") -> str:
    return d.strftime("%a, %d %b %Y")


def format_slot_label(slot: str, lang: str = "en") -> str:
    table = SLOT_LABELS.get(lang, SLOT_LABELS["en"])
    return table.get(slot, SLOT_LABELS["en"].get(slot, slot))

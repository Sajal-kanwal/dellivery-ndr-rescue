"""Safe multilingual response templates in English, Hinglish, Hindi, Tamil, and auto."""

from __future__ import annotations

from app.agent.replies_address import (
    ask_missing_address_reply,
    confirm_address_reply,
    reject_pincode_reply,
    unserviceable_pincode_reply,
)
from app.agent.replies_guardrails import (
    already_scheduled_handoff_reply,
    close_politely_reply,
    handoff_reply,
    no_promise_reply,
    opt_out_reply,
    redirect_reply,
    reminder_reply,
    unclear_first_reply,
)
from app.agent.replies_opening import _prefix, opening_reply
from app.agent.replies_outcomes import (
    confirm_change_ask,
    confirm_prepaid_reply,
    confirm_rto_reply,
    confirmed_done_reply,
    noted_pending_reply,
    prepaid_unavailable_reply,
)
from app.agent.replies_scheduling import (
    ask_missing_day,
    ask_missing_slot,
    confirm_reattempt_reply,
    invalid_date_reply,
)

__all__ = [
    "_prefix",
    "already_scheduled_handoff_reply",
    "ask_missing_address_reply",
    "ask_missing_day",
    "ask_missing_slot",
    "close_politely_reply",
    "confirm_address_reply",
    "confirm_change_ask",
    "confirm_prepaid_reply",
    "confirm_reattempt_reply",
    "confirm_rto_reply",
    "confirmed_done_reply",
    "handoff_reply",
    "invalid_date_reply",
    "no_promise_reply",
    "noted_pending_reply",
    "opening_reply",
    "opt_out_reply",
    "prepaid_unavailable_reply",
    "redirect_reply",
    "reject_pincode_reply",
    "reminder_reply",
    "unclear_first_reply",
    "unserviceable_pincode_reply",
]

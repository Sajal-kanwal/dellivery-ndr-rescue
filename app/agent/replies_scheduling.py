"""Multilingual date and delivery-slot prompt templates."""

from __future__ import annotations

from datetime import date

from app.dates import format_date_label, format_slot_label


def ask_missing_day(lang: str, valid_dates: list[date]) -> str:
    opts = ", ".join(format_date_label(d, lang) for d in valid_dates)
    return {
        "en": f"Which day should we schedule the re-attempt? Available dates: {opts}.",
        "hinglish": f"Kis din delivery schedule karein? Available dates: {opts}.",
        "hi": f"किस दिन डिलीवरी शेड्यूल करें? उपलब्ध तारीखें: {opts}।",
        "ta": f"எந்த நாளில் டெலிவரி அமைக்கலாம்? கிடைக்கும் நாட்கள்: {opts}.",
    }.get(lang, f"Which day should we schedule? Available dates: {opts}.")


def ask_missing_slot(lang: str, target_date: date, available_slots: tuple[str, ...]) -> str:
    d_lbl = format_date_label(target_date, lang)
    slot_str = ", ".join(format_slot_label(s, lang) for s in available_slots)
    return {
        "en": f"Got it for {d_lbl}. Which slot suits you: {slot_str}?",
        "hinglish": f"{d_lbl} ke liye note kar liya. Kaunsa slot theek rahega: {slot_str}?",
        "hi": f"{d_lbl} के लिए नोट कर लिया है। कौन सा स्लॉट ठीक रहेगा: {slot_str}?",
        "ta": f"{d_lbl} குறித்துள்ளேன். எந்த நேரம் வசதியாக இருக்கும்: {slot_str}?",
    }.get(lang, f"Got it for {d_lbl}. Which slot suits you: {slot_str}?")


def invalid_date_reply(
    lang: str,
    *,
    reason: str,
    requested_date: date,
    suggested_date: date,
    available_slots: tuple[str, ...],
    requested_slot: str | None = None,
) -> str:
    req_lbl = format_date_label(requested_date, lang)
    sug_lbl = format_date_label(suggested_date, lang)
    slots_txt = ", ".join(format_slot_label(s, lang) for s in available_slots)
    if reason == "sunday_unavailable":
        if requested_slot and requested_slot in available_slots:
            slot_lbl = format_slot_label(requested_slot, lang)
            return {
                "en": f"Deliveries are not available on Sunday ({req_lbl}). We can deliver on {sug_lbl} in the {slot_lbl}. Please reply yes to confirm or suggest another day.",
                "hinglish": f"Sunday ({req_lbl}) ko delivery nahi hoti. Kya hum {sug_lbl} ko {slot_lbl} mein deliver karein? Confirm karne ke liye haan likhein ya koi aur din batayein.",
                "hi": f"रविवार ({req_lbl}) को डिलीवरी उपलब्ध नहीं है। क्या हम {sug_lbl} को {slot_lbl} में डिलीवरी करें? कृपया हाँ लिखकर कन्फर्म करें या कोई अन्य दिन बताएं।",
                "ta": f"ஞாயிற்றுக்கிழமை ({req_lbl}) டெலிவரி இல்லை. {sug_lbl} அன்று {slot_lbl} நேரத்தில் டெலிவரி செய்யலாமா? உறுதிப்படுத்த ஆம் என பதிலளிக்கவும்.",
            }.get(lang, f"Sunday ({req_lbl}) is unavailable. Can we schedule {sug_lbl} ({slot_lbl})? Please confirm.")
        return {
            "en": f"Deliveries are not available on Sunday ({req_lbl}). We can deliver on {sug_lbl}. Which slot suits you: {slots_txt}?",
            "hinglish": f"Sunday ({req_lbl}) ko delivery nahi hoti. Hum {sug_lbl} ko deliver kar sakte hain. Kaunsa slot theek rahega: {slots_txt}?",
            "hi": f"रविवार ({req_lbl}) को डिलीवरी उपलब्ध नहीं है। हम {sug_lbl} को डिलीवरी कर सकते हैं। कौन सा स्लॉट ठीक रहेगा: {slots_txt}?",
            "ta": f"ஞாயிற்றுக்கிழமை ({req_lbl}) டெலிவரி இல்லை. {sug_lbl} அன்று டெலிவரி செய்யலாம். எந்த நேரம் வசதியானது: {slots_txt}?",
        }.get(lang, f"Sunday ({req_lbl}) is unavailable. Available on {sug_lbl}: {slots_txt}.")

    if reason == "slot_past":
        return {
            "en": f"That slot for {req_lbl} has already passed. Available slots on {sug_lbl}: {slots_txt}. Which one works for you?",
            "hinglish": f"{req_lbl} ka woh slot nikal chuka hai. {sug_lbl} ke liye available slots: {slots_txt}. Kaunsa schedule karein?",
            "hi": f"{req_lbl} का वह स्लॉट निकल चुका है। {sug_lbl} के लिए उपलब्ध स्लॉट: {slots_txt}। कौन सा ठीक रहेगा?",
            "ta": f"{req_lbl} அன்று அந்த நேரம் முடிந்துவிட்டது. {sug_lbl} அன்று கிடைக்கும் நேரங்கள்: {slots_txt}. எதை அமைக்கலாம்?",
        }.get(lang, f"That slot has passed. Available on {sug_lbl}: {slots_txt}.")

    return {
        "en": f"{req_lbl} is outside the allowed delivery window (today to 3 days ahead, no Sundays). Can we try {sug_lbl} ({slots_txt})?",
        "hinglish": f"{req_lbl} allowed delivery dates (aaj se 3 din tak, Sunday chhodkar) se bahar hai. Kya {sug_lbl} ({slots_txt}) theek rahega?",
        "hi": f"{req_lbl} अनुमत डिलीवरी समय-सीमा (आज से 3 दिन तक, रविवार छोड़कर) से बाहर है। क्या {sug_lbl} ({slots_txt}) ठीक रहेगा?",
        "ta": f"{req_lbl} அனுமதிக்கப்பட்ட டெலிவரி நாட்களுக்குள் இல்லை (இன்று முதல் 3 நாட்கள் வரை, ஞாயிறு தவிர). {sug_lbl} ({slots_txt}) வசதியாக இருக்குமா?",
    }.get(lang, f"{req_lbl} is unavailable. Can we schedule {sug_lbl} ({slots_txt})?")


def confirm_reattempt_reply(lang: str, target_date: date, slot: str) -> str:
    d_lbl = format_date_label(target_date, lang)
    s_lbl = format_slot_label(slot, lang)
    return {
        "en": f"Please confirm: re-attempt delivery on {d_lbl} during {s_lbl}. Reply 'Yes' to confirm or tell me what to change.",
        "hinglish": f"Confirm karein: delivery {d_lbl} ko {s_lbl} mein scheduled karein? Confirm karne ke liye 'Haan' likhein ya change batayein.",
        "hi": f"कृपया कन्फर्म करें: डिलीवरी {d_lbl} को {s_lbl} में शेड्यूल की जाए? कन्फर्म करने के लिए 'हाँ' लिखें या बदलाव बताएं।",
        "ta": f"உறுதிப்படுத்தவும்: {d_lbl} அன்று {s_lbl} நேரத்தில் மீண்டும் டெலிவரி செய்யலாமா? 'ஆம்' என பதிலளிக்கவும் அல்லது மாற்றத்தைக் கூறவும்.",
    }.get(lang, f"Please confirm delivery on {d_lbl} ({s_lbl}).")

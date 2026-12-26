"""Multilingual address validation and confirmation templates."""

from __future__ import annotations


def reject_pincode_reply(lang: str, bad_pin: str) -> str:
    return {
        "en": f"The pincode '{bad_pin}' is invalid. Please send a valid 6-digit pincode.",
        "hinglish": f"Pincode '{bad_pin}' galat hai (6 digits ka hona chahiye). Kripya sahi 6-digit pincode bhejein.",
        "hi": f"पिनकोड '{bad_pin}' अमान्य है। कृपया सही 6 अंकों का पिनकोड भेजें।",
        "ta": f"பின்கோடு '{bad_pin}' தவறானது. சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
    }.get(lang, f"Pincode '{bad_pin}' is invalid. Please send a valid 6-digit pincode.")


def unserviceable_pincode_reply(lang: str, pincode: str) -> str:
    return {
        "en": f"Sorry, pincode {pincode} is currently not serviceable. Please share an alternate serviceable 6-digit pincode, or tell us if you want to cancel.",
        "hinglish": f"Maaf kijiye, pincode {pincode} par abhi delivery serviceable nahi hai. Kripya koi doosra serviceable 6-digit pincode dein ya return batayein.",
        "hi": f"क्षमा करें, पिनकोड {pincode} पर अभी सेवा उपलब्ध नहीं है। कृपया कोई अन्य सेवायोग्य 6 अंकों का पिनकोड भेजें या रद्द करने के लिए बताएं।",
        "ta": f"மன்னிக்கவும், {pincode} பின்கோடிற்கு தற்போது டெலிவரி சேவை இல்லை. வேறு 6 இலக்க பின்கோடைப் பகிரவும் அல்லது ரத்து செய்ய விரும்பினால் தெரிவிக்கவும்.",
    }.get(lang, f"Pincode {pincode} is not serviceable. Please provide another 6-digit pincode.")


def ask_missing_address_reply(lang: str, missing: tuple[str, ...]) -> str:
    labels = {
        "en": {"line1": "house/flat number and street", "landmark": "nearby landmark", "pincode": "6-digit pincode"},
        "hinglish": {"line1": "house/flat number aur street", "landmark": "landmark", "pincode": "6-digit pincode"},
        "hi": {"line1": "मकान/फ्लैट नंबर और गली", "landmark": "नज़दीकी लैंडमार्क", "pincode": "6 अंकों का पिनकोड"},
        "ta": {"line1": "வீட்டு எண் மற்றும் தெரு", "landmark": "அருகிலுள்ள அடையாளம் (landmark)", "pincode": "6 இலக்க பின்கோடு"},
    }
    lang_map = labels.get(lang, labels["en"])
    parts = ", ".join(lang_map[m] for m in missing if m in lang_map)
    return {
        "en": f"Please also share your {parts} so we can update the address.",
        "hinglish": f"Address update karne ke liye kripya {parts} bhi bhejein.",
        "hi": f"पता अपडेट करने के लिए कृपया {parts} भी भेजें।",
        "ta": f"முகவரியைப் புதுப்பிக்க தயவுசெய்து {parts} ஆகியவற்றையும் அனுப்பவும்.",
    }.get(lang, f"Please also share: {parts}.")


def confirm_address_reply(lang: str, line1: str, landmark: str, pincode: str) -> str:
    return {
        "en": f"Please confirm your updated address: {line1}, near {landmark}, pincode {pincode}. Reply 'Yes' to confirm.",
        "hinglish": f"Kripya apna naya address confirm karein: {line1}, landmark {landmark}, pincode {pincode}. Confirm karne ke liye 'Haan' likhein.",
        "hi": f"कृपया नया पता कन्फर्म करें: {line1}, लैंडमार्क {landmark}, पिनकोड {pincode}। कन्फर्म करने के लिए 'हाँ' लिखें।",
        "ta": f"உங்கள் புதிய முகவரியை உறுதிப்படுத்தவும்: {line1}, அடையாளம் {landmark}, பின்கோடு {pincode}. உறுதிப்படுத்த 'ஆம்' என பதிலளிக்கவும்.",
    }.get(lang, f"Please confirm address: {line1}, {landmark}, {pincode}.")

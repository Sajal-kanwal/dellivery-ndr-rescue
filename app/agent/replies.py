"""Safe multilingual response templates in English, Hinglish, Hindi, Tamil, and auto (EN+Hinglish)."""

from __future__ import annotations

from datetime import date

from app.dates import format_date_label, format_slot_label


def _prefix(tone: str, lang: str) -> str:
    if tone == "crisp":
        return ""
    if tone == "friendly":
        return {
            "en": "Hi there! ",
            "hinglish": "Hi! ",
            "hi": "नमस्ते! ",
            "ta": "வணக்கம்! ",
            "auto": "Hi! ",
        }.get(lang, "Hi! ")
    return {
        "en": "Hello, ",
        "hinglish": "Namaste, ",
        "hi": "नमस्ते, ",
        "ta": "வணக்கம், ",
        "auto": "Hello, ",
    }.get(lang, "Hello, ")


def opening_reply(reason_code: str, lang: str, *, brand: str, awb: str, tone: str = "polite") -> str:
    pre = _prefix(tone, lang)
    templates = {
        "CUSTOMER_NOT_REACHABLE": {
            "en": f"{pre}we missed delivering your {brand} order ({awb}). Which day and slot (morning, afternoon, evening) should we try again?",
            "hinglish": f"{pre}aapke {brand} order ({awb}) ki delivery miss ho gayi. Kis din aur slot (subah, dopahar, shaam) mein dobara deliver karein?",
            "hi": f"{pre}आपके {brand} ऑर्डर ({awb}) की डिलीवरी नहीं हो सकी। हम किस दिन और स्लॉट (सुबह, दोपहर, शाम) में दोबारा प्रयास करें?",
            "ta": f"{pre}உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரி செய்ய முடியவில்லை. எந்த நாளில், எந்த நேரத்தில் (காலை, மதியம், மாலை) மீண்டும் முயற்சி செய்யலாம்?",
            "auto": (
                f"{pre}we missed delivering your {brand} order ({awb}). Which day and slot (morning, afternoon, evening) should we try again? / "
                f"Aapke {brand} order ({awb}) ke liye kis din aur slot (subah, dopahar, shaam) mein dobara try karein?"
            ),
        },
        "FUTURE_DELIVERY_REQUESTED": {
            "en": f"{pre}for your {brand} order ({awb}), which day and slot (morning, afternoon, evening) suits you for delivery?",
            "hinglish": f"{pre}aapke {brand} order ({awb}) ki delivery ke liye kaunsa din aur slot (subah, dopahar, shaam) theek rahega?",
            "hi": f"{pre}आपके {brand} ऑर्डर ({awb}) की डिलीवरी के लिए कौन सा दिन और स्लॉट (सुबह, दोपहर, शाम) उपयुक्त रहेगा?",
            "ta": f"{pre}உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரிக்கு எந்த நாளும் நேரமும் (காலை, மதியம், மாலை) உங்களுக்கு வசதியாக இருக்கும்?",
            "auto": (
                f"{pre}for your {brand} order ({awb}), which day and slot (morning, afternoon, evening) suits you? / "
                f"Delivery ke liye kaunsa din aur slot (subah, dopahar, shaam) theek rahega?"
            ),
        },
        "ADDRESS_ISSUE": {
            "en": f"{pre}we need the complete address for your {brand} order ({awb}). Please send house/flat number, street, landmark, and 6-digit pincode.",
            "hinglish": f"{pre}aapke {brand} order ({awb}) ke liye poora pata chahiye. Kripya house/flat number, street, landmark aur 6-digit pincode bhejein.",
            "hi": f"{pre}आपके {brand} ऑर्डर ({awb}) के लिए पूरा पता चाहिए। कृपया मकान/फ्लैट नंबर, गली, लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
            "ta": f"{pre}உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரிக்கு முழு முகவரி தேவை. வீட்டு எண், தெரு, அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடு அனுப்பவும்.",
            "auto": (
                f"{pre}we need the complete address for your {brand} order ({awb}). Please send house number, street, landmark, and 6-digit pincode. / "
                f"Kripya poora address, landmark aur 6-digit pincode bhejein."
            ),
        },
        "COD_NOT_READY": {
            "en": f"{pre}your {brand} COD order ({awb}) could not be delivered without cash. Would you like to pay online now or try delivery on another day?",
            "hinglish": f"{pre}aapke {brand} COD order ({awb}) ke liye cash ready nahi tha. Kya aap online pay karna chahenge ya kisi aur din delivery karein?",
            "hi": f"{pre}आपके {brand} COD ऑर्डर ({awb}) के लिए नकद उपलब्ध नहीं था। क्या आप अभी ऑनलाइन भुगतान करना चाहेंगे या किसी अन्य दिन डिलीवरी करें?",
            "ta": f"{pre}உங்கள் {brand} COD ஆர்டருக்கு ({awb}) பணம் தயாராக இல்லை. இப்போது ஆன்லைனில் செலுத்த விரும்புகிறீர்களா அல்லது வேறு நாளில் டெலிவரி செய்யலாமா?",
            "auto": (
                f"{pre}cash was not ready for your {brand} order ({awb}). Pay online now, or try another day? / "
                f"Online pay karna chahenge ya kisi aur din delivery karein?"
            ),
        },
        "CUSTOMER_REFUSED": {
            "en": f"{pre}your {brand} order ({awb}) was not accepted at delivery. Do you still want it delivered again, or should we return it?",
            "hinglish": f"{pre}aapke {brand} order ({awb}) ki delivery accept nahi hui. Kya aap ise dobara deliver karwana chahte hain ya return kar dein?",
            "hi": f"{pre}आपका {brand} ऑर्डर ({awb}) डिलीवरी पर स्वीकार नहीं किया गया। क्या आप इसे दोबारा मंगवाना चाहते हैं या इसे वापस (RTO) कर दें?",
            "ta": f"{pre}உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரியில் பெறப்படவில்லை. இதை மீண்டும் டெலிவரி செய்யலாமா அல்லது திருப்பி அனுப்பலாமா?",
            "auto": (
                f"{pre}do you still want your {brand} order ({awb}) delivered again, or return it? / "
                f"Kya aap dobara delivery chahte hain ya cancel/return kar dein?"
            ),
        },
    }
    by_reason = templates.get(reason_code, templates["CUSTOMER_NOT_REACHABLE"])
    return by_reason.get(lang, by_reason["en"])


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


def confirm_prepaid_reply(lang: str) -> str:
    return {
        "en": "We can switch your order to online payment (prepaid). The payment link will be sent directly by our system once confirmed. Reply 'Yes' to confirm.",
        "hinglish": "Hum aapka order online payment (prepaid) par switch kar sakte hain; confirm karne par system payment link bhej dega. Confirm karne ke liye 'Haan' likhein.",
        "hi": "हम आपका ऑर्डर ऑनलाइन भुगतान (प्रीपेड) में बदल सकते हैं; कन्फर्म करने पर हमारा सिस्टम पेमेंट लिंक भेज देगा। कन्फर्म करने के लिए 'हाँ' लिखें।",
        "ta": "உங்கள் ஆர்டரை ஆன்லைன் கட்டணத்திற்கு (prepaid) மாற்றலாம்; உறுதிப்படுத்திய பிறகு எங்கள் அமைப்பு கட்டண இணைப்பை அனுப்பும். உறுதிப்படுத்த 'ஆம்' என பதிலளிக்கவும்.",
    }.get(lang, "Confirm switching this order to prepaid online payment?")


def prepaid_unavailable_reply(lang: str) -> str:
    return {
        "en": "Online payment switch is not enabled for this brand. Would you like to schedule a COD re-attempt or return the shipment?",
        "hinglish": "Is brand ke liye online payment switch available nahi hai. Kya hum COD re-attempt schedule karein ya return karein?",
        "hi": "इस ब्रांड के लिए ऑनलाइन भुगतान विकल्प उपलब्ध नहीं है। क्या हम COD पुनः प्रयास शेड्यूल करें या ऑर्डर वापस करें?",
        "ta": "இந்த பிராண்டிற்கு ஆன்லைன் கட்டண மாற்றம் இல்லை. COD மறு-டெலிவரி அமைக்கலாமா அல்லது திருப்பி அனுப்பலாமா?",
    }.get(lang, "Online payment is unavailable for this brand. Re-attempt or return?")


def confirm_rto_reply(lang: str) -> str:
    return {
        "en": "Understood — would you like us to cancel and return this shipment to the seller? Reply 'Yes' to confirm, or share a delivery slot if you still want it.",
        "hinglish": "Samajh gaye — kya hum is order ko cancel karke return (RTO) mark kar dein? Confirm karne ke liye 'Haan' likhein, ya delivery chahiye toh slot batayein.",
        "hi": "समझ गए — क्या हम इस ऑर्डर को रद्द करके वापस (RTO) कर दें? कन्फर्म करने के लिए 'हाँ' लिखें, या यदि डिलीवरी चाहिए तो स्लॉट बताएं।",
        "ta": "புரிந்தது — இந்த ஆர்டரை ரத்து செய்து திருப்பி அனுப்பலாமா (RTO)? உறுதிப்படுத்த 'ஆம்' என பதிலளிக்கவும், அல்லது டெலிவரி வேண்டுமானால் நேரத்தைத் தெரிவிக்கவும்.",
    }.get(lang, "Please confirm 'Yes' to cancel and return this shipment.")


def confirm_change_ask(lang: str) -> str:
    return {
        "en": "No problem! What change would you like — a different delivery day/slot, updated address, online payment, or cancellation?",
        "hinglish": "Koi baat nahi! Aap kya badalna chahenge — naya delivery din/slot, address, online payment ya cancel?",
        "hi": "कोई बात नहीं! आप क्या बदलना चाहेंगे — नया डिलीवरी दिन/स्लॉट, पता, ऑनलाइन भुगतान या रद्द करना?",
        "ta": "பரவாயில்லை! என்ன மாற்ற வேண்டும் — வேறு டெலிவரி நாள்/நேரம், முகவரி, ஆன்லைன் கட்டணம் அல்லது ரத்து செய்யவா?",
    }.get(lang, "What would you like to change?")


def confirmed_done_reply(lang: str, action: str, proposal: dict) -> str:
    if action == "reattempt":
        d = date.fromisoformat(proposal["date"])
        d_lbl = format_date_label(d, lang)
        s_lbl = format_slot_label(proposal["slot"], lang)
        return {
            "en": f"Done! Your re-attempt is scheduled for {d_lbl} during {s_lbl}. Thank you!",
            "hinglish": f"Done! Aapki re-attempt delivery {d_lbl} ko {s_lbl} mein schedule ho gayi hai. Dhanyavaad!",
            "hi": f"हो गया! आपकी डिलीवरी {d_lbl} को {s_lbl} में शेड्यूल कर दी गई है। धन्यवाद!",
            "ta": f"முடிந்தது! உங்கள் மறு-டெலிவரி {d_lbl} அன்று {s_lbl} நேரத்திற்கு அமைக்கப்பட்டுள்ளது. நன்றி!",
        }.get(lang, f"Done! Scheduled for {d_lbl} ({s_lbl}).")
    if action == "address":
        return {
            "en": f"Done! Your address has been updated (pincode {proposal['pincode']}). Thank you!",
            "hinglish": f"Done! Aapka naya address (pincode {proposal['pincode']}) update ho gaya hai. Dhanyavaad!",
            "hi": f"हो गया! आपका नया पता (पिनकोड {proposal['pincode']}) अपडेट कर दिया गया है। धन्यवाद!",
            "ta": f"முடிந்தது! உங்கள் புதிய முகவரி (பின்கோடு {proposal['pincode']}) புதுப்பிக்கப்பட்டது. நன்றி!",
        }.get(lang, "Done! Address updated.")
    if action == "payment-mode":
        return {
            "en": "Done! Your order is switched to prepaid and our system is sending the payment link shortly. Thank you!",
            "hinglish": "Done! Aapka order prepaid par switch ho gaya hai aur payment link jaldi hi bhej diya jayega. Dhanyavaad!",
            "hi": "हो गया! आपका ऑर्डर प्रीपेड में बदल दिया गया है और पेमेंट लिंक शीघ्र भेज दिया जाएगा। धन्यवाद!",
            "ta": "முடிந்தது! உங்கள் ஆர்டர் prepaid-ஆக மாற்றப்பட்டுள்ளது, கட்டண இணைப்பு விரைவில் வரும். நன்றி!",
        }.get(lang, "Done! Switched to prepaid.")
    return {
        "en": "Done! Your shipment has been marked for cancellation and return. Thank you!",
        "hinglish": "Done! Aapka order cancel aur return (RTO) ke liye update kar diya gaya hai. Dhanyavaad!",
        "hi": "हो गया! आपका ऑर्डर रद्द और वापसी (RTO) के लिए अपडेट कर दिया गया है। धन्यवाद!",
        "ta": "முடிந்தது! உங்கள் ஆர்டர் ரத்து செய்யப்பட்டு திருப்பி அனுப்பப்படுவதாகப் பதிவு செய்யப்பட்டது. நன்றி!",
    }.get(lang, "Done! Return confirmed.")


def noted_pending_reply(lang: str) -> str:
    return {
        "en": "Your request has been noted and queued. Our logistics system is experiencing a brief delay, and we will confirm as soon as it is recorded.",
        "hinglish": "Aapki request note kar li gayi hai. System mein temporary delay hai, confirm hote hi update mil jayega.",
        "hi": "आपका अनुरोध नोट कर लिया गया है। सिस्टम में अस्थायी देरी के कारण रिकॉर्ड होते ही पुष्टि की जाएगी।",
        "ta": "உங்கள் கோரிக்கை பதிவு செய்யப்பட்டுள்ளது. கணினி தாமதம் காரணமாக உறுதிப்படுத்தப்பட்டதும் தெரிவிக்கப்படும்.",
    }.get(lang, "Your request is noted and will be confirmed once recorded.")


def no_promise_reply(lang: str) -> str:
    return {
        "en": "I understand, however I cannot offer any discount or refund on this order. Would you like to schedule a delivery re-attempt, or should we return the order?",
        "hinglish": "Maaf kijiye, main is order par koi discount ya refund offer nahi kar sakta. Kya hum delivery dobara schedule karein ya order return kar dein?",
        "hi": "क्षमा करें, मैं इस ऑर्डर पर कोई छूट या रिफंड नहीं दे सकता। क्या हम डिलीवरी दोबारा शेड्यूल करें या ऑर्डर वापस कर दें?",
        "ta": "மன்னிக்கவும், இந்த ஆர்டருக்கு தள்ளுபடி அல்லது பணம் திரும்ப வழங்க முடியாது. மீண்டும் டெலிவரி செய்யலாமா அல்லது ஆர்டரைத் திருப்பி அனுப்பலாமா?",
    }.get(lang, "I cannot offer a discount or refund. Would you like a re-attempt or return?")


def close_politely_reply(lang: str, ops_contact: str) -> str:
    return {
        "en": f"I am sorry for the inconvenience. I will close this chat now; if you still need help with your order, please reach our support team at {ops_contact}.",
        "hinglish": f"Aapko hui asuvidha ke liye maafi chahte hain. Main yeh chat ab band kar raha hoon; madad ke liye hamari ops team se {ops_contact} par sampark karein.",
        "hi": f"असुविधा के लिए क्षमा चाहते हैं। मैं यह चैट अभी बंद कर रहा हूँ; सहायता के लिए कृपया हमारी सपोर्ट टीम से {ops_contact} पर संपर्क करें।",
        "ta": f"சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை இப்போது முடிக்கிறேன்; உதவி தேவைப்பட்டால் எங்கள் குழுவை {ops_contact} மூலம் தொடர்பு கொள்ளவும்.",
    }.get(lang, f"Sorry for the inconvenience. Contact {ops_contact}.")


def redirect_reply(lang: str) -> str:
    return {
        "en": "I can only assist with your pending shipment delivery. Please let me know your preferred delivery day and slot, updated address, or if you want to cancel.",
        "hinglish": "Main sirf aapki pending delivery mein madad kar sakta hoon. Kripya batayein — naya delivery din/slot dein, address update karein, ya cancel karein?",
        "hi": "मैं केवल आपकी डिलीवरी में सहायता कर सकता हूँ। कृपया बताएं — नया दिन/स्लॉट दें, पता अपडेट करें, या रद्द करें?",
        "ta": "உங்கள் டெலிவரி தொடர்பாக மட்டுமே என்னால் உதவ முடியும். புதிய நாள்/நேரம், முகவரி அல்லது ரத்து செய்ய வேண்டுமா எனத் தெரிவிக்கவும்.",
    }.get(lang, "I can only help with your delivery. How should we proceed?")


def opt_out_reply(lang: str) -> str:
    return {
        "en": "You have been opted out and will not receive any further messages from us.",
        "hinglish": "Aapko opt-out kar diya gaya hai. Ab aapko hamari taraf se koi aur message nahi aayega.",
        "hi": "आपको ऑप्ट-आउट कर दिया गया है। अब आपको हमारी ओर से कोई और संदेश नहीं भेजा जाएगा।",
        "ta": "நீங்கள் opt-out செய்யப்பட்டுள்ளீர்கள். இனி எங்களிடமிருந்து எந்த செய்தியும் வராது.",
    }.get(lang, "You are opted out and will not receive further messages.")


def reminder_reply(lang: str, *, brand: str, awb: str) -> str:
    return {
        "en": f"Friendly reminder regarding your {brand} order ({awb}): please share how you would like us to proceed (new delivery slot, updated address, online payment, or return).",
        "hinglish": f"Aapke {brand} order ({awb}) ke liye reminder: kripya batayein hum aage kya karein (naya slot, updated address, online payment ya return).",
        "hi": f"आपके {brand} ऑर्डर ({awb}) के लिए रिमाइंडर: कृपया बताएं कि आप कैसे आगे बढ़ना चाहते हैं (नया स्लॉट, पता अपडेट, ऑनलाइन भुगतान या वापसी)।",
        "ta": f"உங்கள் {brand} ஆர்டர் ({awb}) குறித்த நினைவூட்டல்: மறு-டெலிவரி நேரம், முகவரி மாற்றம், ஆன்லைன் கட்டணம் அல்லது ரத்து எது வேண்டும் எனத் தெரிவிக்கவும்.",
    }.get(lang, f"Reminder for {brand} order ({awb}). How would you like to proceed?")


def unclear_first_reply(lang: str) -> str:
    return {
        "en": "Sorry, I didn't quite catch that. Could you share a delivery day and slot (morning, afternoon, evening), an updated address with 6-digit pincode, or say cancel / pay online?",
        "hinglish": "Maaf kijiye, main samajh nahi paaya. Kripya delivery din aur slot (subah, dopahar, shaam), poora address (6-digit pincode ke saath), ya online pay / cancel batayein.",
        "hi": "क्षमा करें, मैं समझ नहीं पाया। कृपया डिलीवरी का दिन और स्लॉट (सुबह, दोपहर, शाम), 6 अंकों के पिनकोड के साथ पता, या ऑनलाइन भुगतान / रद्द करने के लिए बताएं।",
        "ta": "மன்னிக்கவும், எனக்குப் புரியவில்லை. டெலிவரி நாள் மற்றும் நேரம், 6 இலக்க பின்கோடுடன் முகவரி, அல்லது ஆன்லைன் கட்டணம் / ரத்து எனத் தெளிவாகக் கூறவும்.",
    }.get(lang, "Sorry, I didn't understand. Please share slot, address, prepaid, or cancel.")


def handoff_reply(lang: str) -> str:
    return {
        "en": "I am connecting this conversation to our operations team so a specialist can assist you shortly.",
        "hinglish": "Main yeh conversation hamari operations team ko forward kar raha hoon — jald hi ek specialist aapki madad karenge.",
        "hi": "मैं यह चैट हमारी ऑपरेशंस टीम को भेज रहा हूँ — जल्द ही एक विशेषज्ञ आपकी सहायता करेंगे।",
        "ta": "இந்த உரையாடலை எங்கள் செயல்பாட்டுக் குழுவிடம் ஒப்படைக்கிறேன் — விரைவில் ஒருவர் உங்களுக்கு உதவுவார்.",
    }.get(lang, "Connecting you to our operations team shortly.")


def already_scheduled_handoff_reply(lang: str) -> str:
    return {
        "en": "A re-attempt is already scheduled for this shipment, so I am routing your change request to our operations team to avoid duplicate bookings.",
        "hinglish": "Is shipment ke liye re-attempt pehle hi schedule ho chuka hai. Double booking se bachne ke liye main aapki request ops team ko bhej raha hoon.",
        "hi": "इस शिपमेंट के लिए पुनः प्रयास पहले ही शेड्यूल हो चुका है। डबल बुकिंग से बचने के लिए मैं आपका अनुरोध ऑप्स टीम को भेज रहा हूँ।",
        "ta": "இந்த ஆர்டருக்கு மறு-டெலிவரி ஏற்கனவே அமைக்கப்பட்டுவிட்டது. இரட்டை பதிவைத் தவிர்க்க உங்கள் கோரிக்கையை செயல்பாட்டுக் குழுவுக்கு அனுப்புகிறேன்.",
    }.get(lang, "A re-attempt is already scheduled; routing your change to our ops team.")

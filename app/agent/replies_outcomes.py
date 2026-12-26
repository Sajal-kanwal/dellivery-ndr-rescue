"""Multilingual payment, RTO confirmation, and completion templates."""

from __future__ import annotations

from datetime import date

from app.dates import format_date_label, format_slot_label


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

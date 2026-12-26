"""Multilingual opening templates by NDR failure reason."""

from __future__ import annotations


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

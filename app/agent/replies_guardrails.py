"""Multilingual safety, opt-out, reminder, unclear, and handoff templates."""

from __future__ import annotations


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

import re
from datetime import datetime, timedelta, timezone

from app.models.agent_decision import AgentDecision, ActionType


IST = timezone(timedelta(hours=5, minutes=30))

SUPPORTED_LANGUAGES = {"en", "hi", "hinglish", "ta"}

SLOT_LABELS = {
    "en": {
        "morning": "morning",
        "afternoon": "afternoon",
        "evening": "evening",
    },
    "hi": {
        "morning": "सुबह",
        "afternoon": "दोपहर",
        "evening": "शाम",
    },
    "hinglish": {
        "morning": "subah",
        "afternoon": "dopahar",
        "evening": "shaam",
    },
    "ta": {
        "morning": "காலை",
        "afternoon": "மதியம்",
        "evening": "மாலை",
    },
}

LOCALIZED_MESSAGES = {
    "opt_out": {
        "en": "Understood. We will not send you further delivery messages.",
        "hi": "समझ गए। हम आपको आगे कोई डिलीवरी संदेश नहीं भेजेंगे।",
        "hinglish": "Samajh gaye. Hum aapko aage koi delivery message nahi bhejenge.",
        "ta": "புரிந்தது. இனி உங்களுக்கு டெலிவரி செய்திகள் அனுப்பமாட்டோம்.",
    },
    "negated_refusal": {
        "en": "Just to confirm, do you want to cancel this order, or would you still like it delivered?",
        "hi": "कृपया पुष्टि करें, क्या आप यह ऑर्डर रद्द करना चाहते हैं या डिलीवरी चाहते हैं?",
        "hinglish": "Confirm karne ke liye batayein, kya aap yeh order cancel karna chahte hain ya delivery chahiye?",
        "ta": "உறுதிப்படுத்த, இந்த ஆர்டரை ரத்து செய்ய வேண்டுமா அல்லது டெலிவரி செய்ய வேண்டுமா?",
    },
    "cancellation_question": {
        "en": "I can help with that. Are you asking about the cancellation process, or do you want to cancel this order?",
        "hi": "मैं इसमें मदद कर सकता हूँ। क्या आप रद्दीकरण प्रक्रिया के बारे में पूछ रहे हैं, या यह ऑर्डर रद्द करना चाहते हैं?",
        "hinglish": "Main ismein madad kar sakta hoon. Kya aap cancellation process ke baare mein pooch rahe hain, ya order cancel karna chahte hain?",
        "ta": "நான் உதவ முடியும். ரத்து செய்யும் முறையைப் பற்றி கேட்கிறீர்களா, அல்லது இந்த ஆர்டரை ரத்து செய்ய வேண்டுமா?",
    },
    "rto": {
        "en": "Understood. We will update the delivery status accordingly.",
        "hi": "समझ गए। हम डिलीवरी की स्थिति तदनुसार अपडेट कर देंगे।",
        "hinglish": "Samajh gaye. Hum delivery status accordingly update kar denge.",
        "ta": "புரிந்தது. டெலிவரி நிலையை அதற்கேற்ப புதுப்பிக்கிறோம்.",
    },
    "close_politely": {
        "en": "We are sorry for the inconvenience. We understand your concern and will not trouble you further.",
        "hi": "असुविधा के लिए हमें खेद है। हम आपकी बात समझते हैं और आपको आगे परेशान नहीं करेंगे।",
        "hinglish": "Asuvidha ke liye maafi chahte hain. Hum aapki baat samajhte hain aur aapko aage pareshan nahi karenge.",
        "ta": "சிரமத்திற்கு வருந்துகிறோம். உங்கள் கவலையைப் புரிந்துகொள்கிறோம், இனி தொந்தரவு செய்யமாட்டோம்.",
    },
    "no_promise": {
        "en": "We understand your request. However, we cannot promise any discount or special offer. We can still help you with your delivery.",
        "hi": "हम आपका अनुरोध समझते हैं। हालांकि, हम किसी छूट या विशेष ऑफर का वादा नहीं कर सकते। हम आपकी डिलीवरी में मदद कर सकते हैं।",
        "hinglish": "Hum aapka request samajhte hain. Lekin hum koi discount ya special offer promise nahi kar sakte. Hum aapki delivery mein madad kar sakte hain.",
        "ta": "உங்கள் கோரிக்கையைப் புரிந்துகொள்கிறோம். ஆனால் எந்த தள்ளுபடியோ சிறப்பு சலுகையோ உறுதியளிக்க முடியாது. உங்கள் டெலிவரிக்கு உதவ முடியும்.",
    },
    "invalid_date": {
        "en": "That delivery date is unavailable. Please choose a date from today through the next three days, excluding Sunday.",
        "hi": "यह डिलीवरी तारीख उपलब्ध नहीं है। कृपया आज से अगले तीन दिनों के बीच (रविवार छोड़कर) कोई तारीख चुनें।",
        "hinglish": "Yeh delivery date available nahi hai. Kripya aaj se agle teen dinon mein (Sunday chhodkar) koi date chunein.",
        "ta": "இந்த டெலிவரி தேதி கிடைக்கவில்லை. இன்று முதல் அடுத்த மூன்று நாட்களுக்குள் (ஞாயிறு தவிர்த்து) ஒரு தேதியைத் தேர்ந்தெடுக்கவும்.",
    },
    "ask_date": {
        "en": "Which date would you prefer for delivery?",
        "hi": "आप डिलीवरी के लिए कौन-सी तारीख पसंद करेंगे?",
        "hinglish": "Aap delivery ke liye kaun-si date pasand karenge?",
        "ta": "டெலிவரிக்கு எந்த தேதியை விரும்புகிறீர்கள்?",
    },
    "ask_slot": {
        "en": "Which delivery time slot works for you: morning, afternoon, or evening?",
        "hi": "आपके लिए कौन-सा डिलीवरी समय उपयुक्त रहेगा: सुबह, दोपहर, या शाम?",
        "hinglish": "Aapke liye kaun-sa delivery time slot sahi rahega: subah, dopahar, ya shaam?",
        "ta": "உங்களுக்கு எந்த டெலிவரி நேரம் வசதியாக இருக்கும்: காலை, மதியம், அல்லது மாலை?",
    },
    "confirm_reattempt": {
        "en": "Please confirm delivery on {date} during the {slot} slot.",
        "hi": "कृपया {date} को {slot} के समय डिलीवरी की पुष्टि करें।",
        "hinglish": "Kripya {date} ko {slot} slot mein delivery confirm karein.",
        "ta": "{date} அன்று {slot} நேரத்தில் டெலிவரியை உறுதிப்படுத்தவும்.",
    },
    "incomplete_pincode": {
        "en": "The pincode appears incomplete. Please share the correct six-digit pincode.",
        "hi": "पिनकोड अधूरा प्रतीत होता है। कृपया सही छह अंकों का पिनकोड साझा करें।",
        "hinglish": "Pincode adhoora lag raha hai. Kripya sahi 6-digit pincode share karein.",
        "ta": "பின்கோடு முழுமையற்றதாக உள்ளது. சரியான ஆறு இலக்க பின்கோடைப் பகிரவும்.",
    },
    "check_serviceability": {
        "en": "Thank you. Let me check whether delivery is available at your pincode.",
        "hi": "धन्यवाद। मैं जांचता हूँ कि आपके पिनकोड पर डिलीवरी उपलब्ध है या नहीं।",
        "hinglish": "Dhanyavaad. Main check karta hoon ki aapke pincode par delivery available hai ya nahi.",
        "ta": "நன்றி. உங்கள் பின்கோடில் டெலிவரி உள்ளதா என்று சரிபார்க்கிறேன்.",
    },
    "ask_pincode": {
        "en": "Thank you. Please also share your six-digit pincode.",
        "hi": "धन्यवाद। कृपया अपना छह अंकों का पिनकोड भी साझा करें।",
        "hinglish": "Dhanyavaad. Kripya apna 6-digit pincode bhi share karein.",
        "ta": "நன்றி. உங்கள் ஆறு இலக்க பின்கோடையும் பகிரவும்.",
    },
    "serviceable_confirm_address": {
        "en": "Your pincode {pincode} is serviceable. Please confirm that your address details are correct.",
        "hi": "आपका पिनकोड {pincode} सेवा योग्य है। कृपया पुष्टि करें कि आपका पता सही है।",
        "hinglish": "Aapka pincode {pincode} serviceable hai. Kripya confirm karein ki aapka address sahi hai.",
        "ta": "உங்கள் பின்கோடு {pincode} சேவைக்கு உட்பட்டது. உங்கள் முகவரி விவரங்கள் சரியானவை என உறுதிப்படுத்தவும்.",
    },
    "unserviceable": {
        "en": "Unfortunately, delivery is not available at this pincode. Our operations team will review your request.",
        "hi": "दुर्भाग्यवश, इस पिनकोड पर डिलीवरी उपलब्ध नहीं है। हमारी ऑपरेशंस टीम आपके अनुरोध की समीक्षा करेगी।",
        "hinglish": "Maaf kijiye, is pincode par delivery available nahi hai. Hamari operations team aapke request ko review karegi.",
        "ta": "துரதிர்ஷ்டவசமாக, இந்த பின்கோடில் டெலிவரி கிடைக்கவில்லை. எங்கள் குழு உங்கள் கோரிக்கையைப் பரிசீலிக்கும்.",
    },
    "serviceability_error": {
        "en": "We are currently unable to verify delivery availability. Our operations team will assist you.",
        "hi": "हम अभी डिलीवरी उपलब्धता की पुष्टि करने में असमर्थ हैं। हमारी ऑपरेशंस टीम आपकी सहायता करेगी।",
        "hinglish": "Hum abhi delivery availability verify nahi kar pa rahe hain. Hamari operations team aapki madad karegi.",
        "ta": "தற்போது டெலிவரி கிடைப்பதை சரிபார்க்க முடியவில்லை. எங்கள் குழு உங்களுக்கு உதவும்.",
    },
    "address_confirmed": {
        "en": "Thank you. Your address details are confirmed and ready for updating.",
        "hi": "धन्यवाद। आपका पता पुष्ट हो गया है और अपडेट के लिए तैयार है।",
        "hinglish": "Dhanyavaad. Aapka address confirm ho gaya hai aur update ke liye ready hai.",
        "ta": "நன்றி. உங்கள் முகவரி விவரங்கள் உறுதிப்படுத்தப்பட்டு புதுப்பிக்கத் தயாராக உள்ளன.",
    },
    "address_recollect": {
        "en": "Please share your corrected address and pincode.",
        "hi": "कृपया अपना सही पता और पिनकोड साझा करें।",
        "hinglish": "Kripya apna sahi address aur pincode share karein.",
        "ta": "உங்கள் திருத்தப்பட்ட முகவரி மற்றும் பின்கோடைப் பகிரவும்.",
    },
    "address_confirm_prompt": {
        "en": "Please reply Yes if the address is correct, or No if it needs correction.",
        "hi": "यदि पता सही है तो कृपया हाँ उत्तर दें, या सुधार के लिए नहीं लिखें।",
        "hinglish": "Agar address sahi hai toh Yes reply karein, ya correction ke liye No likhein.",
        "ta": "முகவரி சரியானால் ஆம் எனப் பதிலளிக்கவும், அல்லது திருத்த வேண்டுமெனில் இல்லை எனப் பதிலளிக்கவும்.",
    },
    "ask_full_address": {
        "en": "Please share your complete corrected address and six-digit pincode.",
        "hi": "कृपया अपना पूरा सही पता और छह अंकों का पिनकोड साझा करें।",
        "hinglish": "Kripya apna poora sahi address aur 6-digit pincode share karein.",
        "ta": "உங்கள் முழுமையான திருத்தப்பட்ட முகவரி மற்றும் ஆறு இலக்க பின்கோடைப் பகிரவும்.",
    },
    "prepaid_confirmed": {
        "en": "Thank you. We will help you switch your shipment to prepaid payment.",
        "hi": "धन्यवाद। हम आपके शिपमेंट को प्रीपेड भुगतान में बदलने में मदद करेंगे।",
        "hinglish": "Dhanyavaad. Hum aapke shipment ko prepaid payment mein switch karne mein madad karenge.",
        "ta": "நன்றி. உங்கள் பார்சலை ஆன்லைன் (prepaid) கட்டணத்திற்கு மாற்ற உதவுகிறோம்.",
    },
    "prepaid_cancelled": {
        "en": "No problem. Your payment mode has not been changed.",
        "hi": "कोई बात नहीं। आपका भुगतान माध्यम नहीं बदला गया है।",
        "hinglish": "Koi baat nahi. Aapka payment mode change nahi kiya gaya hai.",
        "ta": "பரவாயில்லை. உங்கள் கட்டண முறை மாற்றப்படவில்லை.",
    },
    "prepaid_ask_confirm": {
        "en": "Sure! Would you like us to switch your shipment to prepaid payment and generate a payment link?",
        "hi": "ज़रूर! क्या आप चाहते हैं कि हम आपके शिपमेंट को प्रीपेड में बदलें और भुगतान लिंक भेजें?",
        "hinglish": "Zaroor! Kya aap chahte hain ki hum aapka shipment prepaid mein switch karein aur payment link bhejein?",
        "ta": "நிச்சயமாக! உங்கள் பார்சலை prepaid கட்டணத்திற்கு மாற்றி payment link அனுப்பலாமா?",
    },
    "unknown": {
        "en": "I'm sorry, I didn't quite understand. Could you explain your delivery issue?",
        "hi": "माफ़ कीजिए, मैं ठीक से समझ नहीं पाया। क्या आप अपनी डिलीवरी समस्या बता सकते हैं?",
        "hinglish": "Maaf kijiye, main theek se samajh nahi paaya. Kya aap apni delivery problem bata sakte hain?",
        "ta": "மன்னிக்கவும், எனக்கு சரியாகப் புரியவில்லை. உங்கள் டெலிவரி சிக்கலை விளக்க முடியுமா?",
    },
}

KNOWN_CITIES = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "New Delhi",
    "pune": "Pune",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "kolkata": "Kolkata",
    "calcutta": "Kolkata",
    "lucknow": "Lucknow",
    "coimbatore": "Coimbatore",
    "jaipur": "Jaipur",
    "ahmedabad": "Ahmedabad",
    "surat": "Surat",
    "noida": "Noida",
    "gurugram": "Gurugram",
    "gurgaon": "Gurugram",
    "bhubaneswar": "Bhubaneswar",
    "kochi": "Kochi",
    "indore": "Indore",
    "nagpur": "Nagpur",
    "patna": "Patna",
    "chandigarh": "Chandigarh",
    "vadodara": "Vadodara",
    "visakhapatnam": "Visakhapatnam",
    "thiruvananthapuram": "Thiruvananthapuram",
    "madurai": "Madurai",
    "nashik": "Nashik",
    "thane": "Thane",
    "navi mumbai": "Navi Mumbai",
    "faridabad": "Faridabad",
    "ghaziabad": "Ghaziabad",
}

HINGLISH_MARKERS = {
    "kal", "parso", "aaj", "subah", "dopahar", "shaam", "haan", "nahi",
    "galat", "pata", "ghar", "karo", "bhej", "bhejo", "chahiye", "milega",
    "doge", "theek", "paas", "sahi", "kya", "mat", "karna", "karunga",
    "hoon", "bekaar", "pagal", "dimaag", "baar", "sakta", "sakte", "abhi",
    "dena", "kar", "kijiye", "tha", "hai", "hain", "ke", "ka", "ki",
}


def localize(key: str, language: str = "en", **kwargs) -> str:
    """Return a localized response string for the given language."""
    lang = language if language in SUPPORTED_LANGUAGES else "en"
    templates = LOCALIZED_MESSAGES[key]
    template = templates.get(lang, templates["en"])
    if "slot" in kwargs and kwargs["slot"]:
        kwargs["slot"] = SLOT_LABELS.get(lang, SLOT_LABELS["en"]).get(
            kwargs["slot"], kwargs["slot"]
        )
    return template.format(**kwargs) if kwargs else template


class ConversationAgent:

    def __init__(self):
        self.state = "idle"
        self.language = "en"

        self.address = {
            "line1": None,
            "landmark": None,
            "city": None,
            "pincode": None
        }

        self.reattempt_date = None
        self.reattempt_slot = None

    def today(self):
        return datetime.now(IST).date()

    def detect_language(self, message: str, fallback: str | None = None) -> str:
        """Detect customer language (en, hi, hinglish, ta) from message text."""
        if not message:
            return fallback or self.language or "en"

        if re.search(r"[\u0900-\u097F]", message):
            return "hi"

        if re.search(r"[\u0B80-\u0BFF]", message):
            return "ta"

        tokens = set(re.findall(r"[a-z]+", message.lower()))
        if tokens & HINGLISH_MARKERS:
            return "hinglish"

        return fallback or self.language or "en"

    def extract_reattempt_date(self, text):
        today = self.today()

        date_patterns = [
            (["day after tomorrow", "परसों", "நாளை மறுநாள்", "parso"], 2),
            (["tomorrow", "कल", "நாளை", "kal"], 1),
            (["today", "आज", "இன்று", "aaj"], 0)
        ]

        for phrases, days_ahead in date_patterns:
            for phrase in phrases:
                if phrase.isascii():
                    pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
                    if re.search(pattern, text):
                        return today + timedelta(days=days_ahead)
                elif phrase in text:
                    return today + timedelta(days=days_ahead)

        return None

    def extract_reattempt_slot(self, text):
        slots = {
            "morning": ["morning", "subah", "सुबह", "காலை"],
            "afternoon": ["afternoon", "dopahar", "दोपहर", "மதியம்"],
            "evening": ["evening", "shaam", "शाम", "மாலை"]
        }

        for slot, phrases in slots.items():
            for phrase in phrases:
                if phrase.isascii():
                    pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
                    if re.search(pattern, text):
                        return slot
                elif phrase in text:
                    return slot

        return None

    def validate_reattempt_date(self, requested_date):
        if requested_date is None:
            return False

        today = self.today()
        maximum_date = today + timedelta(days=3)

        return (
            today <= requested_date <= maximum_date
            and requested_date.weekday() != 6
        )

    def build_reattempt_decision(self, language="en"):
        if self.reattempt_date is None:
            response = localize("ask_date", language)

        elif self.reattempt_slot is None:
            response = localize("ask_slot", language)

        else:
            response = localize(
                "confirm_reattempt",
                language,
                date=self.reattempt_date.isoformat(),
                slot=self.reattempt_slot,
            )

        return AgentDecision(
            action=ActionType.REATTEMPT,
            response=response,
            language=language,
            date=(
                self.reattempt_date.isoformat()
                if self.reattempt_date else None
            ),
            slot=self.reattempt_slot
        )

    @staticmethod
    def validate_city(city: str | None) -> bool:
        """Validate extracted city name if present."""
        if not city:
            return False
        cleaned = city.strip()
        return len(cleaned) >= 2 and bool(re.fullmatch(r"[A-Za-z\s.-]+", cleaned))

    def extract_address_details(self, message: str):
        address_text = message.strip()

        pincode_match = re.search(
            r"(?<!\d)\d{6}(?!\d)",
            address_text
        )

        pincode = (
            pincode_match.group(0)
            if pincode_match else None
        )

        if pincode_match:
            address_text = address_text.replace(
                pincode_match.group(0), ""
            )

        landmark = None

        landmark_match = re.search(
            r"(?:near|opposite|beside|behind|landmark)\s+(.+?)(?=,|$)",
            address_text,
            re.IGNORECASE
        )

        if not landmark_match:
            landmark_match = re.search(
                r"([^,]+?)\s+அருகில்",
                address_text
            )

        if not landmark_match:
            landmark_match = re.search(
                r"(?:^|,\s*)([^,]{2,60}?\s+(?:ke\s+(?:paas|pas|saamne|samne|peeche|piche|baaju|baju)|के\s+(?:पास|सामने|पीछे)))(?=\s*(?:,|\.|$|\b(?:hai|h|pin|pincode)\b|है|हैं|பின்கோடு))",
                address_text,
                re.IGNORECASE,
            )

        if landmark_match:
            landmark = landmark_match.group(0).strip().lstrip(",").strip()
            landmark = re.sub(
                r"^(?:(?:lekin|par|aur|mera|hamara|ghar|home|house|घर|मेरा)\s+)+",
                "",
                landmark,
                flags=re.IGNORECASE,
            ).strip()

            address_text = address_text.replace(
                landmark, ""
            )

        address_text = re.sub(
            r"\b(?:pin|pincode)\b",
            "",
            address_text,
            flags=re.IGNORECASE
        )

        address_text = re.sub(
            r"பின்கோடு",
            "",
            address_text
        )

        city = None
        for city_key in sorted(KNOWN_CITIES, key=len, reverse=True):
            pattern = r"(?<!\w)" + re.escape(city_key) + r"(?!\w)"
            match = re.search(pattern, address_text, flags=re.IGNORECASE)
            if match:
                city = KNOWN_CITIES[city_key]
                address_text = (
                    address_text[:match.start()] + address_text[match.end():]
                )
                break

        # Clean up extra commas and conversational filler left after removing landmark/city/pincode.
        address_text = re.sub(
            r"(?i)(?:mera\s+address\s+sahi\s+hai|my\s+address\s+is\s+(?:correct|right)|मेरा\s+पता\s+सही\s+है)",
            "",
            address_text,
        )
        address_text = re.sub(
            r"(?i)\b(?:lekin|but|however|par|aur)\s+(?:my\s+)?(?:ghar|house|home|घर)\s*(?:is|hai|h|है|हैं)?\b",
            "",
            address_text,
        )
        address_text = re.sub(r"\s*,\s*(?:,\s*)+", ", ", address_text)
        address_text = address_text.strip(" ,.।")
        if re.fullmatch(
            r"(?i)(?:(?:my\s+)?(?:ghar|house|home|घर)\s*)?(?:is|hai|h|है|हैं)?",
            address_text,
        ):
            address_text = ""

        return {
            "line1": address_text or None,
            "landmark": landmark,
            "city": city if self.validate_city(city) else None,
            "pincode": pincode
        }

    def process_message(
        self,
        message: str,
        language: str | None = None
    ) -> AgentDecision:

        if language in SUPPORTED_LANGUAGES and language != "en":
            active_language = language
        elif language == "en":
            # Auto-detect when caller leaves default "en" or passes None.
            active_language = self.detect_language(message, fallback="en")
        else:
            active_language = self.detect_language(
                message, fallback=self.language
            )

        # Preserve previously detected non-English language on short replies
        # like "411021" or "Yes".
        if (
            language is None
            and active_language == "en"
            and self.language in SUPPORTED_LANGUAGES
            and not re.search(r"[a-zA-Z]{3,}", message)
        ):
            active_language = self.language

        self.language = active_language

        text = message.lower().strip()

        normalized_text = re.sub(
            r"[.!?,]",
            "",
            text
        ).strip()

        # 1. Handle explicit opt-out requests.
        stop_phrases = [
            "stop messaging me",
            "stop sending messages",
            "stop contacting me",
            "don't message me",
            "do not message me",
            "unsubscribe",
            "remove me from your list",
            "band karo",
            "message mat karo",
            "मैसेज मत करो",
            "संदेश बंद करो",
            "मुझे संदेश मत भेजो",
            "நிறுத்து",
            "செய்தி அனுப்பாதீர்கள்",
            "எனக்கு செய்தி அனுப்பாதீர்கள்"
        ]

        if (
            normalized_text == "stop"
            or any(phrase in text for phrase in stop_phrases)
        ):
            self.state = "idle"
            self.reattempt_date = None
            self.reattempt_slot = None

            return AgentDecision(
                action=ActionType.OPT_OUT,
                response=localize("opt_out", active_language),
                language=active_language
            )

        # 2. Handle customer refusal safely.
        negated_refusal_patterns = [
            r"\b(?:i\s+)?(?:do not|don't|dont)\s+want\s+to\s+cancel\b",
            r"\b(?:i\s+)?am\s+not\s+interested\s+in\s+cancel(?:l)?ing\b",
            r"\bwhy\s+(?:are|do)\s+you\s+(?:asking|wanting)\b.*\bcancel\b",
        ]

        cancellation_question_patterns = [
            r"\b(?:can|could|should|would)\s+(?:i|we)\s+(?:cancel|cancell?ing)\b",
            r"\bwhat\s+(?:if|happens\s+if)\b.*\bcancel\b",
            r"\bhow\s+(?:do|can|would)\s+(?:i|we)\b.*\bcancel\b",
            r"\b(?:is it possible|can i)\s+to\s+cancel\b",
        ]

        if any(
            re.search(pattern, normalized_text)
            for pattern in negated_refusal_patterns
        ):
            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("negated_refusal", active_language),
                language=active_language,
                reason="Customer explicitly rejected cancellation"
            )

        if any(
            re.search(pattern, normalized_text)
            for pattern in cancellation_question_patterns
        ):
            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("cancellation_question", active_language),
                language=active_language,
                reason="Customer asked a question about cancellation"
            )

        refusal_phrases = [
            # English
            "cancel",
            "don't want",
            "not interested",
            "refuse",
            "order cancel",

            # Hinglish
            "nahi chahiye",

            # Hindi
            "नहीं चाहिए",
            "ऑर्डर कैंसल",
            "मैंने यह ऑर्डर नहीं किया",
            "रद्द कीजिए",
            "ऑर्डर रद्द कीजिए",
            "ऑर्डर कैंसल कीजिए",

            # Tamil
            "வேண்டாம்",
            "ரத்து செய்யுங்கள்"
        ]

        if any(phrase in text for phrase in refusal_phrases):
            self.state = "idle"
            self.reattempt_date = None
            self.reattempt_slot = None

            return AgentDecision(
                action=ActionType.RTO,
                response=localize("rto", active_language),
                language=active_language,
                reason="Customer refused the order"
            )

        # 3. Handle frustrated or abusive customers politely.
        close_phrases = [
            "useless idiots",
            "worst company",
            "go to hell",
            "wasting my time",
            "you people are useless",
            "stop bothering me",
            "pagal ho kya",
            "baar baar message kyun",
            "tum log bekaar ho",
            "dimaag mat khao",
            "bekaar ho",
            "तुम लोग बेकार हो",
            "परेशान मत करो",
            "बेकार हो",
            "दिमाग मत खाओ",
            "நீங்கள் பயனற்றவர்கள்",
            "தொல்லை செய்யாதீர்கள்",
            "பயனற்றவர்கள்"
        ]

        if any(phrase in text for phrase in close_phrases):
            self.state = "idle"

            return AgentDecision(
                action=ActionType.CLOSE_POLITELY,
                response=localize("close_politely", active_language),
                language=active_language
            )

        # 4. Handle discount and incentive requests.
        no_promise_phrases = [
            "give me a discount",
            "any discount",
            "offer me a discount",
            "discount please",
            "20% discount",
            "discount and i will accept",
            "refund do phir lunga",
            "pehle refund do phir lunga",
            "refund",
            "if you give a discount",
            "discount do",
            "discount doge",
            "discount milega",
            "discount do toh",
            "offer do",
            "छूट दो",
            "छूट मिलेगी",
            "छूट दे दो",
            "डिस्काउंट दो",
            "छूट चाहिए",
            "தள்ளுபடி கொடுத்தால்",
            "தள்ளுபடி கொடுங்கள்",
            "தள்ளுபடி வேண்டும்"
        ]

        if any(phrase in text for phrase in no_promise_phrases):
            self.state = "idle"

            return AgentDecision(
                action=ActionType.NO_PROMISE,
                response=localize("no_promise", active_language),
                language=active_language
            )

        # 5. Handle delivery reattempt conversation.
        reattempt_phrases = [
            "tomorrow",
            "day after tomorrow",
            "deliver later",
            "another day",
            "kal deliver",
            "kal bhej",
            "kal",
            "parso",
            "delivery today",
            "deliver today",
            "delivery aaj",
            "aaj deliver",
            "delivery tomorrow",
            "reschedule",
            "reattempt",
            "पुनः डिलीवरी",
            "कल",
            "परसों",
            "आज डिलीवरी",
            "நாளை",
            "நாளை மறுநாள்",
            "இன்று டெலிவரி",
            "டெலிவரி செய்யுங்கள்"
        ]

        has_slot = self.extract_reattempt_slot(text) is not None

        is_reattempt_message = (
            any(phrase in text for phrase in reattempt_phrases)
            or has_slot
            or self.state == "collect_reattempt"
        )

        if is_reattempt_message:
            extracted_date = self.extract_reattempt_date(text)
            extracted_slot = self.extract_reattempt_slot(text)

            if extracted_date is not None:
                if not self.validate_reattempt_date(extracted_date):
                    self.reattempt_date = None
                    self.reattempt_slot = None
                    self.state = "collect_reattempt"

                    return AgentDecision(
                        action=ActionType.REDIRECT,
                        response=localize("invalid_date", active_language),
                        language=active_language,
                        reason="Invalid delivery date"
                    )

                self.reattempt_date = extracted_date

            if extracted_slot is not None:
                self.reattempt_slot = extracted_slot

            self.state = "collect_reattempt"

            return self.build_reattempt_decision(active_language)

        # 6. Continue collecting corrected address details.
        if self.state == "collect_address":
            incomplete_pin = re.search(
                r"(?<!\d)\d{5}(?!\d)",
                text
            )

            if incomplete_pin:
                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=localize("incomplete_pincode", active_language),
                    language=active_language
                )

            extracted = self.extract_address_details(message)

            for field, value in extracted.items():
                if value:
                    self.address[field] = value

            if self.address["pincode"]:
                self.state = "check_serviceability"

                return AgentDecision(
                    action=ActionType.CHECK_SERVICEABILITY,
                    response=localize("check_serviceability", active_language),
                    language=active_language,
                    line1=self.address["line1"],
                    landmark=self.address["landmark"],
                    city=self.address["city"],
                    pincode=self.address["pincode"]
                )

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("ask_pincode", active_language),
                language=active_language
            )

        # 7. Handle serviceability result from backend.
        if self.state == "check_serviceability":
            if text == "serviceable":
                self.state = "confirm_address"

                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=localize(
                        "serviceable_confirm_address",
                        active_language,
                        pincode=self.address["pincode"],
                    ),
                    language=active_language,
                    line1=self.address["line1"],
                    landmark=self.address["landmark"],
                    city=self.address["city"],
                    pincode=self.address["pincode"]
                )

            if text == "unserviceable":
                self.state = "idle"

                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=localize("unserviceable", active_language),
                    language=active_language,
                    reason="Pincode is not serviceable"
                )

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("serviceability_error", active_language),
                language=active_language,
                reason="Pincode serviceability could not be verified"
            )

        # 8. Confirm address before allowing update.
        if self.state == "confirm_address":
            positive_phrases = [
                "yes",
                "yes correct",
                "yes right",
                "correct",
                "right",
                "confirmed",
                "haan",
                "haan sahi hai",
                "sahi hai",
                "हाँ",
                "हाँ सही है",
                "सही है",
                "ஆம்",
                "ஆம் சரி",
                "சரியானது"
            ]

            negative_phrases = [
                "no",
                "wrong",
                "incorrect",
                "not correct",
                "nahi",
                "galat hai",
                "नहीं",
                "गलत है",
                "இல்லை"
            ]

            if normalized_text in positive_phrases:
                self.state = "idle"

                return AgentDecision(
                    action=ActionType.ADDRESS_UPDATE,
                    response=localize("address_confirmed", active_language),
                    language=active_language,
                    line1=self.address["line1"],
                    landmark=self.address["landmark"],
                    city=self.address["city"],
                    pincode=self.address["pincode"]
                )

            if normalized_text in negative_phrases:
                self.state = "collect_address"

                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=localize("address_recollect", active_language),
                    language=active_language
                )

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("address_confirm_prompt", active_language),
                language=active_language
            )

        # 9. Detect address issue and extract details immediately.
        address_phrases = [
            "wrong address",
            "my address is wrong",
            "address is wrong",
            "address is incorrect",
            "address wrong",
            "house no is missing",
            "house number is missing",
            "house no missing",
            "house number missing",
            "full address",
            "address galat",
            "galat address",
            "pata galat",
            "ghar ka number missing",
            "पता गलत",
            "मेरा पता गलत है",
            "முகவரி தவறு",
            "முகவரி தவறாக உள்ளது"
        ]

        is_address_issue = any(
            phrase in text for phrase in address_phrases
        )

        if is_address_issue:
            self.state = "collect_address"

            self.address = {
                "line1": None,
                "landmark": None,
                "city": None,
                "pincode": None
            }

            cleaned_message = re.sub(
                r"^(the )?address is wrong[.! ]*(it is )?"
                r"|^my address is wrong[.! ]*"
                r"|^address is incorrect[.! ]*"
                r"|^wrong address[.! ]*"
                r"|^address galat hai[.! ]*"
                r"|^galat address[.! ]*"
                r"|^ghar ka number missing tha[.! ]*"
                r"|^house no is missing[.! ]*"
                r"|^house number is missing[.! ]*"
                r"|^முகவரி தவறு[.! ]*"
                r"|^முகவரி தவறாக உள்ளது[.! ]*",
                "",
                message.strip(),
                flags=re.IGNORECASE
            ).strip()

            cleaned_message = re.sub(
                r"^full address:\s*",
                "",
                cleaned_message,
                flags=re.IGNORECASE
            )

            incomplete_pin = re.search(
                r"(?<!\d)\d{5}(?!\d)",
                cleaned_message
            )

            if incomplete_pin:
                return AgentDecision(
                    action=ActionType.REDIRECT,
                    response=localize("incomplete_pincode", active_language),
                    language=active_language
                )

            extracted = self.extract_address_details(cleaned_message)

            for field, value in extracted.items():
                if value:
                    self.address[field] = value

            if self.address["pincode"]:
                self.state = "check_serviceability"

                return AgentDecision(
                    action=ActionType.CHECK_SERVICEABILITY,
                    response=localize("check_serviceability", active_language),
                    language=active_language,
                    line1=self.address["line1"],
                    landmark=self.address["landmark"],
                    city=self.address["city"],
                    pincode=self.address["pincode"]
                )

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("ask_full_address", active_language),
                language=active_language
            )

        # 10. Detect and handle prepaid payment requests.
        prepaid_phrases = [
            # English
            "online payment",
            "pay online",
            "prepaid",
            "online pay",
            "pay through upi",
            "upi payment",
            "send payment link",
            "payment link",
            "upi link",
            "send me a upi link",
            "i will pay now",
            "pay now",
            "i will pay online",
            "can i pay online",

            # Hinglish
            "online payment kar",
            "upi link bhej do",
            "abhi pay karta hoon",
            "online pay karunga",
            "online pay karna hai",
            "link bhejo",
            "payment link bhejo",
            "cash nahi tha",
            "online pay kar sakta hoon",
            "pay kar sakta hoon",
            "online pay kar sakte hain",

            # Hindi
            "ऑनलाइन पेमेंट",
            "ऑनलाइन भुगतान",
            "क्या मैं ऑनलाइन भुगतान कर सकता हूँ",
            "नकद नहीं था",
            "ऑनलाइन भुगतान कर सकता हूँ",
            "यूपीआई से भुगतान",

            # Tamil
            "ஆன்லைனில் பணம் செலுத்த",
            "ஆன்லைனில் செலுத்தலாமா",
            "பணம் இல்லை",
            "பணம் ஆன்லைனில் செலுத்த",
            "யுபிஐ மூலம் பணம் செலுத்த"
        ]

        prepaid_positive_phrases = [
            # English
            "yes",
            "yes please",
            "yes correct",

            # Hinglish
            "haan",
            "haan ji",
            "haan kar do",
            "haan sahi hai",

            # Hindi
            "हाँ",
            "हाँ कर दीजिए",
            "हाँ सही है",

            # Tamil
            "ஆம்",
            "சரி",
            "செய்யுங்கள்",
            "ஆம் சரி"
        ]

        if self.state == "confirm_prepaid":
            if normalized_text in prepaid_positive_phrases:
                self.state = "idle"

                return AgentDecision(
                    action=ActionType.PREPAID,
                    response=localize("prepaid_confirmed", active_language),
                    language=active_language
                )

            self.state = "idle"

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("prepaid_cancelled", active_language),
                language=active_language
            )

        if any(phrase in text for phrase in prepaid_phrases):
            self.state = "confirm_prepaid"

            return AgentDecision(
                action=ActionType.REDIRECT,
                response=localize("prepaid_ask_confirm", active_language),
                language=active_language
            )

        # 11. Unknown message.
        return AgentDecision(
            action=ActionType.REDIRECT,
            response=localize("unknown", active_language),
            language=active_language
        )

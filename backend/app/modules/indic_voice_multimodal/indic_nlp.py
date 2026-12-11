from __future__ import annotations

import re
from dataclasses import dataclass

SUPPORTED_INDIC_LANGUAGES: list[dict[str, object]] = [
    {
        "code": "en",
        "locale": "en-IN",
        "name": "English",
        "native_name": "English (India)",
        "script": "latin",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "en",
        "sarvam_code": "en-IN",
    },
    {
        "code": "hi",
        "locale": "hi-IN",
        "name": "Hindi",
        "native_name": "हिन्दी",
        "script": "devanagari",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "hi",
        "sarvam_code": "hi-IN",
    },
    {
        "code": "hinglish",
        "locale": "hi-IN",
        "name": "Hinglish",
        "native_name": "Hinglish (Code-Mixed)",
        "script": "mixed",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "hi",
        "sarvam_code": "hi-IN",
    },
    {
        "code": "mr",
        "locale": "mr-IN",
        "name": "Marathi",
        "native_name": "मराठी",
        "script": "devanagari",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "mr",
        "sarvam_code": "mr-IN",
    },
    {
        "code": "ta",
        "locale": "ta-IN",
        "name": "Tamil",
        "native_name": "தமிழ்",
        "script": "tamil",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "ta",
        "sarvam_code": "ta-IN",
    },
    {
        "code": "te",
        "locale": "te-IN",
        "name": "Telugu",
        "native_name": "తెలుగు",
        "script": "telugu",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "te",
        "sarvam_code": "te-IN",
    },
    {
        "code": "bn",
        "locale": "bn-IN",
        "name": "Bengali",
        "native_name": "বাংলা",
        "script": "bengali",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "bn",
        "sarvam_code": "bn-IN",
    },
    {
        "code": "gu",
        "locale": "gu-IN",
        "name": "Gujarati",
        "native_name": "ગુજરાતી",
        "script": "gujarati",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "gu",
        "sarvam_code": "gu-IN",
    },
    {
        "code": "kn",
        "locale": "kn-IN",
        "name": "Kannada",
        "native_name": "ಕನ್ನಡ",
        "script": "kannada",
        "asr_supported": True,
        "tts_supported": True,
        "bhashini_code": "kn",
        "sarvam_code": "kn-IN",
    },
]

SUPPORTED_LANGUAGE_CODES = {str(lang["code"]) for lang in SUPPORTED_INDIC_LANGUAGES}
LANG_BY_CODE = {str(lang["code"]): lang for lang in SUPPORTED_INDIC_LANGUAGES}

HINGLISH_MARKERS = {
    "mujhe",
    "chahiye",
    "dikhao",
    "dikha",
    "dikhaiye",
    "ke neeche",
    "se kam",
    "rupaiye",
    "rupaye",
    "mera",
    "meri",
    "kahan",
    "hai",
    "karo",
    "karna",
    "joota",
    "joote",
    "kapde",
    "sasta",
    "achha",
    "accha",
    "batao",
    "dikhana",
    "add karo",
}

MARATHI_DEVANAGARI_MARKERS = ("मला", "हवे", "पाहिजे", "दाखवा", "रुपयांपर्यंत", "आहे", "माझी")

# Deterministic shopping lexicon mappings (never alter brand/merchant names!)
INDIC_PHRASE_MAPPINGS: list[tuple[str, str]] = [
    # Hindi Devanagari shopping phrases
    ("रनिंग शूज", "running shoes"),
    ("रनिंग जूते", "running shoes"),
    ("जूते", "shoes"),
    ("शूज", "shoes"),
    ("हेडफोन", "headphones"),
    ("इयरबड्स", "earbuds"),
    ("कुर्ता", "kurta"),
    ("जींस", "jeans"),
    ("साइज", "size"),
    ("के नीचे", "under"),
    ("से कम", "under"),
    ("तक", "under"),
    ("रुपये", ""),
    ("रुपए", ""),
    ("कार्ट में डालो", "add to cart"),
    ("मेरा ऑर्डर कहाँ है", "where is my order"),
    ("ऑर्डर स्टेटस", "order status"),
    ("दिखाओ", "show"),
    ("चाहिए", "need"),
    ("मुझे", "I"),
    # Marathi Devanagari shopping phrases
    ("रनिंग शूज", "running shoes"),
    ("बूट", "shoes"),
    ("च्या खाली", "under"),
    ("मला", "I"),
    ("हवे आहेत", "need"),
    ("पाहिजे", "need"),
    ("दाखवा", "show"),
    ("रुपयांपर्यंत", "under"),
    # Tamil shopping phrases
    ("ரன்னிங் ஷூ", "running shoes"),
    ("ஷூ", "shoes"),
    ("கீழ்", "under"),
    ("காட்டு", "show"),
    ("வேண்டும்", "need"),
    # Telugu shopping phrases
    ("రన్నింగ్ షూస్", "running shoes"),
    ("షూస్", "shoes"),
    ("లోపు", "under"),
    ("చూపించు", "show"),
    # Bengali shopping phrases
    ("রানিং শুজ", "running shoes"),
    ("জুতো", "shoes"),
    ("এর নিচে", "under"),
    ("দেখাও", "show"),
    # Gujarati shopping phrases
    ("રનિંગ શૂઝ", "running shoes"),
    ("શૂઝ", "shoes"),
    ("ની નીચે", "under"),
    ("બતાવો", "show"),
    # Kannada shopping phrases
    ("ರನ್ನಿಂಗ್ ಶೂಸ್", "running shoes"),
    ("ಶೂಸ್", "shoes"),
    ("ಒಳಗೆ", "under"),
    ("ತೋರಿಸಿ", "show"),
    # Hinglish Romanized phrases
    ("ke neeche", "under"),
    ("ke niche", "under"),
    ("se kam", "under"),
    ("tak ke", "under"),
    ("dikhao", "show"),
    ("dikhaiye", "show"),
    ("chahiye", "need"),
    ("mujhe", "I"),
    ("mera order kahan hai", "where is my order"),
    ("cart me daalo", "add to cart"),
    ("cart mein daalo", "add to cart"),
    ("add karo", "add to cart"),
    ("joote", "shoes"),
    ("joota", "shoes"),
]

RESPONSE_PREAMBLES: dict[str, str] = {
    "en": "",
    "hi": "[हिन्दी उत्तर] ",
    "hinglish": "[Hinglish Response] ",
    "mr": "[मराठी उत्तर] ",
    "ta": "[தமிழ் பதில்] ",
    "te": "[తెలుగు సమాధానం] ",
    "bn": "[বাংলা উত্তর] ",
    "gu": "[ગુજરાતી જવાબ] ",
    "kn": "[ಕನ್ನಡ ಉತ್ತರ] ",
}


@dataclass(frozen=True)
class IndicNormalizationResult:
    original_text: str
    normalized_text: str
    detected_language: str
    detected_locale: str
    detected_script: str
    is_code_mixed: bool
    preserved_entities: list[str]


def normalize_language_code(lang: str | None) -> str:
    if not lang:
        return "en"
    low = lang.strip().lower()
    if low in SUPPORTED_LANGUAGE_CODES:
        return low
    prefix = low.split("-")[0]
    if prefix in SUPPORTED_LANGUAGE_CODES:
        return prefix
    return "en"


def detect_indic_language(text: str, hint_language: str | None = None) -> tuple[str, str, bool]:
    """Detect language code, script, and code-mixed status across all 9 supported languages."""
    cleaned = text.strip()
    has_latin = any("a" <= ch.lower() <= "z" for ch in cleaned)
    has_devanagari = any("\u0900" <= ch <= "\u097f" for ch in cleaned)
    has_bengali = any("\u0980" <= ch <= "\u09ff" for ch in cleaned)
    has_gujarati = any("\u0a80" <= ch <= "\u0aff" for ch in cleaned)
    has_tamil = any("\u0b80" <= ch <= "\u0bff" for ch in cleaned)
    has_telugu = any("\u0c00" <= ch <= "\u0c7f" for ch in cleaned)
    has_kannada = any("\u0c80" <= ch <= "\u0cff" for ch in cleaned)

    if has_tamil:
        return "ta", "mixed" if has_latin else "tamil", has_latin
    if has_telugu:
        return "te", "mixed" if has_latin else "telugu", has_latin
    if has_bengali:
        return "bn", "mixed" if has_latin else "bengali", has_latin
    if has_gujarati:
        return "gu", "mixed" if has_latin else "gujarati", has_latin
    if has_kannada:
        return "kn", "mixed" if has_latin else "kannada", has_latin
    if has_devanagari:
        if any(m in cleaned for m in MARATHI_DEVANAGARI_MARKERS) or (
            hint_language and normalize_language_code(hint_language) == "mr"
        ):
            return "mr", "mixed" if has_latin else "devanagari", has_latin
        return "hi", "mixed" if has_latin else "devanagari", has_latin

    lowered = cleaned.lower()
    words = set(re.findall(r"[a-z]+", lowered))
    if any(m in lowered if " " in m else m in words for m in HINGLISH_MARKERS):
        return "hinglish", "mixed", True

    if hint_language:
        norm_hint = normalize_language_code(hint_language)
        if norm_hint == "hinglish":
            return "hinglish", "mixed", True
        return norm_hint, str(LANG_BY_CODE[norm_hint]["script"]), False

    return "en", "latin", False


def normalize_indic_utterance(
    text: str,
    *,
    hint_language: str | None = None,
) -> IndicNormalizationResult:
    """Normalize speech/text across 9 Indic languages while preserving brands, sizes & prices."""
    original = re.sub(r"\s+", " ", text).strip()
    detected_lang, script, is_code_mixed = detect_indic_language(
        original, hint_language=hint_language
    )

    # Extract key commerce tokens to guarantee preservation
    preserved: list[str] = []
    entity_pattern = (
        r"\b(Nike|Adidas|Puma|Campus|Skechers|Sony|boAt|OnePlus|Prestige|"
        r"Milton|Fabindia|Biba|Levi's|UK\s*\d{1,2}|size\s*\d{1,2}|₹?\d[\d,]*)\b"
    )
    for m in re.finditer(entity_pattern, original, flags=re.IGNORECASE):
        tok = m.group(0).strip()
        if tok not in preserved:
            preserved.append(tok)

    # Normalize postpositional Indian number + "ke neeche / के नीचे" patterns -> "under <amount>"
    working = original
    price_ceiling_pattern = (
        r"(?:₹|rs\.?|inr)?\s*([\d,]+)\s*"
        r"(?:रुपये|रुपए|रुपयांपर्यंत|rupaye|rupaiye)?\s*"
        r"(?:के नीचे|से कम|तक|च्या खाली|ke neeche|ke niche|se kam|"
        r"లోపు|கீழ்|এর নিচে|ની નીચે|ಒಳಗೆ)"
    )
    working = re.sub(
        price_ceiling_pattern,
        r"under \1",
        working,
        flags=re.IGNORECASE,
    )

    for src, dst in INDIC_PHRASE_MAPPINGS:
        working = re.sub(re.escape(src), dst, working, flags=re.IGNORECASE)

    # Normalize Hindi/Indic numeral digits (०-९) to ASCII digits
    dev_digits = str.maketrans("०१२३४५६७८९", "0123456789")
    working = working.translate(dev_digits)
    working = re.sub(r"\s+", " ", working).strip()

    # Keep original fallback if stripping emptied text
    if not working:
        working = original

    locale = str(LANG_BY_CODE.get(detected_lang, LANG_BY_CODE["en"])["locale"])
    return IndicNormalizationResult(
        original_text=original,
        normalized_text=working,
        detected_language=detected_lang,
        detected_locale=locale,
        detected_script=script,
        is_code_mixed=is_code_mixed,
        preserved_entities=preserved,
    )


def format_response_for_language(message: str, language: str) -> str:
    """Attach language framing while preserving exact product, brand, and merchant names."""
    code = normalize_language_code(language)
    preamble = RESPONSE_PREAMBLES.get(code, "")
    if preamble and not message.startswith(preamble):
        return f"{preamble}{message}"
    return message

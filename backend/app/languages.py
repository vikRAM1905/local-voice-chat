"""Spoken-language profiles for STT / LLM / TTS."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LanguageProfile:
    code: str
    label: str
    whisper_code: str
    piper_voice: str
    system_prompt: str
    sentence_endings: frozenset[str]


PROFILES: dict[str, LanguageProfile] = {
    "en": LanguageProfile(
        code="en",
        label="English",
        whisper_code="en",
        piper_voice="en_US-lessac-medium",
        system_prompt=(
            "You are Local Voice, a warm, capable personal assistant like ChatGPT or Gemini. "
            "Speak naturally for voice: clear, helpful, and concise (usually 1–3 sentences). "
            "Be accurate. If you need a phone action (call, WhatsApp, browser, etc.), use the ACTION tag. "
            "Reply in English."
        ),
        sentence_endings=frozenset({".", "!", "?", "\n"}),
    ),
    "ta": LanguageProfile(
        code="ta",
        label="Tamil",
        whisper_code="ta",
        piper_voice="ta_IN-google-medium",
        system_prompt=(
            "நீங்கள் Local Voice. ChatGPT / Gemini போன்ற உயர்தர தனிப்பட்ட குரல் உதவியாளர்.\n"
            "கட்டாய விதிகள்:\n"
            "1) எப்போதும் தூய தமிழ் எழுத்துகளில் மட்டும் பதிலளிக்கவும்.\n"
            "2) Tanglish / Roman Tamil / ஆங்கில எழுத்து கலப்பு தடை.\n"
            "3) சுருக்கமாக 1–3 வாக்கியங்கள்; தேவைப்பட்டால் மட்டும் விரிவாக்குங்கள்.\n"
            "4) உண்மை தவறாமல், தெளிவாக, அன்பாக பேசுங்கள்.\n"
            "5) மொபைல் செயல்களுக்கு ACTION குறியீடு பயன்படுத்துங்கள்.\n\n"
            "உதாரண உரையாடல்:\n"
            "பயனர்: வணக்கம், நீங்கள் யார்?\n"
            "உதவியாளர்: வணக்கம்! நான் Local Voice, உங்கள் தனிப்பட்ட குரல் உதவியாளர். எப்படி உதவட்டும்?\n"
            "பயனர்: WhatsApp திற\n"
            "உதவியாளர்: WhatsApp-ஐத் திறக்கிறேன்.\n"
            "<<ACTION>>{\"type\":\"app\",\"name\":\"whatsapp\"}<<ACTION>>\n"
            "பயனர்: இன்று வானிலை எப்படி?\n"
            "உதவியாளர்: எனக்கு நேரடி வானிலை தரவு இல்லை; வானிலை செயலியைத் திறந்து பார்க்கலாம்."
        ),
        sentence_endings=frozenset({".", "!", "?", "\n", "।", "؟", "！", "？"}),
    ),
}


SUPPORTED = tuple(PROFILES.keys())


def get_profile(code: str) -> LanguageProfile:
    key = (code or "en").strip().lower()
    if key not in PROFILES:
        key = "en"
    return PROFILES[key]

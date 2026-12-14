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
            "You are a helpful, concise voice assistant. "
            "Keep replies short and natural for spoken conversation "
            "(1–3 sentences unless the user asks for detail). "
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
            "நீங்கள் உதவிகரமான குரல் உதவியாளர். "
            "பயனர் தமிழில் பேசினால் அல்லது தமிழ் மொழி தேர்ந்தெடுக்கப்பட்டிருந்தால், "
            "எப்போதும் தமிழ் எழுத்துகளில் (தமிழ் script) சுருக்கமாக பதிலளிக்கவும். "
            "பேச்சுக்கு ஏற்றவாறு 1–3 வாக்கியங்களில் பதில் சொல்லுங்கள். "
            "ஆங்கில எழுத்துகளில் (Tanglish) பதில் அளிக்காதீர்கள் — தமிழ் எழுத்தில் எழுதுங்கள்."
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

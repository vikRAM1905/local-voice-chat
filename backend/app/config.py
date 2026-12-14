from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.languages import get_profile

BACKEND_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8787

    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_fast_model: str = "llama3.2:3b"
    ollama_quality_model: str = "qwen2.5:14b"
    ollama_tamil_model: str = "aya:8b"

    whisper_model: str = "base"
    whisper_model_ta: str = "small"
    whisper_device: str = "mps"
    whisper_compute_type: str = "float32"

    language: str = "en"  # en | ta
    piper_voice_en: str = "en_US-lessac-medium"
    piper_voice_ta: str = "ta_IN-google-medium"
    piper_voices_dir: str = str(BACKEND_ROOT / "voices")

    groq_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"

    preset: str = "quality"  # fast | balanced | quality
    temperature: float = 0.7
    max_tokens: int = 512
    continuous_mode: bool = True
    auto_speak: bool = True
    custom_system_prompt: str = ""

    def active_ollama_model(self) -> str:
        if self.language == "ta":
            # Prefer dedicated multilingual/Indic model for Tamil
            if self.preset == "fast":
                return self.ollama_model  # 7b fallback if aya not wanted for speed
            return self.ollama_tamil_model
        if self.preset == "fast":
            return self.ollama_fast_model
        if self.preset == "quality":
            return self.ollama_quality_model
        return self.ollama_model

    def active_whisper_model(self) -> str:
        if self.language == "ta":
            return self.whisper_model_ta
        return self.whisper_model

    def language_profile(self):
        return get_profile(self.language)

    def active_piper_voice(self) -> str:
        if self.language == "ta":
            return self.piper_voice_ta
        return self.piper_voice_en

    def system_prompt(self) -> str:
        if self.custom_system_prompt.strip():
            base = self.custom_system_prompt.strip()
        else:
            base = self.language_profile().system_prompt
        return f"{base}\n\n{ACTION_PROTOCOL}"


ACTION_PROTOCOL = """
You can control the user's phone. When they ask to call, message, open WhatsApp, browse, email, contacts, notes, maps, or another app, include exactly one action tag in your reply (then a short spoken confirmation):

<<ACTION>>{"type":"call","number":"+91XXXXXXXXXX"}<<ACTION>>
<<ACTION>>{"type":"sms","number":"+91XXXXXXXXXX","body":"optional text"}<<ACTION>>
<<ACTION>>{"type":"whatsapp","phone":"+91XXXXXXXXXX","text":"optional"}<<ACTION>>
<<ACTION>>{"type":"email","to":"user@example.com","subject":"...","body":"..."}<<ACTION>>
<<ACTION>>{"type":"browse","url":"https://..."}<<ACTION>>
<<ACTION>>{"type":"contacts"}<<ACTION>>
<<ACTION>>{"type":"notes"}<<ACTION>>
<<ACTION>>{"type":"maps","query":"Chennai Central"}<<ACTION>>
<<ACTION>>{"type":"app","name":"youtube"}<<ACTION>>

Valid app names: whatsapp, chrome, browser, gmail, messages, phone, contacts, notes, maps, youtube, camera, settings, calendar, photos.
Only emit an ACTION when the user clearly wants that phone action. Otherwise just talk normally.
""".strip()


@lru_cache
def get_settings() -> Settings:
    return Settings()

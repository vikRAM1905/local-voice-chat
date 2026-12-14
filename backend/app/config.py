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

    # Multilingual Whisper (not *.en) so Tamil + English both work
    whisper_model: str = "base"
    whisper_device: str = "mps"
    whisper_compute_type: str = "float32"

    language: str = "en"  # en | ta
    piper_voice_en: str = "en_US-lessac-medium"
    piper_voice_ta: str = "ta_IN-google-medium"
    piper_voices_dir: str = str(BACKEND_ROOT / "voices")

    groq_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"

    preset: str = "balanced"  # balanced | fast

    def active_ollama_model(self) -> str:
        # Tamil quality is much better on the 7B model
        if self.language == "ta":
            return self.ollama_model
        if self.preset == "fast":
            return self.ollama_fast_model
        return self.ollama_model

    def language_profile(self):
        return get_profile(self.language)

    def active_piper_voice(self) -> str:
        if self.language == "ta":
            return self.piper_voice_ta
        return self.piper_voice_en

    def system_prompt(self) -> str:
        return self.language_profile().system_prompt


@lru_cache
def get_settings() -> Settings:
    return Settings()

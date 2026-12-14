from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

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

    whisper_model: str = "base.en"
    whisper_device: str = "mps"
    whisper_compute_type: str = "float32"

    piper_voice: str = "en_US-lessac-medium"
    piper_voices_dir: str = str(BACKEND_ROOT / "voices")

    groq_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"

    preset: str = "balanced"  # balanced | fast

    system_prompt: str = (
        "You are a helpful, concise voice assistant. "
        "Keep replies short and natural for spoken conversation "
        "(1–3 sentences unless the user asks for detail)."
    )

    def active_ollama_model(self) -> str:
        if self.preset == "fast":
            return self.ollama_fast_model
        return self.ollama_model


@lru_cache
def get_settings() -> Settings:
    return Settings()

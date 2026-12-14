"""Text-to-speech via Piper (English + Tamil), with macOS `say` English fallback."""

from __future__ import annotations

import asyncio
import io
import logging
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Optional

from app.config import Settings
from app.languages import get_profile

logger = logging.getLogger(__name__)


class TTSService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._voices: dict[str, Any] = {}
        self._sample_rates: dict[str, int] = {}
        self._active_voice: Optional[str] = None
        self._backend = "none"
        self._sample_rate = 22050

    def load(self, voice_id: Optional[str] = None) -> None:
        voice_id = voice_id or self.settings.active_piper_voice()
        if voice_id in self._voices:
            self._active_voice = voice_id
            self._sample_rate = self._sample_rates.get(voice_id, 22050)
            self._backend = "piper"
            return

        voices_dir = Path(self.settings.piper_voices_dir)
        voices_dir.mkdir(parents=True, exist_ok=True)
        onnx = voices_dir / f"{voice_id}.onnx"
        json_path = voices_dir / f"{voice_id}.onnx.json"

        if not onnx.exists():
            self._download_voice(voice_id, voices_dir)

        if onnx.exists():
            try:
                from piper_tts import PiperVoice

                voice = PiperVoice.load(str(onnx))
                sample_rate = 22050
                if json_path.exists():
                    import json

                    meta = json.loads(json_path.read_text())
                    sample_rate = int(meta.get("audio", {}).get("sample_rate", 22050))
                self._voices[voice_id] = voice
                self._sample_rates[voice_id] = sample_rate
                self._active_voice = voice_id
                self._sample_rate = sample_rate
                self._backend = "piper"
                logger.info("Piper TTS loaded: %s (%s Hz)", voice_id, sample_rate)
                return
            except Exception as exc:
                logger.warning("Piper load failed for %s (%s)", voice_id, exc)

        # English-only fallback
        if voice_id.startswith("en_") and shutil.which("say"):
            self._backend = "say"
            self._active_voice = voice_id
            self._sample_rate = 22050
            logger.info("Using macOS say for English TTS")
            return

        if shutil.which("say") and not voice_id.startswith("ta_"):
            self._backend = "say"
            self._active_voice = voice_id
            self._sample_rate = 22050
            logger.info("Using macOS say for TTS")
            return

        raise RuntimeError(
            f"No TTS backend for voice {voice_id}. "
            "Download Piper Tamil voice ta_IN-google-medium or switch language."
        )

    def set_language(self, language: str) -> None:
        profile = get_profile(language)
        voice = (
            self.settings.piper_voice_ta
            if profile.code == "ta"
            else self.settings.piper_voice_en
        )
        self.load(voice)

    def _download_voice(self, voice: str, voices_dir: Path) -> None:
        try:
            subprocess.run(
                [
                    "python",
                    "-m",
                    "piper_tts.download_voices",
                    voice,
                    "--download-dir",
                    str(voices_dir),
                ],
                check=True,
                cwd=str(voices_dir.parent),
            )
        except Exception:
            try:
                subprocess.run(
                    [
                        "python",
                        "-m",
                        "piper.download_voices",
                        voice,
                        "--download-dir",
                        str(voices_dir),
                    ],
                    check=True,
                )
            except Exception as exc:
                logger.warning("Could not download Piper voice %s: %s", voice, exc)

    @property
    def sample_rate(self) -> int:
        self.load()
        return self._sample_rate

    @property
    def backend(self) -> str:
        self.load()
        return self._backend

    @property
    def voice_id(self) -> str:
        self.load()
        return self._active_voice or self.settings.active_piper_voice()

    def synthesize(self, text: str) -> bytes:
        """Return raw PCM16 mono bytes for the given text."""
        self.load()
        text = (text or "").strip()
        if not text:
            return b""

        if self._backend == "piper" and self._active_voice in self._voices:
            return self._synthesize_piper(text)
        return self._synthesize_say(text)

    def _synthesize_piper(self, text: str) -> bytes:
        voice = self._voices[self._active_voice]  # type: ignore[index]
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            voice.synthesize_wav(text, wf)
        wav_bytes = buf.getvalue()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            self._sample_rate = wf.getframerate()
            return wf.readframes(wf.getnframes())

    def _synthesize_say(self, text: str) -> bytes:
        with tempfile.TemporaryDirectory() as tmp:
            aiff = Path(tmp) / "out.aiff"
            wav = Path(tmp) / "out.wav"
            subprocess.run(
                ["say", "-o", str(aiff), text],
                check=True,
            )
            subprocess.run(
                [
                    "afconvert",
                    "-f",
                    "WAVE",
                    "-d",
                    "LEI16@22050",
                    "-c",
                    "1",
                    str(aiff),
                    str(wav),
                ],
                check=True,
            )
            with wave.open(str(wav), "rb") as wf:
                self._sample_rate = wf.getframerate()
                return wf.readframes(wf.getnframes())

    async def synthesize_async(self, text: str) -> bytes:
        return await asyncio.to_thread(self.synthesize, text)


def split_sentences(buffer: str, language: str = "en") -> tuple[list[str], str]:
    """Split completed sentences; return (sentences, remainder)."""
    endings = get_profile(language).sentence_endings
    sentences: list[str] = []
    start = 0
    for i, ch in enumerate(buffer):
        if ch in endings:
            piece = buffer[start : i + 1].strip()
            if piece:
                sentences.append(piece)
            start = i + 1
    return sentences, buffer[start:]

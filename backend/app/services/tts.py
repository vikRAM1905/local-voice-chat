"""Text-to-speech via Piper, with macOS `say` fallback."""

from __future__ import annotations

import asyncio
import io
import logging
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Optional

from app.config import Settings

logger = logging.getLogger(__name__)


class TTSService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._voice = None
        self._sample_rate = 22050
        self._backend = "none"

    def load(self) -> None:
        if self._voice is not None or self._backend == "say":
            return

        voices_dir = Path(self.settings.piper_voices_dir)
        voices_dir.mkdir(parents=True, exist_ok=True)
        onnx = voices_dir / f"{self.settings.piper_voice}.onnx"
        json_path = voices_dir / f"{self.settings.piper_voice}.onnx.json"

        if not onnx.exists():
            self._download_voice(voices_dir)

        if onnx.exists():
            try:
                from piper_tts import PiperVoice

                self._voice = PiperVoice.load(str(onnx))
                # sample rate from config json if present
                if json_path.exists():
                    import json

                    meta = json.loads(json_path.read_text())
                    self._sample_rate = int(
                        meta.get("audio", {}).get("sample_rate", 22050)
                    )
                self._backend = "piper"
                logger.info("Piper TTS loaded: %s", self.settings.piper_voice)
                return
            except Exception as exc:
                logger.warning("Piper load failed (%s); falling back to macOS say", exc)

        if shutil.which("say"):
            self._backend = "say"
            self._sample_rate = 22050
            logger.info("Using macOS say for TTS")
            return

        raise RuntimeError("No TTS backend available (Piper failed and `say` missing)")

    def _download_voice(self, voices_dir: Path) -> None:
        voice = self.settings.piper_voice
        try:
            subprocess.run(
                [
                    "python3",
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
            # Older / alternate CLI entry points
            try:
                subprocess.run(
                    [
                        "python3",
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

    def synthesize(self, text: str) -> bytes:
        """Return raw PCM16 mono bytes for the given text."""
        self.load()
        text = (text or "").strip()
        if not text:
            return b""

        if self._backend == "piper" and self._voice is not None:
            return self._synthesize_piper(text)
        return self._synthesize_say(text)

    def _synthesize_piper(self, text: str) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            # PiperVoice.synthesize_wav writes a full WAV
            self._voice.synthesize_wav(text, wf)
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


def split_sentences(buffer: str) -> tuple[list[str], str]:
    """Split completed sentences; return (sentences, remainder)."""
    endings = {".", "!", "?", "\n"}
    sentences: list[str] = []
    start = 0
    for i, ch in enumerate(buffer):
        if ch in endings:
            piece = buffer[start : i + 1].strip()
            if piece:
                sentences.append(piece)
            start = i + 1
    return sentences, buffer[start:]

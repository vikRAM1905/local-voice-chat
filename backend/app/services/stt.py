"""Speech-to-text via faster-whisper."""

from __future__ import annotations

import io
import wave
from typing import Optional

import numpy as np

from app.config import Settings


class STTService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model = None

    def load(self) -> None:
        if self._model is not None:
            return
        from faster_whisper import WhisperModel

        self._model = WhisperModel(
            self.settings.whisper_model,
            device=self.settings.whisper_device,
            compute_type=self.settings.whisper_compute_type,
        )

    def transcribe_pcm16(
        self,
        pcm: bytes,
        sample_rate: int = 16000,
        language: Optional[str] = "en",
    ) -> str:
        """Transcribe raw little-endian 16-bit mono PCM."""
        self.load()
        assert self._model is not None

        if not pcm:
            return ""

        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size == 0:
            return ""

        segments, _info = self._model.transcribe(
            audio,
            language=language,
            beam_size=1,
            vad_filter=True,
            without_timestamps=True,
        )
        parts = [seg.text.strip() for seg in segments if seg.text.strip()]
        return " ".join(parts).strip()

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> str:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            sr = wf.getframerate()
            nch = wf.getnchannels()
            sw = wf.getsampwidth()
            frames = wf.readframes(wf.getnframes())
        if sw != 2:
            raise ValueError("Only 16-bit WAV is supported")
        pcm = frames
        if nch > 1:
            samples = np.frombuffer(frames, dtype=np.int16).reshape(-1, nch)
            mono = samples.mean(axis=1).astype(np.int16)
            pcm = mono.tobytes()
        if sr != 16000:
            pcm = _resample_pcm16(pcm, sr, 16000)
        return self.transcribe_pcm16(pcm, sample_rate=16000)


def _resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    if src_rate == dst_rate:
        return pcm
    data = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    duration = len(data) / src_rate
    new_len = int(duration * dst_rate)
    if new_len <= 0:
        return b""
    x_old = np.linspace(0, 1, num=len(data), endpoint=False)
    x_new = np.linspace(0, 1, num=new_len, endpoint=False)
    resampled = np.interp(x_new, x_old, data).astype(np.int16)
    return resampled.tobytes()

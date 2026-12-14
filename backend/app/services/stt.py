"""Speech-to-text via faster-whisper (multilingual)."""

from __future__ import annotations

import io
import logging
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Optional

import numpy as np

from app.config import Settings

logger = logging.getLogger(__name__)


class STTService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model = None
        self._loaded_name: Optional[str] = None

    def load(self) -> None:
        name = self.settings.active_whisper_model()
        if self._model is not None and self._loaded_name == name:
            return
        from faster_whisper import WhisperModel

        logger.info("Loading Whisper model %s on %s", name, self.settings.whisper_device)
        self._model = WhisperModel(
            name,
            device=self.settings.whisper_device,
            compute_type=self.settings.whisper_compute_type,
        )
        self._loaded_name = name
        _patch_faster_whisper_decode()

    def reload_for_language(self) -> None:
        """Force reload when language changes (base vs small)."""
        self._model = None
        self._loaded_name = None
        self.load()

    def transcribe_pcm16(
        self,
        pcm: bytes,
        sample_rate: int = 16000,
        language: Optional[str] = None,
    ) -> str:
        """Transcribe raw little-endian 16-bit mono PCM."""
        self.load()
        assert self._model is not None

        if not pcm:
            return ""

        lang = language or self.settings.language_profile().whisper_code
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        if audio.size == 0:
            return ""
        if sample_rate != 16000:
            audio = _resample_float32(audio, sample_rate, 16000)

        return self._transcribe_array(audio, lang)

    def transcribe_wav_bytes(self, wav_bytes: bytes, language: Optional[str] = None) -> str:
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
        return self.transcribe_pcm16(pcm, sample_rate=sr, language=language)

    def transcribe_file(self, path: str, language: Optional[str] = None) -> str:
        """Decode any supported clip to float32 audio, then transcribe."""
        self.load()
        lang = language or self.settings.language_profile().whisper_code
        audio = decode_audio_file(path, sampling_rate=16000)
        if audio.size == 0:
            return ""
        return self._transcribe_array(audio, lang)

    def _transcribe_array(self, audio: np.ndarray, language: str) -> str:
        assert self._model is not None
        segments, _info = self._model.transcribe(
            audio,
            language=language,
            beam_size=5 if language == "ta" else 1,
            vad_filter=True,
            without_timestamps=True,
        )
        parts = [seg.text.strip() for seg in segments if seg.text.strip()]
        return " ".join(parts).strip()


def decode_audio_file(path: str, sampling_rate: int = 16000) -> np.ndarray:
    """
    Decode audio to mono float32 without faster-whisper's PyAV kwargs
    (av 19 rejects metadata_errors=...).
    """
    src = Path(path)
    if not src.exists():
        return np.zeros(0, dtype=np.float32)

    # Fast path: already WAV
    if src.suffix.lower() in {".wav", ".wave"}:
        try:
            with wave.open(str(src), "rb") as wf:
                sr = wf.getframerate()
                nch = wf.getnchannels()
                sw = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
            if sw == 2:
                data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
                if nch > 1:
                    data = data.reshape(-1, nch).mean(axis=1)
                if sr != sampling_rate:
                    data = _resample_float32(data, sr, sampling_rate)
                return data.astype(np.float32)
        except Exception:
            pass

    # Prefer afconvert on macOS for m4a/caf/etc.
    if shutil.which("afconvert"):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out.wav"
                subprocess.run(
                    [
                        "afconvert",
                        "-f",
                        "WAVE",
                        "-d",
                        f"LEI16@{sampling_rate}",
                        "-c",
                        "1",
                        str(src),
                        str(out),
                    ],
                    check=True,
                    capture_output=True,
                )
                with wave.open(str(out), "rb") as wf:
                    frames = wf.readframes(wf.getnframes())
                return (
                    np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
                )
        except Exception as exc:
            logger.warning("afconvert failed for %s: %s", src, exc)

    # PyAV fallback without unsupported kwargs
    try:
        import av

        chunks: list[np.ndarray] = []
        with av.open(str(src), mode="r") as container:
            stream = container.streams.audio[0]
            resampler = av.audio.resampler.AudioResampler(
                format="s16",
                layout="mono",
                rate=sampling_rate,
            )
            for frame in container.decode(stream):
                frame.pts = None
                for converted in resampler.resample(frame):
                    arr = converted.to_ndarray()
                    if arr.ndim > 1:
                        arr = arr.reshape(-1)
                    chunks.append(arr.astype(np.int16))
            # flush
            for converted in resampler.resample(None):
                arr = converted.to_ndarray()
                if arr.ndim > 1:
                    arr = arr.reshape(-1)
                chunks.append(arr.astype(np.int16))
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        pcm = np.concatenate(chunks)
        return pcm.astype(np.float32) / 32768.0
    except Exception as exc:
        logger.exception("Audio decode failed for %s: %s", src, exc)
        raise RuntimeError(f"Could not decode audio: {exc}") from exc


def _resample_float32(audio: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate or audio.size == 0:
        return audio
    duration = len(audio) / src_rate
    new_len = max(1, int(duration * dst_rate))
    x_old = np.linspace(0, 1, num=len(audio), endpoint=False)
    x_new = np.linspace(0, 1, num=new_len, endpoint=False)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def _resample_pcm16(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    if src_rate == dst_rate:
        return pcm
    data = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    resampled = _resample_float32(data, src_rate, dst_rate)
    return np.clip(resampled, -32768, 32767).astype(np.int16).tobytes()


_PATCHED = False


def _patch_faster_whisper_decode() -> None:
    """Make faster-whisper file decode work with PyAV 19+ (no metadata_errors)."""
    global _PATCHED
    if _PATCHED:
        return
    try:
        import faster_whisper.audio as fw_audio

        def decode_audio(input_file, sampling_rate=16000, split_stereo=False):
            # Our decoder returns mono float32; ignore split_stereo for voice chat
            return decode_audio_file(str(input_file), sampling_rate=sampling_rate)

        fw_audio.decode_audio = decode_audio  # type: ignore[assignment]
        _PATCHED = True
        logger.info("Patched faster_whisper.decode_audio for PyAV compatibility")
    except Exception as exc:
        logger.warning("Could not patch faster_whisper audio decode: %s", exc)

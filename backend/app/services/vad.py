"""Simple energy-based VAD for push-to-talk and optional end-of-speech."""

from __future__ import annotations

import numpy as np


def pcm16_rms(pcm: bytes) -> float:
    if not pcm:
        return 0.0
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples * samples)))


def is_speech(pcm: bytes, threshold: float = 400.0) -> bool:
    return pcm16_rms(pcm) >= threshold

"""Local Voice Chat — FastAPI server with WebSocket voice sessions."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.services.history import HistoryStore
from app.services.llm import LLMService
from app.services.stt import STTService
from app.services.tts import TTSService, split_sentences

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("local-voice-chat")


class AppState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.llm = LLMService(settings)
        self.stt = STTService(settings)
        self.tts = TTSService(settings)
        self.history = HistoryStore()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    state = AppState(settings)
    app.state.voice = state
    # Warm STT/TTS in background so first request is faster
    asyncio.create_task(asyncio.to_thread(state.stt.load))
    asyncio.create_task(asyncio.to_thread(state.tts.load))
    logger.info("Local Voice Chat starting on %s:%s", settings.host, settings.port)
    yield


app = FastAPI(title="Local Voice Chat", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _state() -> AppState:
    return app.state.voice


@app.get("/health")
async def health() -> dict[str, Any]:
    state = _state()
    llm_health = await state.llm.health()
    return {
        "ok": True,
        "preset": state.settings.preset,
        "llm": llm_health,
        "stt_model": state.settings.whisper_model,
        "tts": {
            "voice": state.settings.piper_voice,
            "backend": state.tts.backend if state.tts._backend != "none" else "loading",
            "sample_rate": state.tts.sample_rate if state.tts._backend != "none" else None,
        },
    }


@app.get("/settings")
async def get_public_settings() -> dict[str, Any]:
    s = _state().settings
    return {
        "preset": s.preset,
        "ollama_model": s.ollama_model,
        "ollama_fast_model": s.ollama_fast_model,
        "whisper_model": s.whisper_model,
        "piper_voice": s.piper_voice,
        "groq_configured": bool(s.groq_api_key),
        "active_model": s.active_ollama_model(),
    }


@app.post("/settings/preset")
async def set_preset(body: dict[str, str]) -> dict[str, Any]:
    preset = (body.get("preset") or "").strip().lower()
    if preset not in {"balanced", "fast"}:
        return {"ok": False, "error": "preset must be 'balanced' or 'fast'"}
    state = _state()
    state.settings.preset = preset
    get_settings.cache_clear()
    # Keep in-memory settings object in sync for this process
    return {"ok": True, "preset": preset, "active_model": state.settings.active_ollama_model()}


async def _send(ws: WebSocket, payload: dict[str, Any]) -> None:
    await ws.send_text(json.dumps(payload))


def _transcribe_encoded(state: AppState, raw: bytes, fmt: str) -> str:
    """Decode a recorded clip to PCM and transcribe."""
    import tempfile
    from pathlib import Path

    suffix = f".{fmt}" if fmt else ".wav"
    if fmt in {"pcm", "pcm_s16le", "raw"}:
        return state.stt.transcribe_pcm16(raw, sample_rate=16000)

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"utterance{suffix}"
        path.write_bytes(raw)
        # Prefer WAV path when possible; otherwise let Whisper/av decode
        if fmt in {"wav", "wave"}:
            return state.stt.transcribe_wav_bytes(raw)
        state.stt.load()
        assert state.stt._model is not None
        segments, _info = state.stt._model.transcribe(
            str(path),
            language="en",
            beam_size=1,
            vad_filter=True,
            without_timestamps=True,
        )
        parts = [seg.text.strip() for seg in segments if seg.text.strip()]
        return " ".join(parts).strip()


async def _handle_utterance(
    ws: WebSocket,
    state: AppState,
    session_id: str,
    pcm: bytes,
    sample_rate: int,
) -> None:
    await _send(ws, {"type": "status", "phase": "transcribing"})
    text = await asyncio.to_thread(state.stt.transcribe_pcm16, pcm, sample_rate)
    if not text:
        await _send(ws, {"type": "error", "message": "No speech detected"})
        await _send(ws, {"type": "status", "phase": "idle"})
        return

    await _send(ws, {"type": "transcript", "role": "user", "text": text})
    state.history.add(session_id, "user", text)

    messages = [{"role": "system", "content": state.settings.system_prompt}]
    messages.extend(state.history.recent(session_id, limit=12))

    await _send(ws, {"type": "status", "phase": "thinking"})
    mode_info = await state.llm.health()
    await _send(ws, {"type": "mode", "mode": mode_info["mode"], "model": mode_info.get("model")})

    assistant_buf = ""
    sentence_remainder = ""
    try:
        async for token in state.llm.chat_stream(messages):
            assistant_buf += token
            await _send(ws, {"type": "assistant_delta", "text": token})
            sentence_remainder += token
            sentences, sentence_remainder = split_sentences(sentence_remainder)
            for sentence in sentences:
                await _speak(ws, state, sentence)
    except Exception as exc:
        logger.exception("LLM failed")
        await _send(ws, {"type": "error", "message": str(exc)})
        await _send(ws, {"type": "status", "phase": "idle"})
        return

    # Flush remaining partial sentence
    leftover = sentence_remainder.strip()
    if leftover:
        await _speak(ws, state, leftover)

    if assistant_buf.strip():
        state.history.add(session_id, "assistant", assistant_buf.strip())
        await _send(ws, {"type": "assistant_done", "text": assistant_buf.strip()})

    await _send(ws, {"type": "status", "phase": "idle"})


async def _speak(ws: WebSocket, state: AppState, text: str) -> None:
    await _send(ws, {"type": "status", "phase": "speaking"})
    pcm = await state.tts.synthesize_async(text)
    if not pcm:
        return
    await _send(
        ws,
        {
            "type": "audio",
            "format": "pcm_s16le",
            "sample_rate": state.tts.sample_rate,
            "channels": 1,
            "data": base64.b64encode(pcm).decode("ascii"),
            "text": text,
        },
    )


@app.websocket("/ws/voice")
async def voice_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    state = _state()
    session_id = str(uuid.uuid4())
    sample_rate = 16000
    audio_buf = bytearray()
    recording = False

    await _send(
        websocket,
        {
            "type": "ready",
            "session_id": session_id,
            "sample_rate": sample_rate,
            "protocol": "pcm_s16le_base64",
        },
    )
    mode_info = await state.llm.health()
    await _send(
        websocket,
        {"type": "mode", "mode": mode_info["mode"], "model": mode_info.get("model")},
    )

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await _send(websocket, {"type": "error", "message": "Invalid JSON"})
                continue

            mtype = msg.get("type")

            if mtype == "ping":
                await _send(websocket, {"type": "pong"})

            elif mtype == "config":
                if "sample_rate" in msg:
                    sample_rate = int(msg["sample_rate"])
                if "preset" in msg and msg["preset"] in {"balanced", "fast"}:
                    state.settings.preset = msg["preset"]
                if "session_id" in msg and msg["session_id"]:
                    session_id = str(msg["session_id"])
                await _send(websocket, {"type": "config_ok", "sample_rate": sample_rate})

            elif mtype == "clear":
                state.history.clear(session_id)
                await _send(websocket, {"type": "cleared"})

            elif mtype == "text":
                # Text-only turn (useful when STT unavailable / typing)
                user_text = (msg.get("text") or "").strip()
                if not user_text:
                    continue
                # Reuse utterance path with empty audio by injecting history + LLM
                await _send(websocket, {"type": "transcript", "role": "user", "text": user_text})
                state.history.add(session_id, "user", user_text)
                messages = [{"role": "system", "content": state.settings.system_prompt}]
                messages.extend(state.history.recent(session_id, limit=12))
                await _send(websocket, {"type": "status", "phase": "thinking"})
                mode_info = await state.llm.health()
                await _send(
                    websocket,
                    {"type": "mode", "mode": mode_info["mode"], "model": mode_info.get("model")},
                )
                assistant_buf = ""
                sentence_remainder = ""
                try:
                    async for token in state.llm.chat_stream(messages):
                        assistant_buf += token
                        await _send(websocket, {"type": "assistant_delta", "text": token})
                        sentence_remainder += token
                        sentences, sentence_remainder = split_sentences(sentence_remainder)
                        for sentence in sentences:
                            await _speak(websocket, state, sentence)
                except Exception as exc:
                    await _send(websocket, {"type": "error", "message": str(exc)})
                    await _send(websocket, {"type": "status", "phase": "idle"})
                    continue
                leftover = sentence_remainder.strip()
                if leftover:
                    await _speak(websocket, state, leftover)
                if assistant_buf.strip():
                    state.history.add(session_id, "assistant", assistant_buf.strip())
                    await _send(
                        websocket,
                        {"type": "assistant_done", "text": assistant_buf.strip()},
                    )
                await _send(websocket, {"type": "status", "phase": "idle"})

            elif mtype == "record_start":
                recording = True
                audio_buf = bytearray()
                await _send(websocket, {"type": "status", "phase": "listening"})

            elif mtype == "audio_chunk":
                if not recording:
                    recording = True
                    audio_buf = bytearray()
                    await _send(websocket, {"type": "status", "phase": "listening"})
                b64 = msg.get("data") or ""
                try:
                    chunk = base64.b64decode(b64)
                    audio_buf.extend(chunk)
                except Exception:
                    await _send(websocket, {"type": "error", "message": "Bad audio chunk"})

            elif mtype == "record_stop":
                recording = False
                pcm = bytes(audio_buf)
                audio_buf = bytearray()
                if not pcm:
                    await _send(websocket, {"type": "error", "message": "Empty recording"})
                    await _send(websocket, {"type": "status", "phase": "idle"})
                    continue
                await _handle_utterance(websocket, state, session_id, pcm, sample_rate)

            elif mtype == "utterance":
                # Full recorded clip (m4a/webm/wav/caf) as base64 — preferred for Expo
                b64 = msg.get("data") or ""
                fmt = (msg.get("format") or "wav").lower().lstrip(".")
                try:
                    raw = base64.b64decode(b64)
                except Exception:
                    await _send(websocket, {"type": "error", "message": "Bad utterance audio"})
                    continue
                if not raw:
                    await _send(websocket, {"type": "error", "message": "Empty recording"})
                    continue
                await _send(websocket, {"type": "status", "phase": "transcribing"})
                try:
                    text = await asyncio.to_thread(
                        _transcribe_encoded, state, raw, fmt
                    )
                except Exception as exc:
                    logger.exception("STT failed")
                    await _send(websocket, {"type": "error", "message": f"STT failed: {exc}"})
                    await _send(websocket, {"type": "status", "phase": "idle"})
                    continue
                if not text:
                    await _send(websocket, {"type": "error", "message": "No speech detected"})
                    await _send(websocket, {"type": "status", "phase": "idle"})
                    continue
                await _send(websocket, {"type": "transcript", "role": "user", "text": text})
                state.history.add(session_id, "user", text)
                messages = [{"role": "system", "content": state.settings.system_prompt}]
                messages.extend(state.history.recent(session_id, limit=12))
                await _send(websocket, {"type": "status", "phase": "thinking"})
                mode_info = await state.llm.health()
                await _send(
                    websocket,
                    {"type": "mode", "mode": mode_info["mode"], "model": mode_info.get("model")},
                )
                assistant_buf = ""
                sentence_remainder = ""
                try:
                    async for token in state.llm.chat_stream(messages):
                        assistant_buf += token
                        await _send(websocket, {"type": "assistant_delta", "text": token})
                        sentence_remainder += token
                        sentences, sentence_remainder = split_sentences(sentence_remainder)
                        for sentence in sentences:
                            await _speak(websocket, state, sentence)
                except Exception as exc:
                    await _send(websocket, {"type": "error", "message": str(exc)})
                    await _send(websocket, {"type": "status", "phase": "idle"})
                    continue
                leftover = sentence_remainder.strip()
                if leftover:
                    await _speak(websocket, state, leftover)
                if assistant_buf.strip():
                    state.history.add(session_id, "assistant", assistant_buf.strip())
                    await _send(
                        websocket,
                        {"type": "assistant_done", "text": assistant_buf.strip()},
                    )
                await _send(websocket, {"type": "status", "phase": "idle"})

            else:
                await _send(
                    websocket,
                    {"type": "error", "message": f"Unknown message type: {mtype}"},
                )

    except WebSocketDisconnect:
        logger.info("Client disconnected session=%s", session_id)
    except Exception:
        logger.exception("WebSocket error session=%s", session_id)
        try:
            await websocket.close()
        except Exception:
            pass


def run() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    run()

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

from app.actions import split_actions
from app.config import Settings, get_settings
from app.languages import SUPPORTED, get_profile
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
    asyncio.create_task(asyncio.to_thread(state.stt.load))
    asyncio.create_task(asyncio.to_thread(state.tts.load))
    # Prefetch Tamil voice in background so switching is fast
    asyncio.create_task(
        asyncio.to_thread(state.tts.load, settings.piper_voice_ta)
    )
    logger.info(
        "Local Voice Chat starting on %s:%s language=%s",
        settings.host,
        settings.port,
        settings.language,
    )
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


def _apply_language(state: AppState, language: str) -> dict[str, Any]:
    profile = get_profile(language)
    state.settings.language = profile.code
    state.tts.set_language(profile.code)
    # Reload Whisper (Tamil uses `small` for better accuracy)
    asyncio.create_task(asyncio.to_thread(state.stt.reload_for_language))
    return {
        "language": profile.code,
        "label": profile.label,
        "whisper": profile.whisper_code,
        "tts_voice": state.settings.active_piper_voice(),
        "model": state.settings.active_ollama_model(),
    }


@app.get("/health")
async def health() -> dict[str, Any]:
    state = _state()
    llm_health = await state.llm.health()
    profile = state.settings.language_profile()
    return {
        "ok": True,
        "preset": state.settings.preset,
        "language": profile.code,
        "language_label": profile.label,
        "llm": llm_health,
        "stt_model": state.settings.active_whisper_model(),
        "temperature": state.settings.temperature,
        "continuous_mode": state.settings.continuous_mode,
        "tts": {
            "voice": state.tts.voice_id if state.tts._backend != "none" else state.settings.active_piper_voice(),
            "backend": state.tts.backend if state.tts._backend != "none" else "loading",
            "sample_rate": state.tts.sample_rate if state.tts._backend != "none" else None,
        },
    }


@app.get("/settings")
async def get_public_settings() -> dict[str, Any]:
    s = _state().settings
    return {
        "preset": s.preset,
        "presets": [
            {"id": "fast", "label": "Fast", "model": s.ollama_fast_model},
            {"id": "balanced", "label": "Balanced", "model": s.ollama_model},
            {
                "id": "quality",
                "label": "Best quality",
                "model": s.ollama_tamil_model if s.language == "ta" else s.ollama_quality_model,
            },
        ],
        "tamil_model": s.ollama_tamil_model,
        "language": s.language,
        "languages": [{"code": c, "label": get_profile(c).label} for c in SUPPORTED],
        "temperature": s.temperature,
        "max_tokens": s.max_tokens,
        "continuous_mode": s.continuous_mode,
        "auto_speak": s.auto_speak,
        "custom_system_prompt": s.custom_system_prompt,
        "ollama_model": s.ollama_model,
        "ollama_fast_model": s.ollama_fast_model,
        "ollama_quality_model": s.ollama_quality_model,
        "ollama_tamil_model": s.ollama_tamil_model,
        "whisper_model": s.active_whisper_model(),
        "piper_voice": s.active_piper_voice(),
        "groq_configured": bool(s.groq_api_key),
        "active_model": s.active_ollama_model(),
    }


@app.post("/settings/update")
async def update_settings(body: dict[str, Any]) -> dict[str, Any]:
    state = _state()
    s = state.settings
    if "language" in body and str(body["language"]).lower() in SUPPORTED:
        _apply_language(state, str(body["language"]).lower())
    if "preset" in body and str(body["preset"]).lower() in {"fast", "balanced", "quality"}:
        s.preset = str(body["preset"]).lower()
    if "temperature" in body:
        s.temperature = max(0.0, min(1.5, float(body["temperature"])))
    if "max_tokens" in body:
        s.max_tokens = max(64, min(2048, int(body["max_tokens"])))
    if "continuous_mode" in body:
        s.continuous_mode = bool(body["continuous_mode"])
    if "auto_speak" in body:
        s.auto_speak = bool(body["auto_speak"])
    if "custom_system_prompt" in body:
        s.custom_system_prompt = str(body["custom_system_prompt"] or "")
    return {"ok": True, **(await get_public_settings())}


@app.post("/settings/language")
async def set_language(body: dict[str, str]) -> dict[str, Any]:
    language = (body.get("language") or "").strip().lower()
    if language not in SUPPORTED:
        return {"ok": False, "error": f"language must be one of {list(SUPPORTED)}"}
    info = _apply_language(_state(), language)
    return {"ok": True, **info}


@app.post("/settings/preset")
async def set_preset(body: dict[str, str]) -> dict[str, Any]:
    preset = (body.get("preset") or "").strip().lower()
    if preset not in {"balanced", "fast", "quality"}:
        return {"ok": False, "error": "preset must be 'fast', 'balanced', or 'quality'"}
    state = _state()
    state.settings.preset = preset
    return {"ok": True, "preset": preset, "active_model": state.settings.active_ollama_model()}


async def _send(ws: WebSocket, payload: dict[str, Any]) -> None:
    await ws.send_text(json.dumps(payload))


def _transcribe_encoded(state: AppState, raw: bytes, fmt: str) -> str:
    """Decode a recorded clip and transcribe in the active language."""
    import tempfile
    from pathlib import Path

    lang = state.settings.language_profile().whisper_code
    suffix = f".{fmt}" if fmt else ".wav"
    if fmt in {"pcm", "pcm_s16le", "raw"}:
        return state.stt.transcribe_pcm16(raw, sample_rate=16000, language=lang)

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"utterance{suffix}"
        path.write_bytes(raw)
        if fmt in {"wav", "wave"}:
            return state.stt.transcribe_wav_bytes(raw, language=lang)
        return state.stt.transcribe_file(str(path), language=lang)


async def _run_assistant_turn(
    ws: WebSocket,
    state: AppState,
    session_id: str,
    user_text: str,
) -> None:
    await _send(ws, {"type": "transcript", "role": "user", "text": user_text})
    state.history.add(session_id, "user", user_text)

    messages = [{"role": "system", "content": state.settings.system_prompt()}]
    messages.extend(state.history.recent(session_id, limit=12))

    await _send(ws, {"type": "status", "phase": "thinking"})
    mode_info = await state.llm.health()
    await _send(ws, {"type": "mode", "mode": mode_info["mode"], "model": mode_info.get("model")})

    lang = state.settings.language
    assistant_buf = ""
    sentence_remainder = ""
    collected_actions: list[dict[str, Any]] = []
    try:
        async for token in state.llm.chat_stream(messages):
            assistant_buf += token
            await _send(ws, {"type": "assistant_delta", "text": token})
            sentence_remainder += token
            sentences, sentence_remainder = split_sentences(sentence_remainder, language=lang)
            for sentence in sentences:
                spoken, acts = split_actions(sentence)
                collected_actions.extend(acts)
                if spoken and state.settings.auto_speak:
                    await _speak(ws, state, spoken)
    except Exception as exc:
        logger.exception("LLM failed")
        await _send(ws, {"type": "error", "message": str(exc)})
        await _send(ws, {"type": "status", "phase": "idle"})
        return

    leftover = sentence_remainder.strip()
    if leftover:
        spoken, acts = split_actions(leftover)
        collected_actions.extend(acts)
        if spoken and state.settings.auto_speak:
            await _speak(ws, state, spoken)

    display_text, end_actions = split_actions(assistant_buf)
    for a in end_actions:
        if a not in collected_actions:
            collected_actions.append(a)

    if display_text.strip():
        state.history.add(session_id, "assistant", display_text.strip())
        await _send(ws, {"type": "assistant_done", "text": display_text.strip()})
    elif assistant_buf.strip():
        state.history.add(session_id, "assistant", assistant_buf.strip())
        await _send(ws, {"type": "assistant_done", "text": assistant_buf.strip()})

    for action in collected_actions:
        await _send(ws, {"type": "action", "action": action})

    await _send(ws, {"type": "status", "phase": "idle"})


async def _handle_utterance(
    ws: WebSocket,
    state: AppState,
    session_id: str,
    pcm: bytes,
    sample_rate: int,
) -> None:
    await _send(ws, {"type": "status", "phase": "transcribing"})
    lang = state.settings.language_profile().whisper_code
    text = await asyncio.to_thread(
        state.stt.transcribe_pcm16, pcm, sample_rate, lang
    )
    if not text:
        await _send(ws, {"type": "error", "message": "No speech detected / பேச்சு கண்டறியப்படவில்லை"})
        await _send(ws, {"type": "status", "phase": "idle"})
        return
    await _run_assistant_turn(ws, state, session_id, text)


async def _speak(ws: WebSocket, state: AppState, text: str) -> None:
    await _send(ws, {"type": "status", "phase": "speaking"})
    # Ensure Tamil/English voice matches current language
    state.tts.set_language(state.settings.language)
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

    profile = state.settings.language_profile()
    await _send(
        websocket,
        {
            "type": "ready",
            "session_id": session_id,
            "sample_rate": sample_rate,
            "protocol": "pcm_s16le_base64",
            "language": profile.code,
        },
    )
    mode_info = await state.llm.health()
    await _send(
        websocket,
        {"type": "mode", "mode": mode_info["mode"], "model": mode_info.get("model")},
    )
    await _send(
        websocket,
        {
            "type": "language",
            "language": profile.code,
            "label": profile.label,
            "tts_voice": state.settings.active_piper_voice(),
        },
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
                if "preset" in msg and msg["preset"] in {"balanced", "fast", "quality"}:
                    state.settings.preset = msg["preset"]
                if "language" in msg and msg["language"] in SUPPORTED:
                    info = _apply_language(state, msg["language"])
                    await _send(websocket, {"type": "language", **info})
                if "temperature" in msg:
                    state.settings.temperature = max(0.0, min(1.5, float(msg["temperature"])))
                if "max_tokens" in msg:
                    state.settings.max_tokens = max(64, min(2048, int(msg["max_tokens"])))
                if "continuous_mode" in msg:
                    state.settings.continuous_mode = bool(msg["continuous_mode"])
                if "auto_speak" in msg:
                    state.settings.auto_speak = bool(msg["auto_speak"])
                if "custom_system_prompt" in msg:
                    state.settings.custom_system_prompt = str(msg["custom_system_prompt"] or "")
                if "session_id" in msg and msg["session_id"]:
                    session_id = str(msg["session_id"])
                mode_info = await state.llm.health()
                await _send(
                    websocket,
                    {
                        "type": "config_ok",
                        "sample_rate": sample_rate,
                        "language": state.settings.language,
                        "preset": state.settings.preset,
                        "model": mode_info.get("model") or state.settings.active_ollama_model(),
                        "continuous_mode": state.settings.continuous_mode,
                        "temperature": state.settings.temperature,
                        "max_tokens": state.settings.max_tokens,
                        "auto_speak": state.settings.auto_speak,
                    },
                )

            elif mtype == "clear":
                state.history.clear(session_id)
                await _send(websocket, {"type": "cleared"})

            elif mtype == "text":
                user_text = (msg.get("text") or "").strip()
                if not user_text:
                    continue
                await _run_assistant_turn(websocket, state, session_id, user_text)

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
                b64 = msg.get("data") or ""
                fmt = (msg.get("format") or "wav").lower().lstrip(".")
                try:
                    raw_audio = base64.b64decode(b64)
                except Exception:
                    await _send(websocket, {"type": "error", "message": "Bad utterance audio"})
                    continue
                if not raw_audio:
                    await _send(websocket, {"type": "error", "message": "Empty recording"})
                    continue
                await _send(websocket, {"type": "status", "phase": "transcribing"})
                try:
                    text = await asyncio.to_thread(
                        _transcribe_encoded, state, raw_audio, fmt
                    )
                except Exception as exc:
                    logger.exception("STT failed")
                    await _send(websocket, {"type": "error", "message": f"STT failed: {exc}"})
                    await _send(websocket, {"type": "status", "phase": "idle"})
                    continue
                if not text:
                    await _send(
                        websocket,
                        {"type": "error", "message": "No speech detected / பேச்சு கண்டறியப்படவில்லை"},
                    )
                    await _send(websocket, {"type": "status", "phase": "idle"})
                    continue
                await _run_assistant_turn(websocket, state, session_id, text)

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

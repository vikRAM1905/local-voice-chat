# Local Voice Chat

Personal ChatGPT-style **voice assistant** that runs **open-source models on your Mac** (unlimited, free, private). iOS, Android, and browser clients connect to the Mac over LAN or Tailscale. Optional **Groq** free-tier cloud LLM fallback when Ollama is down.

## Architecture

- **Mac hub** (M4 Pro / 24 GB): FastAPI WebSocket server + faster-whisper (STT) + Ollama (LLM) + Piper TTS (macOS `say` fallback)
- **Clients**: Expo app (iOS / Android / Web) — hold-to-talk mic, live transcript, spoken replies
- **Modes**: `Local` (Ollama) → `Cloud` (Groq) → `Offline`

## Quick start

```bash
# One-time setup
./scripts/setup.sh

# Terminal 1 — AI backend on the Mac
./scripts/start-backend.sh

# Terminal 2 — Expo (scan QR for phone, or press w for browser)
./scripts/start-app.sh
```

Health check: [http://127.0.0.1:8787/health](http://127.0.0.1:8787/health)

### Phone on the same Wi‑Fi

1. Find your Mac LAN IP: `ipconfig getifaddr en0`
2. In the app **Settings**, set Server URL to `http://YOUR_LAN_IP:8787`
3. Hold the mic and speak

### Away from home (Tailscale)

1. Install [Tailscale](https://tailscale.com/) on Mac + phone and sign in
2. Use the Mac’s Tailscale IP (`100.x.x.x`) as the server URL: `http://100.x.x.x:8787`
3. Keep the Mac awake with the backend running

## Languages

| Language | STT | TTS | LLM replies |
|----------|-----|-----|-------------|
| English | Whisper `base` (`en`) | Piper `en_US-lessac-medium` | English |
| **தமிழ் (Tamil)** | Whisper `base` (`ta`) | Piper `ta_IN-google-medium` | Tamil script |

Switch in the app **Settings → Language / மொழி**, or set `LANGUAGE=ta` in `backend/.env`.

## Models (defaults for 24 GB)

| Preset | LLM | STT | TTS |
|--------|-----|-----|-----|
| Balanced | `qwen2.5:7b` | Whisper multilingual `base` | Piper EN / TA |
| Fast | `llama3.2:3b` (English) | same | same |

Tamil mode always uses the 7B model for better Tamil quality. Change preset in Settings or `PRESET=fast` in `backend/.env`.

## Cloud fallback (optional)

1. Create a free key at [console.groq.com](https://console.groq.com/)
2. Put it in `backend/.env`:

```env
GROQ_API_KEY=gsk_...
GROQ_MODEL=llama-3.1-8b-instant
```

When Ollama is unreachable, the backend uses Groq for **LLM text**. STT/TTS still need the Mac in v1.

## Project layout

```
local-voice-chat/
  backend/     FastAPI + Whisper + Ollama + Piper
  app/         Expo (iOS / Android / Web)
  scripts/     setup + start helpers
```

## WebSocket protocol (`/ws/voice`)

Client → server:

- `{ "type": "utterance", "format": "m4a"|"webm"|"wav", "data": "<base64>" }` — push-to-talk clip
- `{ "type": "text", "text": "..." }` — typed message
- `{ "type": "config", "preset": "balanced"|"fast" }`
- `{ "type": "clear" }` — clear history

Server → client:

- `transcript`, `assistant_delta`, `assistant_done`, `audio` (PCM16 base64), `mode`, `status`, `error`

## Smoke-test checklist

- [ ] `ollama list` shows `qwen2.5:7b` and/or `llama3.2:3b`
- [ ] `curl -s http://127.0.0.1:8787/health` → `"ok": true`, `"mode": "local"`
- [ ] Browser (`./scripts/start-app.sh web`): hold mic → transcript → spoken reply
- [ ] Phone on LAN: Settings URL = `http://<Mac-IP>:8787` → same flow
- [ ] Stop Ollama, set `GROQ_API_KEY`, type a message → badge shows **Cloud**

## Honest limits

- Phones do **not** run the big models; the Mac is required for voice (STT + TTS).
- Full voice without the Mac needs a later cloud STT/TTS path.
- First Whisper/Piper load can take ~10–30s; later turns are faster.

## License

Use freely for personal projects. Upstream models/tools have their own licenses (Ollama/Qwen/Llama, Whisper, Piper, Groq ToS).

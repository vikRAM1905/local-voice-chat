#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "==> Ensuring Ollama is installed"
if ! command -v ollama >/dev/null 2>&1; then
  brew install ollama
fi

echo "==> Starting Ollama service"
brew services start ollama >/dev/null 2>&1 || true
sleep 2

echo "==> Pulling LLM models (3B fast + 7B balanced)"
ollama pull llama3.2:3b
ollama pull qwen2.5:7b

echo "==> Creating Python 3.12 venv"
if [[ ! -x /opt/homebrew/bin/python3.12 ]]; then
  brew install python@3.12
fi
rm -rf backend/.venv
/opt/homebrew/bin/python3.12 -m venv backend/.venv
# shellcheck disable=SC1091
source backend/.venv/bin/activate
pip install --upgrade pip
pip install -r backend/requirements.txt

echo "==> Downloading Piper voice"
mkdir -p backend/voices
(
  cd backend
  # shellcheck disable=SC1091
  source .venv/bin/activate
  python -m piper_tts.download_voices en_US-lessac-medium --download-dir ./voices \
    || python -m piper.download_voices en_US-lessac-medium --download-dir ./voices \
    || echo "Piper voice download skipped — macOS say fallback will be used"
)

if [[ ! -f backend/.env ]]; then
  cp backend/.env.example backend/.env
  echo "Created backend/.env — add GROQ_API_KEY optionally for cloud LLM fallback"
fi

echo "==> Installing Expo app deps"
(
  cd app
  npm install
)

echo ""
echo "Setup complete."
echo "  Start backend:  ./scripts/start-backend.sh"
echo "  Start app:      ./scripts/start-app.sh"
echo "  Optional: set GROQ_API_KEY in backend/.env for cloud LLM fallback"

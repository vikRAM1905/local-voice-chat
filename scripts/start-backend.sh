#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"

if [[ ! -d .venv ]]; then
  echo "Missing backend/.venv — run ./scripts/setup.sh first"
  exit 1
fi

# shellcheck disable=SC1091
source .venv/bin/activate

# Ensure Ollama is up
if command -v brew >/dev/null 2>&1; then
  brew services start ollama >/dev/null 2>&1 || true
fi

export PYTHONPATH="$ROOT/backend${PYTHONPATH:+:$PYTHONPATH}"
exec python -m uvicorn app.main:app --host "${HOST:-0.0.0.0}" --port "${PORT:-8787}"

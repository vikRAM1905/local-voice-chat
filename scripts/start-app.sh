#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/app"

MODE="${1:-}"

case "$MODE" in
  web) exec npx expo start --web ;;
  ios) exec npx expo start --ios ;;
  android) exec npx expo start --android ;;
  *) exec npx expo start ;;
esac

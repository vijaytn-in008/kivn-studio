#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT/backend"
exec "$ROOT/.venv/bin/uvicorn" app.main:app --host "${CREATOROS_HOST:-127.0.0.1}" --port "${CREATOROS_PORT:-8000}"

#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -d "$ROOT_DIR/frontend/dist" ]; then
  echo "Building TicketCompare frontend..."
  (cd "$ROOT_DIR/frontend" && npm run build)
fi

if [ ! -d "$ROOT_DIR/backend/.venv" ]; then
  echo "Setting up Python backend environment..."
  (cd "$ROOT_DIR/backend" && uv venv --python 3.13 && uv pip install -e ".[dev]")
fi

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

echo "Starting TicketCompare at http://${HOST}:${PORT}"
cd "$ROOT_DIR/backend"
exec "$ROOT_DIR/backend/.venv/bin/uvicorn" app.main:app --host "$HOST" --port "$PORT"

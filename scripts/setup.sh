#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
VENV_PYTHON="$ROOT_DIR/.venv/bin/python"
CACHE_DIR="$ROOT_DIR/.cache"

cd "$ROOT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Error: Python 3.12 or later is required." >&2
  exit 1
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "Error: Node.js 22 or later (with npm) is required." >&2
  exit 1
fi

python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' || {
  echo "Error: Python 3.12 or later is required (found $(python3 --version))." >&2
  exit 1
}

if [[ ! -x "$VENV_PYTHON" ]]; then
  python3 -m venv "$ROOT_DIR/.venv"
fi

REQ_FILE="$ROOT_DIR/backend/requirements.txt"
if [[ -f "$ROOT_DIR/backend/requirements.lock.txt" ]]; then
  REQ_FILE="$ROOT_DIR/backend/requirements.lock.txt"
fi

"$VENV_PYTHON" -m pip install --disable-pip-version-check --cache-dir "$CACHE_DIR/pip" -r "$REQ_FILE"

(
  cd "$ROOT_DIR/frontend"
  if [[ -f package-lock.json ]]; then
    npm ci --cache "$CACHE_DIR/npm" --no-audit --no-fund
  else
    npm install --cache "$CACHE_DIR/npm" --no-audit --no-fund
  fi
  npm run build
)

echo "Setup complete. Run ./start.sh to open the writing workbench."

#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
VENV_PYTHON="$ROOT_DIR/.venv/bin/python"
DIST_INDEX="$ROOT_DIR/frontend/dist/index.html"

cd "$ROOT_DIR"

NEEDS_SETUP=0
if [[ ! -x "$VENV_PYTHON" || ! -f "$DIST_INDEX" ]]; then
  NEEDS_SETUP=1
elif ! "$VENV_PYTHON" -c "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('PIL') else 1)"; then
  NEEDS_SETUP=1
fi

if [[ "$NEEDS_SETUP" -eq 1 ]]; then
  echo "[Yantai] First run or missing build artifacts. Automatically preparing local environment..."
  bash "$SCRIPT_DIR/setup.sh"
fi

exec "$VENV_PYTHON" "$SCRIPT_DIR/serve.py" "$@"

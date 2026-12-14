#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
VENV_DIR="$ROOT_DIR/.venv"
VENV_PYTHON="$VENV_DIR/bin/python"
CACHE_DIR="$ROOT_DIR/.cache"
TOOLS_DIR="$ROOT_DIR/.tools"

cd "$ROOT_DIR"

detect_os() {
  case "$(uname -s)" in
    Darwin) echo "darwin" ;;
    Linux) echo "linux" ;;
    *) echo "unsupported" ;;
  esac
}

detect_arch() {
  case "$(uname -m)" in
    x86_64|amd64) echo "x64" ;;
    arm64|aarch64) echo "arm64" ;;
    *) echo "unsupported" ;;
  esac
}

download_file() {
  local url="$1"
  local dest="$2"
  if command -v curl >/dev/null 2>&1; then
    curl -fSL --connect-timeout 20 -o "$dest" "$url"
  elif command -v wget >/dev/null 2>&1; then
    wget -q --timeout=20 -O "$dest" "$url"
  else
    echo "Error: curl or wget is required to download portable runtimes." >&2
    return 1
  fi
}

fetch_text() {
  local url="$1"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --connect-timeout 20 "$url"
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- --timeout=20 "$url"
  else
    return 1
  fi
}

sha256_file() {
  local target="$1"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$target" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$target" | awk '{print $1}'
  else
    echo ""
  fi
}

test_python_312() {
  local exe="$1"
  "$exe" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1
}

test_system_python_312() {
  local exe="$1"
  "$exe" -c 'import sys, venv, ensurepip; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1
}

find_system_python_312() {
  local cand
  for cand in python3.13 python3.12 python3; do
    if command -v "$cand" >/dev/null 2>&1 && test_system_python_312 "$cand"; then
      command -v "$cand"
      return 0
    fi
  done
  return 1
}

ensure_portable_uv() {
  if command -v uv >/dev/null 2>&1; then
    command -v uv
    return 0
  fi
  local local_uv="$TOOLS_DIR/uv/uv"
  if [[ -x "$local_uv" ]]; then
    echo "$local_uv"
    return 0
  fi

  local os_name arch_name uv_target uv_url archive
  os_name="$(detect_os)"
  arch_name="$(detect_arch)"
  case "${os_name}-${arch_name}" in
    darwin-arm64) uv_target="uv-aarch64-apple-darwin.tar.gz" ;;
    darwin-x64)   uv_target="uv-x86_64-apple-darwin.tar.gz" ;;
    linux-x64)    uv_target="uv-x86_64-unknown-linux-gnu.tar.gz" ;;
    linux-arm64)  uv_target="uv-aarch64-unknown-linux-gnu.tar.gz" ;;
    *)
      echo "Error: Unsupported platform ${os_name}-${arch_name} for portable uv bootstrap. Please install Python 3.12+ manually." >&2
      return 1
      ;;
  esac

  uv_url="${YANTAI_UV_URL:-https://github.com/astral-sh/uv/releases/latest/download/${uv_target}}"
  mkdir -p "$CACHE_DIR" "$TOOLS_DIR/uv"
  archive="$CACHE_DIR/$uv_target"

  echo "[Yantai] Python 3.12+ (with venv) not found. Downloading portable uv to install isolated Python 3.12..." >&2
  download_file "$uv_url" "$archive"
  tar -xzf "$archive" -C "$TOOLS_DIR/uv"
  local found
  found="$(find "$TOOLS_DIR/uv" -type f -name uv 2>/dev/null | sed -n '1p')"
  if [[ -z "$found" ]]; then
    echo "Error: Failed to locate uv binary after extraction." >&2
    return 1
  fi
  if [[ "$found" != "$local_uv" ]]; then
    cp "$found" "$local_uv"
  fi
  chmod +x "$local_uv"
  echo "$local_uv"
}

test_node_20_plus() {
  local node_exe="$1"
  local ok
  ok="$("$node_exe" -p "parseInt(process.versions.node.split('.')[0], 10) >= 20 ? 'ok' : 'old'" 2>/dev/null || true)"
  [[ "$ok" == "ok" ]]
}

ensure_node_on_path() {
  # 1. Reuse previously downloaded portable Node in .tools/node
  if [[ -d "$TOOLS_DIR/node" ]]; then
    local existing_node
    existing_node="$(find "$TOOLS_DIR/node" -maxdepth 3 -type f -path '*/bin/node' 2>/dev/null | sed -n '1p' || true)"
    if [[ -n "$existing_node" ]] && test_node_20_plus "$existing_node"; then
      export PATH="$(dirname "$existing_node"):$PATH"
      return 0
    fi
  fi

  # 2. Check system Node 20+ and npm
  if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 && test_node_20_plus "$(command -v node)"; then
    return 0
  fi

  # 3. Download portable Node 22 LTS into .tools/node with SHA-256 verification
  local os_name arch_name suffix
  os_name="$(detect_os)"
  arch_name="$(detect_arch)"
  case "${os_name}-${arch_name}" in
    darwin-arm64) suffix="darwin-arm64.tar.gz" ;;
    darwin-x64)   suffix="darwin-x64.tar.gz" ;;
    linux-x64)    suffix="linux-x64.tar.gz" ;;
    linux-arm64)  suffix="linux-arm64.tar.gz" ;;
    *)
      echo "Error: Unsupported platform ${os_name}-${arch_name} for portable Node.js bootstrap. Please install Node.js 22+ manually." >&2
      return 1
      ;;
  esac

  local mirrors=()
  if [[ -n "${YANTAI_NODE_BASE_URL:-}" ]]; then
    mirrors+=("${YANTAI_NODE_BASE_URL%/}")
  else
    mirrors+=("https://nodejs.org/dist/latest-v22.x")
    mirrors+=("https://npmmirror.com/mirrors/node/latest-v22.x")
  fi

  mkdir -p "$CACHE_DIR" "$TOOLS_DIR/node"
  echo "[Yantai] Node.js 20+ not found. Downloading portable Node.js 22 into .tools/node..."

  local selected_base="" filename="" expected_hash="" base shasums line
  for base in "${mirrors[@]}"; do
    if shasums="$(fetch_text "$base/SHASUMS256.txt" 2>/dev/null)"; then
      line="$(printf '%s\n' "$shasums" | grep -E "^[0-9a-fA-F]{64}[[:space:]]+node-v22\.[0-9]+\.[0-9]+-${suffix}$" | sed -n '1p' || true)"
      if [[ -n "$line" ]]; then
        expected_hash="$(printf '%s' "$line" | awk '{print tolower($1)}')"
        filename="$(printf '%s' "$line" | awk '{print $2}')"
        selected_base="$base"
        break
      fi
    fi
  done

  if [[ -z "$filename" ]]; then
    echo "Error: Could not resolve Node.js 22 archive from mirrors. Please check network or install Node.js 22+ manually." >&2
    return 1
  fi

  local archive="$CACHE_DIR/$filename"
  local need_download=1
  if [[ -f "$archive" ]]; then
    local existing_hash
    existing_hash="$(sha256_file "$archive" | tr '[:upper:]' '[:lower:]')"
    if [[ -n "$existing_hash" && "$existing_hash" == "$expected_hash" ]]; then
      need_download=0
    fi
  fi

  if [[ "$need_download" -eq 1 ]]; then
    echo "[Yantai] Downloading $filename ..."
    download_file "$selected_base/$filename" "$archive"
    local actual_hash
    actual_hash="$(sha256_file "$archive" | tr '[:upper:]' '[:lower:]')"
    if [[ -n "$actual_hash" && "$actual_hash" != "$expected_hash" ]]; then
      rm -f "$archive"
      echo "Error: SHA-256 mismatch for $filename" >&2
      return 1
    fi
  fi

  echo "[Yantai] Extracting portable Node.js..."
  tar -xzf "$archive" -C "$TOOLS_DIR/node"
  local portable_node
  portable_node="$(find "$TOOLS_DIR/node" -maxdepth 3 -type f -path '*/bin/node' 2>/dev/null | sed -n '1p' || true)"
  if [[ -z "$portable_node" ]]; then
    echo "Error: Failed to locate node binary after extraction." >&2
    return 1
  fi
  export PATH="$(dirname "$portable_node"):$PATH"
}

REQ_FILE="$ROOT_DIR/backend/requirements.txt"
if [[ -f "$ROOT_DIR/backend/requirements.lock.txt" ]]; then
  REQ_FILE="$ROOT_DIR/backend/requirements.lock.txt"
fi

# 1. Provision Python 3.12 virtual environment and backend dependencies
USED_UV=0
if [[ ! -x "$VENV_PYTHON" ]] || ! test_python_312 "$VENV_PYTHON"; then
  rm -rf "$VENV_DIR"
  if SYS_PYTHON="$(find_system_python_312)"; then
    echo "[Yantai] Creating virtual environment .venv using $SYS_PYTHON ..."
    "$SYS_PYTHON" -m venv "$VENV_DIR"
  else
    UV_BIN="$(ensure_portable_uv)"
    export UV_PYTHON_INSTALL_DIR="$TOOLS_DIR/python"
    export UV_CACHE_DIR="$CACHE_DIR/uv"
    echo "[Yantai] Installing isolated Python 3.12 and creating .venv via uv..."
    "$UV_BIN" venv --python 3.12 --seed "$VENV_DIR"
    USED_UV=1
  fi
fi

echo "[Yantai] Installing backend dependencies..."
if [[ "$USED_UV" -eq 1 ]]; then
  UV_BIN="$(ensure_portable_uv)"
  export UV_CACHE_DIR="$CACHE_DIR/uv"
  "$UV_BIN" pip install --python "$VENV_PYTHON" -r "$REQ_FILE"
else
  "$VENV_PYTHON" -m pip install --disable-pip-version-check --cache-dir "$CACHE_DIR/pip" -r "$REQ_FILE"
fi

# 2. Provision Node.js and build frontend
ensure_node_on_path
echo "[Yantai] Installing frontend dependencies and building UI..."
(
  cd "$ROOT_DIR/frontend"
  if [[ -f package-lock.json ]]; then
    npm ci --cache "$CACHE_DIR/npm" --no-audit --no-fund
  else
    npm install --cache "$CACHE_DIR/npm" --no-audit --no-fund
  fi
  npm run build
)

echo "[Yantai] Setup complete. Run ./start.sh to open the writing workbench."

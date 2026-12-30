#!/usr/bin/env bash
# Native Ubuntu installer for RySRT Japanese-to-English CPU service.
set -Eeuo pipefail
trap 'echo "Installation failed at line $LINENO. See the error above." >&2' ERR
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$APP_DIR"
SERVICE="rysrt-ja-en.service"
PORT=8501
THREADS="$(nproc)"
(( THREADS > 4 )) && THREADS=4
LISTEN="127.0.0.1"
UPLOAD_MB=512
INSTALL_SERVICE=1
CONVERTER_DIR=""

usage() {
    cat <<'HELP'
Usage: bash install-aio.sh [--port 8501] [--threads 4]
       [--listen 127.0.0.1] [--upload-mb 512] [--no-service]
Run as your regular Ubuntu user (sudo access is required).
For security, the web service listens on localhost by default.
HELP
}
while (( $# )); do
    case "$1" in
        --port|--threads|--listen|--upload-mb)
            if (( $# < 2 )); then usage; exit 2; fi
            case "$1" in
                --port) PORT="$2";;
                --threads) THREADS="$2";;
                --listen) LISTEN="$2";;
                --upload-mb) UPLOAD_MB="$2";;
            esac
            shift 2;;
        --no-service) INSTALL_SERVICE=0; shift;;
        -h|--help) usage; exit 0;;
        *) echo "Unknown argument: $1" >&2; usage; exit 2;;
    esac
done
for value in "$PORT" "$THREADS" "$UPLOAD_MB"; do
    [[ "$value" =~ ^[1-9][0-9]{0,5}$ ]] || { echo "Invalid numeric option: $value" >&2; exit 2; }
done
(( PORT >= 1024 && PORT <= 65535 && THREADS <= 16 && THREADS <= $(nproc) && UPLOAD_MB <= 4096 )) ||
    { echo "Use port 1024–65535, threads 1–min(16,nproc), upload 1–4096 MiB." >&2; exit 2; }
[[ "$LISTEN" =~ ^[0-9.]+$ ]] || { echo "Use an IPv4 address for --listen." >&2; exit 2; }
if [[ "$LISTEN" != "127.0.0.1" ]]; then
    echo "WARNING: the Web UI has no authentication. Only expose it on a trusted network." >&2
fi
[[ "$(id -u)" != 0 ]] || { echo "Run as the normal Ubuntu user, not root." >&2; exit 1; }
[[ -f ja_en.py && -f requirements-aio.txt && -f tinyasr_core.py ]] ||
    { echo "Run from the RySRT feature branch checkout." >&2; exit 1; }
# Avoid systemd argument interpolation and path ambiguity.
[[ "$APP_DIR" =~ ^/[A-Za-z0-9_./-]+$ && "$HOME" =~ ^/[A-Za-z0-9_./-]+$ ]] ||
    { echo "Install into an ordinary absolute path without spaces or special characters." >&2; exit 1; }
USER_NAME="$(id -un)"
[[ "$USER_NAME" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "Unsupported username." >&2; exit 1; }
command -v sudo >/dev/null || { echo "sudo is required." >&2; exit 1; }

echo "[1/6] Installing Ubuntu packages"
sudo apt-get update
sudo apt-get install -y git curl ca-certificates build-essential ffmpeg python3 python3-venv libportaudio2 libgomp1 util-linux
python3 - "$LISTEN" <<'PY'
import ipaddress, sys
ipaddress.IPv4Address(sys.argv[1])
PY

# Choose an installed interpreter supported by the pinned wheel ecosystem.
if [[ -n "${PYTHON_BIN:-}" ]]; then
    PYTHON="$(command -v "$PYTHON_BIN")"
else
    PYTHON=""
    for candidate in python3.12 python3.11 python3.13 python3.10 python3; do
        if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; assert (3,10) <= sys.version_info[:2] <= (3,13)' 2>/dev/null; then
            PYTHON="$(command -v "$candidate")"
            break
        fi
    done
fi
[[ -n "$PYTHON" ]] || { echo "Install Python 3.10–3.13 with its venv package; then set PYTHON_BIN (for example python3.12)." >&2; exit 1; }
"$PYTHON" -c 'import sys; assert (3,10) <= sys.version_info[:2] <= (3,13)'
# Ubuntu may have a non-default Python but no matching venv package.
PYVER="$("$PYTHON" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if ! "$PYTHON" -c 'import ensurepip' >/dev/null 2>&1; then
    sudo apt-get install -y "python${PYVER}-venv"
fi

exec 9>"$APP_DIR/.rysrt-install.lock"
flock -n 9 || { echo "Another installer is running." >&2; exit 1; }

echo "[2/6] Preparing Rust"
export PATH="$HOME/.cargo/bin:$PATH"
if ! command -v cargo >/dev/null || ! cargo --version | "$PYTHON" -c 'import sys,re; m=re.search(r"cargo (\d+)\.(\d+)",sys.stdin.read()); sys.exit(not (m and tuple(map(int,m.groups())) >= (1,85)))'; then
    if command -v rustup >/dev/null; then
        rustup update stable
        rustup default stable
    else
        rustup_script="$(mktemp)"
        curl --proto '=https' --tlsv1.2 --fail --silent --show-error https://sh.rustup.rs -o "$rustup_script"
        sh "$rustup_script" -y --profile minimal --default-toolchain stable
        rm -f "$rustup_script"
    fi
fi
cargo --version

echo "[3/6] Installing headless Python runtime"
if [[ ! -x .venv/bin/python ]]; then
    "$PYTHON" -m venv .venv
fi
VENV="$APP_DIR/.venv"
"$VENV/bin/python" -c 'import sys; assert (3,10) <= sys.version_info[:2] <= (3,13)'
"$VENV/bin/python" -m pip install --upgrade pip
"$VENV/bin/python" -m pip install -r requirements-aio.txt
"$VENV/bin/python" -c 'import ctranslate2; assert "int8" in ctranslate2.get_supported_compute_types("cpu"), "CPU does not support INT8"'

cleanup() {
    [[ -z "$CONVERTER_DIR" ]] || rm -rf -- "$CONVERTER_DIR"
}
trap cleanup EXIT
export HF_HUB_DISABLE_TELEMETRY=1
echo "[4/6] Preparing INT8 model and TinyASR"
if ! "$VENV/bin/python" -c 'from ja_en import model_ready,MODEL_DIR; raise SystemExit(not model_ready(MODEL_DIR))'; then
    CONVERTER_DIR="$(mktemp -d "${TMPDIR:-/tmp}/rysrt-convert.XXXXXX")"
    "$VENV/bin/python" -m venv "$CONVERTER_DIR/venv"
    CONV="$CONVERTER_DIR/venv"
    "$CONV/bin/python" -m pip install --upgrade pip
    "$CONV/bin/python" -m pip install 'torch>=2.6' --index-url https://download.pytorch.org/whl/cpu
    "$CONV/bin/python" -m pip install -r requirements-translation.txt
    "$VENV/bin/python" ja_en.py --prepare --threads "$THREADS" --converter "$CONV/bin/ct2-transformers-converter"
    cleanup
    CONVERTER_DIR=""
else
    "$VENV/bin/python" ja_en.py --prepare --threads "$THREADS"
fi

echo "[5/6] Running automated tests"
"$VENV/bin/python" -m unittest -v test_ja_en
"$VENV/bin/python" -m py_compile ja_en.py ja_en_web.py

echo "[6/6] Configuring systemd"
if (( INSTALL_SERVICE )); then
    UNIT="/etc/systemd/system/$SERVICE"
    if sudo test -e "$UNIT" && ! sudo grep -q '^# Managed by RySRT install-aio.sh$' "$UNIT"; then
        echo "Refusing to replace an unrelated service: $UNIT" >&2
        exit 1
    fi
    sudo tee "$UNIT" >/dev/null <<UNITFILE
# Managed by RySRT install-aio.sh
[Unit]
Description=RySRT Japanese-to-English subtitles (CPU INT8)
After=network.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$APP_DIR
Environment=HOME=$HOME
Environment=HF_HUB_OFFLINE=1
Environment=HF_HUB_DISABLE_TELEMETRY=1
Environment=RYSRT_MAX_THREADS=$THREADS
ExecStart=$VENV/bin/python -m streamlit run $APP_DIR/ja_en_web.py --server.address $LISTEN --server.port $PORT --server.headless true --server.maxUploadSize $UPLOAD_MB --browser.gatherUsageStats false
Restart=on-failure
RestartSec=5
Nice=10
CPUWeight=50
NoNewPrivileges=true
PrivateTmp=true
UMask=0077

[Install]
WantedBy=multi-user.target
UNITFILE
    sudo systemctl daemon-reload
    sudo systemctl enable "$SERVICE"
    sudo systemctl restart "$SERVICE"
    HEALTH_HOST="$LISTEN"
    [[ "$HEALTH_HOST" != "0.0.0.0" ]] || HEALTH_HOST="127.0.0.1"
    healthy=0
    for _ in $(seq 1 30); do
        if curl --fail --silent --max-time 2 "http://$HEALTH_HOST:$PORT/_stcore/health" >/dev/null; then healthy=1; break; fi
        sleep 1
    done
    if (( ! healthy )); then
        sudo journalctl -u "$SERVICE" --no-pager -n 30
        echo "Service health check failed." >&2
        exit 1
    fi
    echo "RySRT listening at http://$LISTEN:$PORT"
    if [[ "$LISTEN" == "127.0.0.1" ]]; then
        echo "Connect from your Mac: ssh -L $PORT:127.0.0.1:$PORT $USER_NAME@$(hostname)"
        echo "Then open http://localhost:$PORT"
    fi
    echo "Logs: sudo journalctl -u $SERVICE -f"
else
    echo "Service creation skipped. Run: $VENV/bin/python -m streamlit run ja_en_web.py --server.address $LISTEN --server.port $PORT"
fi
echo "Installation complete."

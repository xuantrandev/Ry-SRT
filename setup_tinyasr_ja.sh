#!/usr/bin/env bash
# Prepare the standalone Japanese transcription workflow; never starts a media job.
set -euo pipefail
if [[ $# -gt 0 ]]; then
    if [[ $# -eq 1 && "$1" == --help ]]; then
        printf 'Usage: bash setup_tinyasr_ja.sh\nRequires Linux, Python 3.10+ with venv, Rust/Cargo, a C compiler, Git, curl, gzip, and FFmpeg.\nSee AGENTS.md for new-host prerequisite commands. Does not transcribe any media.\n'
        exit 0
    fi
    printf 'Usage: bash setup_tinyasr_ja.sh\n' >&2
    exit 2
fi
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ "$(uname -s)" != Linux ]]; then
    printf 'This standalone workflow currently supports Linux only.\n' >&2
    exit 1
fi
python_bin="${PYTHON:-python3}"
cargo_bin="${CARGO:-$(command -v cargo || true)}"
if [[ -z "$cargo_bin" && -x "$HOME/.cargo/bin/cargo" ]]; then
    cargo_bin="$HOME/.cargo/bin/cargo"
fi
for required in "$python_bin" "${cargo_bin:-cargo}" cc git curl gzip sha256sum ffmpeg ffprobe; do
    if ! command -v "$required" >/dev/null 2>&1; then
        printf 'Missing prerequisite: %s. Follow new-host setup in AGENTS.md.\n' "$required" >&2
        exit 1
    fi
done
"$python_bin" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10+ is required")'
if [[ ! -d "$project_dir/.venv" ]]; then
    "$python_bin" -m venv "$project_dir/.venv"
fi
if [[ ! -x "$project_dir/.venv/bin/python" ]]; then
    printf 'Broken .venv; recreate it on this host (do not copy virtual environments between hosts).\n' >&2
    exit 1
fi
revision=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
source_dir="$project_dir/tinyasr_data/engine-src"
models_dir="$project_dir/tinyasr_data/models"
mkdir -p "$models_dir"
if [[ ! -e "$source_dir" ]]; then
    git init "$source_dir"
    git -C "$source_dir" remote add origin https://github.com/dkaraush/tinyasr.git
    git -C "$source_dir" config remote.origin.promisor true
    git -C "$source_dir" config remote.origin.partialclonefilter blob:none
    git -C "$source_dir" fetch --filter=blob:none --depth 1 origin "$revision"
    git -C "$source_dir" sparse-checkout init --cone
    git -C "$source_dir" sparse-checkout set src include
    git -C "$source_dir" checkout --detach "$revision"
fi
if [[ "$(git -C "$source_dir" rev-parse HEAD)" != "$revision" ]]; then
    printf 'Existing engine source differs from the pinned revision. Preserve/move %s and rerun setup.\n' "$source_dir" >&2
    exit 1
fi
"$project_dir/.venv/bin/python" - "$source_dir/Cargo.toml" <<'PY'
from pathlib import Path
import sys
manifest = Path(sys.argv[1])
source = manifest.read_text()
original = 'crate-type = ["rlib", "staticlib"]'
shared = 'crate-type = ["cdylib"]'
if original not in source and shared not in source:
    raise SystemExit('Unexpected engine manifest; refusing to modify crate-type')
if original in source:
    manifest.write_text(source.replace(original, shared))
PY
"$cargo_bin" build --release --features c-api --manifest-path "$source_dir/Cargo.toml" --target-dir "$source_dir/target"
temp_dir="$(mktemp -d "$project_dir/tinyasr_data/setup-ja.XXXXXXXX")"
trap 'rm -rf -- "$temp_dir"' EXIT
fetch_model() {
    local name="$1" expected_hash="$2"
    if [[ -f "$models_dir/$name" ]] && printf '%s  %s\n' "$expected_hash" "$models_dir/$name" | sha256sum --check --status; then
        printf 'Verified existing %s\n' "$name"
        return
    fi
    curl -fL --retry 3 "https://raw.githubusercontent.com/dkaraush/tinyasr/$revision/models/$name.gz" -o "$temp_dir/$name.gz"
    gzip -dc "$temp_dir/$name.gz" > "$temp_dir/$name"
    printf '%s  %s\n' "$expected_hash" "$temp_dir/$name" | sha256sum --check --status
    mv -- "$temp_dir/$name" "$models_dir/$name"
}
fetch_model ja.tzf a26b9d0a81371d26fd8bb53feff6488051496d9843da86a74f5838dc560b6da8
fetch_model silero_vad.onnx f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31
"$project_dir/.venv/bin/python" - "$project_dir" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
sys.path.insert(0, str(root / 'tools'))
from transcribe_ja import Engine
engine = Engine(root / 'tinyasr_data/engine-src/target/release/libtinyasr.so',
                root / 'tinyasr_data/models/ja.tzf', root / 'tinyasr_data/models/silero_vad.onnx', 2, 4, 'ja')
try:
    engine.push(bytes(16000 * 4))
    assert not [word for piece in engine.drain() for word in piece]
    engine.file_finish(engine.handle)
    assert not [word for piece in engine.drain() for word in piece]
    print('Japanese model and native API verified using synthetic silence.')
finally:
    engine.close()
PY
printf 'Setup complete. No media was transcribed.\nRun: bash "%s/transcribe_ja.sh" /path/to/video.mp4\n' "$project_dir"

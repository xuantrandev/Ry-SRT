#!/usr/bin/env bash
# Run from any directory. With no arguments, process the originally requested video.
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ ! -x "$project_dir/.venv/bin/python" ]]; then
    printf 'Missing environment: %s/.venv/bin/python\nSee AGENTS.md for setup.\n' "$project_dir" >&2
    exit 1
fi
if [[ $# -eq 0 ]]; then
    set -- /nas/SR/myVideo.mp4
fi
exec "$project_dir/.venv/bin/python" "$project_dir/tools/transcribe_ja.py" "$@"

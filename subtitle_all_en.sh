#!/usr/bin/env bash
# Recursively generate missing English subtitles with short cues; run manually from any directory.
set -euo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
python_bin="${RYSRT_PYTHON:-$project_dir/.venv/bin/python}"
if [[ ! -x "$python_bin" ]]; then
    printf 'Python environment missing: %s\nRun setup_tinyasr_ja.sh or set RYSRT_PYTHON to a Python executable.\n' "$python_bin" >&2
    exit 1
fi
exec "$python_bin" "$project_dir/tools/subtitle_all_en.py" "$@"

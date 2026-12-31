# Japanese subtitle workflow

## Current task and status

The user wants Japanese subtitles for `/nas/SR/myVideo.mp4`, without translation.
They explicitly requested **manual execution of the full job**. Setup is complete;
the full video has not been transcribed and no final subtitle file has been created.
Do not launch that full job on the user's behalf unless they subsequently request it.

The video is 8,852.315 seconds (2:27:32.315), with a 48 kHz stereo AAC first audio
stream. Expected output: `/nas/SR/rbd-375-C.ja.srt`. The original video is not modified.

## Installed tools and data

Project location on this host: `/home/ubuntu/Ry-SRT`.

| Item | Actual location / version |
| --- | --- |
| Repeatable setup | `/home/ubuntu/Ry-SRT/setup_tinyasr_ja.sh` |
| Manual launcher | `/home/ubuntu/Ry-SRT/transcribe_ja.sh` |
| Standalone implementation | `/home/ubuntu/Ry-SRT/tools/transcribe_ja.py` |
| Python environment | `/home/ubuntu/Ry-SRT/.venv/bin/python`, Python 3.14.4 |
| FFmpeg and FFprobe | `/usr/bin/ffmpeg`, `/usr/bin/ffprobe`, 8.0.1-3ubuntu2 |
| C/C++ build tools | `/usr/bin/cc`, GCC 15.2.0; installed via `build-essential` |
| Rust and Cargo | `/home/ubuntu/.cargo/bin/`, version 1.101.0 |
| Rust toolchain data | `/home/ubuntu/.rustup/` |
| tinyasr source | `/home/ubuntu/Ry-SRT/tinyasr_data/engine-src/` |
| Native shared library | `tinyasr_data/engine-src/target/release/libtinyasr.so` relative to project |
| Japanese model | `/home/ubuntu/Ry-SRT/tinyasr_data/models/ja.tzf` |
| Silero VAD | `/home/ubuntu/Ry-SRT/tinyasr_data/models/silero_vad.onnx` |
| Per-run progress/error logs | `/home/ubuntu/Ry-SRT/tinyasr_data/jobs/<input-stem>-<timestamp>.log` |

tinyasr source revision: `c2e03f26442ab2e4b9e14c3919a85eede2f86d84` from
<https://github.com/dkaraush/tinyasr>. The standalone adapter requires **C API v10**.
Both compressed model downloads were verified against the Git blob IDs in that
revision. Uncompressed SHA-256 hashes:

```text
a26b9d0a81371d26fd8bb53feff6488051496d9843da86a74f5838dc560b6da8  ja.tzf
f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31  silero_vad.onnx
```

This command uses only Python's standard library, the native engine, and system
FFmpeg. No pip packages or desktop UI dependencies are needed. `.venv/` and
`tinyasr_data/` are already ignored by Git. Do not commit models or build artifacts.
Rust installation did not modify shell startup files; use `~/.cargo/bin/cargo`
explicitly or source `~/.cargo/env` when building.

## Run manually

The launcher resolves its project directory, so it works from any working directory
without activating the environment. No arguments selects the originally requested video:

```bash
/home/ubuntu/Ry-SRT/transcribe_ja.sh
```

Other files, output paths, and optional short excerpts:

```bash
/home/ubuntu/Ry-SRT/transcribe_ja.sh /path/to/video.mp4
/home/ubuntu/Ry-SRT/transcribe_ja.sh /path/to/video.mp4 -o /path/to/subtitles.ja.srt
/home/ubuntu/Ry-SRT/transcribe_ja.sh /nas/SR/myVideo.mp4 --start 60 --duration 30 -o /tmp/rbd-375-C.sample.ja.srt
/home/ubuntu/Ry-SRT/transcribe_ja.sh --help
```

Defaults: language `ja` (Kanji + Kana), two CPU threads, beam width 4, built-in
Silero VAD, first audio stream decoded to mono float32 at 16 kHz. The model also
advertises `ja-Hira` and `ja-Kana`; select with `--language` if explicitly wanted.
Excerpt timestamps retain the `--start` offset, allowing alignment against the
original video. Use a distinct output name for samples. Optional environment
activation: `source /home/ubuntu/Ry-SRT/.venv/bin/activate`.

Output is UTF-8 SRT, normally at most 20 Japanese characters per line, two lines
per cue, and five seconds per cue. Splits follow native timed units, pauses, and
Japanese sentence punctuation. A single native unit longer than the limits remains
intact; the command does not invent character timings. Japanese units are joined
without added spaces. Translation and burned-in subtitles are not included.

During a run, committed cues are appended to `<output>.partial`. Logs report decoded
audio position, cue count, and speed about every ten seconds of processing. After
successful decoding and recognition, the partial file is atomically renamed to the
final output using Linux `renameat2(RENAME_NOREPLACE)`. Existing outputs or partial
files are rejected, and failures keep the partial file. Ctrl+C stops the run.
There is no automatic resume: preserve or move an interrupted partial file, then
rerun with a fresh output path. An empty/silent input does not create a final SRT.

To follow a run, use the exact log path printed at startup:

```bash
tail -f /home/ubuntu/Ry-SRT/tinyasr_data/jobs/<printed-log-name>.log
```

## Set up again on a new host

The standalone launcher currently supports **Linux** (including Ubuntu under WSL).
The paths and installed versions above describe the original host only; the scripts
resolve their own checkout directory and do not require `/home/ubuntu/Ry-SRT`.

1. Copy this source checkout to the new host, including `setup_tinyasr_ja.sh`,
   `transcribe_ja.sh`, `tools/transcribe_ja.py`, and this `AGENTS.md`. Alternatively,
   clone a repository revision containing these files once they have been committed.
   Do not copy `.venv/`, compiled engine artifacts, or Rust toolchains from the old
   host; setup recreates the environment and builds for the new CPU architecture.
2. On Debian/Ubuntu, install the system prerequisites:

   ```bash
   sudo apt-get update
   sudo apt-get install -y --no-install-recommends build-essential python3 python3-venv git curl ca-certificates gzip coreutils ffmpeg
   ```

3. If Rust/Cargo is absent, install the tested toolchain for your user (no sudo):

   ```bash
   curl --proto '=https' --tlsv1.2 -fsSL https://sh.rustup.rs -o /tmp/rysrt-rustup-init.sh
   sh /tmp/rysrt-rustup-init.sh -y --profile minimal --default-toolchain 1.101.0 --no-modify-path
   ```

   Setup finds Cargo on `PATH` or at `~/.cargo/bin/cargo`. A compatible existing
   Rust installation can be reused. On other Linux distributions install equivalent
   packages, including the C linker, Python 3.10+ with venv, and FFmpeg/FFprobe.

4. From the transferred source directory, run setup:

   ```bash
   cd /path/to/Ry-SRT
   bash setup_tinyasr_ja.sh
   ```

   This creates `.venv/`, fetches the pinned tinyasr revision into
   `tinyasr_data/engine-src/`, adjusts its crate type to `cdylib`, builds
   `target/release/libtinyasr.so`, downloads the Japanese model and VAD, verifies
   their SHA-256 hashes, and tests the native API with synthetic silence. It never
   starts transcription. No pip packages are needed. Initial setup needs network
   access; subsequent transcription works offline.

5. Make the video available on that host (mount the NAS separately or copy the
   video), then supply its actual local path:

   ```bash
   bash transcribe_ja.sh --help
   bash transcribe_ja.sh /path/on/new/host/video.mp4 -o /path/on/new/host/video.ja.srt
   ```

   The input must be readable and the output directory must exist and be writable.
   Running without arguments still selects `/nas/SR/myVideo.mp4`; pass a path
   explicitly when the new host uses a different mount point. The filesystem must
   support Linux atomic no-replace rename. This was checked on the original NAS.

For a manual short sample before a full run:

```bash
bash transcribe_ja.sh /path/to/video.mp4 --start 60 --duration 30 -o /tmp/sample.ja.srt
```

Setup can be rerun: it reuses `.venv/` and the pinned source, rebuilds the engine,
and verifies existing models before deciding whether downloads are needed. It
refuses a source directory at another revision rather than resetting it. Preserve
or move that directory before setting up the pinned version. For a broken/copied
`.venv/`, move it aside and rerun setup. Optional overrides are `PYTHON=/path/to/python3`
and `CARGO=/path/to/cargo`. These scripts do not install or configure the desktop UI.

Do not update upstream blindly: native function signatures must match the Python
adapter exactly. The script pins the same revision and model hashes documented above.

The repository's original `tinyasr_core.py` desktop wrapper targets an older API.
It was not changed; do not use the app with this v10 shared library until that
wrapper is migrated. Use `transcribe_ja.sh` for this workflow.

## Verification completed

- New-host setup was exercised in a fresh temporary directory on this Linux host:
  new virtual environment, pinned sparse source fetch, native compilation, VAD
  download, model hash verification, and launcher invocation from another directory.
  The path included spaces. Setup rerun against the existing installation also passed.
- Six new tests cover Japanese formatting, timing validation, wrapping, and safe publication.
- All 31 existing subtitle unit tests pass.
- The actual native Japanese model loads and processes one second of synthetic silence.
- A CLI smoke test verifies silence failure handling and existing-output protection,
  including invocation from another working directory.
- Atomic no-overwrite publication was checked in a temporary directory on `/nas/SR`.
- Only video metadata was inspected; speech accuracy and real-video alignment have
  not been assessed because the user will execute transcription manually.

Run the targeted checks from the project directory:

```bash
.venv/bin/python -m unittest discover -s tests -p test_transcribe_ja.py -v
.venv/bin/python -m unittest discover -s tests -p test_subtitle_srt.py
bash -n transcribe_ja.sh setup_tinyasr_ja.sh
```

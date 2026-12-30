# RySRT Japanese-to-English — native Ubuntu / CPU INT8

TinyASR INT4 recognizes Japanese; CTranslate2 INT8 translates the cues using
the official Helsinki-NLP/opus-mt-ja-en Marian model. Both stages run locally,
without a GPU or cloud API. Translation retains SRT cue timestamps.

## One-command install on aio (no Docker)

Run as your normal Ubuntu user, with sudo access. The installer requires
Internet for apt, Python wheels, the Rust toolchain and model downloads.
Python 3.10–3.13 on x86_64 is supported by this installation script.
If you have several Python versions, set PYTHON_BIN=python3.12 (with its venv package).
Allow several GB of temporary/cache space for PyTorch and model conversion.

```bash
git clone -b feature/ja-en-translation https://github.com/xuantrandev/Ry-SRT.git
cd Ry-SRT
bash install-aio.sh --threads 4 --port 8501
```

Installs Ubuntu packages, prepares Rust and a headless Python venv, builds the
native TinyASR engine, downloads Japanese model and VAD, converts Marian model
to CTranslate2 INT8 in a separate temporary virtualenv, runs an actual model
load + translation smoke test and unit tests, installs and starts
`rysrt-ja-en.service`, enables it at boot and checks the HTTP health endpoint.
The converted model is reused on subsequent installations; PyTorch is not
required in the runtime venv. Source weights and pip caches may remain on disk.
If any step fails the installer exits with an error.

For an existing checkout on the feature branch, use `git pull --ff-only`
and rerun the installer. Use `--no-service` to prepare without creating systemd.
Default upload limit is 512 MiB; change with `--upload-mb 1024`.
Streamlit buffers uploads in RAM: for large videos prefer CLI against your NAS.

## Web access

The Web UI is not authenticated and defaults to loopback. Use an SSH tunnel
from your Mac:

```bash
ssh -L 8501:127.0.0.1:8501 ubuntu@aio
```

Open http://localhost:8501. For a trusted LAN only, optionally rerun
`bash install-aio.sh --listen 0.0.0.0` and access http://aio:8501. Do not
forward this unauthenticated service to the public Internet.

```bash
sudo systemctl status rysrt-ja-en
sudo journalctl -u rysrt-ja-en -f
sudo systemctl restart rysrt-ja-en
sudo systemctl disable --now rysrt-ja-en
```

## CLI for videos on server / NAS

```bash
cd ~/Ry-SRT
source .venv/bin/activate
python ja_en.py /path/to/video.mp4 --threads 4 --audio
python ja_en.py /path/to/video.ja.srt --threads 4
```

Output: video.ja.srt, video.en.srt, optionally video.wav (16 kHz mono).
Use `--output-dir /path/to/output` if needed. Existing files are never
overwritten. If translation fails, the Japanese SRT is retained and can be
translated independently. The output directory needs to support hard links
for atomic no-overwrite writes (local ext4 works; NAS mounts may not).

## Tuning

Translation defaults: INT8 CPU, four intra-op threads (override with --threads),
one translator worker, batch size 32, beam size 3. Tune with
`--batch-size 16`, `--translation-beam 1` (faster, potential quality loss) or
`--translation-beam 4` (slower). TinyASR's beam remains 4 independently.
The web UI permits one active job at a time; CLI jobs are independent.
The INT8 model is stored under tinyasr_data/translation/opus-mt-ja-en-int8.
No online model lookup is done during inference.

## Validation and limitations

```bash
python -m unittest -v test_ja_en
bash -n install-aio.sh
```

Unit tests mock translation/backend and verify timestamp preservation, batching,
model conversion flags, temporary directory cleanup and no-overwrite semantics.
Actual model conversion, speech recognition and speed must be verified on aio.
Japanese cues are translated individually, without cross-cue context; review
proper names, idioms and long dialogue. The existing RySRT file recognizer
loads decoded audio into RAM. No GPU is needed; CPU must support CT2 INT8
and the TinyASR build. The first installation downloads models and packages.

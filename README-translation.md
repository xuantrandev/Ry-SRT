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

## Generate English subtitles for one video

Run the single-video launcher from any working directory:

```bash
/home/ubuntu/Ry-SRT/subtitle_en.sh /path/to/movie.mp4 --dry-run
/home/ubuntu/Ry-SRT/subtitle_en.sh /path/to/movie.mp4
/home/ubuntu/Ry-SRT/subtitle_en.sh "/path/to/my movie.mkv" --threads 4
/home/ubuntu/Ry-SRT/subtitle_en.sh --help
```

It processes only the supplied video, reuses `movie.ja.srt` when available,
and writes `movie.en.srt` beside the video with the short-cue strategy described
below. Matching English sidecars or embedded English subtitles cause a skip.
Existing files are never overwritten. Dry-run performs discovery checks without
writing files or loading models. The single-video and recursive launchers share
the same dependency checks, log directory, cancellation handling, and lock, so
they cannot run simultaneously in the same checkout. No transcription starts
until you run the command yourself.

## Recursively generate missing English subtitles

The batch launcher uses the standalone TinyASR **C API v10** adapter described in
`AGENTS.md`, followed by the local CT2 Japanese-to-English translator. It does
not use the desktop wrapper. Run it manually from any working directory:

```bash
/home/ubuntu/Ry-SRT/subtitle_all_en.sh --dry-run
/home/ubuntu/Ry-SRT/subtitle_all_en.sh
/home/ubuntu/Ry-SRT/subtitle_all_en.sh /another/video/folder --threads 4
```

The default folder is `/nas/SR`, including every child directory. It scans MP4,
MKV, AVI, MOV, M4V, WMV, WebM, TS and M2TS files, case-insensitively; skips macOS
`._*` metadata; and does not follow directory symlinks. Dry-run probes media but
writes no files and loads no models.

A nonempty matching English-labelled SRT/ASS/SSA/VTT sidecar (for example
`movie.en.srt`, `movie-eng.srt`, `movie.English.ass`, or
`movie.en-US.forced.srt`) or an embedded subtitle stream tagged `en`/`eng`
(including regional tags) causes a skip. Unlabelled `movie.srt`, words in the
video filename, and burned-in subtitles do not establish English availability.
The script assumes Japanese speech for every video that needs generation.

An existing nonempty `movie.ja.srt` is reused. Otherwise it transcribes the first
audio stream to that file. Before translation, Japanese cues are shortened in
memory using the same strategy as `tools/shorten_ja_srt.py`: 20 characters per
line, two lines per cue, and five seconds per cue. Japanese display lines are
joined without inserted spaces before translation. English output is wrapped at
42 characters per line and split further when it exceeds two lines. Ordinary
English words stay intact; words longer than 42 characters are wrapped.

The result is written to `movie.en.srt`; the original `movie.ja.srt` is unchanged.
Split cues receive equal portions of their original duration, with original
outer boundaries and gaps preserved. Their internal speech alignment is
approximate. The per-video log reports cue counts and any limit exceptions when
there is too little text or time to split into nonempty, positive-duration cues.
Existing English files are still skipped; this does not shorten them retroactively.

Both files stay beside the video. Publication uses Linux atomic
no-replace rename, rather than the legacy translator CLI's hard-link writer.
Existing outputs are never overwritten. Empty outputs and existing partials
require manual review; move them aside before retrying. There is no automatic
resume. Japanese subtitles remain available if translation fails.

The launcher defaults to `.venv/bin/python`; override it with an absolute
`RYSRT_PYTHON` path if needed. Translation uses the same Python unless
`TRANSLATION_PYTHON` names a separate environment with
`requirements-translation.txt` installed. Install the translation packages in
the launcher's default environment before the first batch run:

```bash
cd /home/ubuntu/Ry-SRT
.venv/bin/python -m pip install --only-binary=:all: -r requirements-translation.txt
./subtitle_all_en.sh
```

This was verified on the original host with Python 3.14.4, CTranslate2 4.9.5,
Transformers 4.57.6, SentencePiece 0.2.3 and Sacremoses 0.2.0. The dependency check
and a real local Japanese-to-English translation both passed. No PyTorch,
TensorFlow or GPU packages are needed. The legacy `install-aio.sh` installer has
its own Python version restrictions; these batch commands do not use it.

If compatible binary wheels are unavailable for another host's Python, use a
separate compatible Python environment and select it explicitly:

```bash
TRANSLATION_PYTHON=/absolute/path/to/translation-env/bin/python ./subtitle_all_en.sh
```

Prepare the native engine/Japanese model with `setup_tinyasr_ja.sh` and provide
the converted CT2 model documented above. `RYSRT_CT2_MODEL` can select another
local model directory. The batch checks dependencies and loads the translation
model before transcription; it performs no downloads or installation itself.

One video is processed at a time, with two CPU threads by default. A lock
prevents simultaneous batch launches in the same checkout. Each attempted video
prints a log path under `tinyasr_data/jobs/batch-en-*.log`; transcription also
keeps its normal detailed progress log. Individual failures do not stop later
videos. The final line reports generated/skipped/failed/planned counts, and the
exit status is nonzero if any video fails. Ctrl+C stops processing and retains
existing Japanese subtitles and partial files.

Batch tests (without inference):

```bash
.venv/bin/python -m unittest discover -s tests -p test_subtitle_all_en.py -v
bash -n subtitle_all_en.sh
```

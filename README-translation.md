# RySRT Japanese-to-English extension (prototype)

Adds CPU-only subtitle translation to the RySRT source checkout.
The original Japanese cues and their timestamps remain unchanged; English
translations are written to a separate SRT. No changes to the original video.

## Installation on Ubuntu

Place ja_en.py, ja_en_web.py, requirements-translation.txt and test_ja_en.py
in the root of the RySRT checkout (alongside tinyasr_core.py).

```bash
sudo apt update
sudo apt install -y git build-essential ffmpeg python3-venv libportaudio2
# Install the stable Rust toolchain if cargo is not already available.
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install 'torch>=2.6' --index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements-translation.txt
python ja_en.py --prepare
```

Preparation downloads the TinyASR Japanese model, Silero VAD, and
Helsinki-NLP/opus-mt-ja-en. Runtime uses only cached models.
The upstream RySRT engine builder requires Rust and Git.

## Run

```bash
python ja_en.py /path/to/video.mp4 --threads 4 --audio
python ja_en.py /path/to/video.ja.srt --threads 4
python -m streamlit run ja_en_web.py --server.address 127.0.0.1 --server.port 8501
```

Use SSH port forwarding to access the web page privately from your Mac:
```bash
ssh -L 8501:127.0.0.1:8501 ubuntu@aio
```
Then open http://localhost:8501. For large file uploads the Streamlit upload
limit must be configured on the server; the CLI can read a video directly
from a mounted NAS without uploading it.

Files: video.ja.srt, video.en.srt, and optionally video.wav (16 kHz mono).
Existing files are never overwritten. If translation fails, the Japanese SRT
is retained and may be translated separately. The output directory needs to
support hard links for atomic no-overwrite writes (local ext4 works).
No cloud translation API is used.

## Tests and limitations

`python -m unittest -v test_ja_en` exercises mocked translation, cue timing,
batching, errors, no-overwrite behavior and empty SRT. Real model inference
has not been tested in this environment. Existing RySRT file recognition
decodes the entire audio into RAM; long videos should be benchmarked.
English is translated cue by cue, not with surrounding context, so review
names, idioms and dialogue quality. This version uses MarianMT with PyTorch
on the CPU, not CTranslate2 INT8; optimization is a future step.

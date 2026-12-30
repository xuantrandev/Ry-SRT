"""RySRT Japanese-to-English offline subtitle extension.

Run from the RySRT checkout: python ja_en.py video.mp4
"""
import argparse
import os
import re
import tempfile
import textwrap
from pathlib import Path

MODEL_ID = "Helsinki-NLP/opus-mt-ja-en"
TIME = r"\d{2,}:\d{2}:\d{2},\d{3}"
TIMING = re.compile(rf"^{TIME} --> {TIME}(?: .*)?$")


def parse_srt(source):
    """Read normal SRT cues while retaining their original timestamp lines."""
    source = source.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    for block in re.split(r"\n[ \t]*\n+", source.strip()):
        if not block:
            continue
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdigit() or not TIMING.fullmatch(lines[1].strip()):
            raise ValueError(f"Invalid SRT cue: {lines[0]!r}")
        cues.append((lines[0].strip(), lines[1].strip(), " ".join(line.strip() for line in lines[2:]).strip()))
    return cues


def translate_srt(source, translator, batch_size=16, progress=None):
    if batch_size < 1:
        raise ValueError("Batch size must be positive")
    cues = parse_srt(source)
    blocks = []
    for start in range(0, len(cues), batch_size):
        batch = cues[start:start + batch_size]
        translations = list(translator([cue[2] for cue in batch]))
        if len(translations) != len(batch):
            raise RuntimeError("Translator returned the wrong number of cues")
        for (index, timing, original), translated in zip(batch, translations):
            translated = " ".join(translated.split())
            if original and not translated:
                raise RuntimeError(f"Empty translation for cue {index}")
            if "-->" in translated:
                translated = translated.replace("-->", "→")
            body = "\n".join(textwrap.wrap(translated, width=42, break_long_words=False, break_on_hyphens=False))
            blocks.append(f"{index}\n{timing}\n{body}\n")
        if progress:
            progress(min(start + len(batch), len(cues)) / len(cues))
    return "\n".join(blocks) + ("\n" if blocks else "")


class MarianTranslator:
    """CPU translator; inference reads local files only unless explicitly preparing."""
    def __init__(self, model=MODEL_ID, threads=4, download=False):
        import torch
        from transformers import MarianMTModel, MarianTokenizer
        torch.set_num_threads(threads)
        self.torch = torch
        self.tokenizer = MarianTokenizer.from_pretrained(model, local_files_only=not download)
        self.model = MarianMTModel.from_pretrained(model, local_files_only=not download).to("cpu").eval()

    def __call__(self, texts):
        inputs = self.tokenizer(texts, return_tensors="pt", padding=True, truncation=False)
        if inputs["input_ids"].shape[1] > self.model.config.max_position_embeddings:
            raise ValueError("Subtitle cue is too long for translation; split it first.")
        with self.torch.inference_mode():
            output = self.model.generate(**inputs, num_beams=4, max_new_tokens=192)
        return self.tokenizer.batch_decode(output, skip_special_tokens=True)


def write_new(path, content):
    """Publish a complete output without replacing existing files."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write and flush a temporary file, then atomically reserve the destination with a hard link.
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def prepare(threads=4, model=MODEL_ID):
    from tinyasr_core import LIB, build_engine, fetch_model
    if not LIB.is_file():
        build_engine()
    for name in ("ja.tzf", "silero_vad.onnx"):
        fetch_model(name, lambda fraction, msg: print(msg, flush=True))
    MarianTranslator(model, threads, download=True)


def run_media(video, directory=None, threads=4, beam=4, model=MODEL_ID, keep_audio=False, progress=None):
    from tinyasr_core import Engine, LIB, model_path, valid_model
    from media_transcribe import transcribe_media, find_ffmpeg
    from subtitle_srt import SubtitleSettings
    import subprocess

    def report(stage, fraction):
        if progress:
            progress(stage, fraction)

    video = Path(video).resolve()
    if not video.is_file():
        raise FileNotFoundError(video)
    directory = Path(directory or video.parent).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    ja = directory / (video.stem + ".ja.srt")
    en = directory / (video.stem + ".en.srt")
    wav = directory / (video.stem + ".wav")
    for output in (ja, en, *((wav,) if keep_audio else ())):
        if output == video or output.exists():
            raise FileExistsError(f"Output exists, refusing to overwrite: {output}")
    if not LIB.is_file() or not all(valid_model(model_path(n)) for n in ("ja.tzf", "silero_vad.onnx")):
        raise RuntimeError("TinyASR Japanese model/engine not installed; run python ja_en.py --prepare")
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("FFmpeg unavailable")
    # Build in a temporary directory, preserving original media and upstream output naming.
    with tempfile.TemporaryDirectory(prefix="rysrt-ja-en-") as folder:
        def open_engine():
            engine = Engine(model_path("ja.tzf"), threads)
            if "ja" not in engine.languages:
                engine.close()
                raise RuntimeError("Japanese language code 'ja' not found in TinyASR model.")
            return engine

        result = transcribe_media(video, folder, SubtitleSettings(min_words=1, max_words=16), open_engine, "ja", beam,
                                  progress=lambda fraction, done, total: report("Recognizing Japanese", fraction))
        if not result["complete"] or result["store"].error:
            raise RuntimeError(result["store"].error or "Transcription did not complete")
        srt = result["store"].read()
        if not srt:
            raise RuntimeError("No speech/subtitles detected.")
        original = srt.decode("utf-8")
        write_new(ja, original)
        report("Loading translation model", 0)
        translated = translate_srt(original, MarianTranslator(model, threads), progress=lambda percent: report("Translating to English", percent))
        write_new(en, translated)
        if keep_audio:
            subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-n", "-i", str(video), "-map", "0:a:0",
                            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(wav)], check=True)
    return ja, en, wav if keep_audio else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", type=Path)
    parser.add_argument("--prepare", action="store_true", help="Build engine and download models (requires internet)")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--model", default=MODEL_ID, help="Marian model cache ID or local directory")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--audio", action="store_true", help="Export separate 16 kHz WAV")
    args = parser.parse_args()
    if args.threads < 1:
        parser.error("--threads must be positive")
    if args.prepare:
        prepare(args.threads, args.model)
        return
    if not args.input:
        parser.error("Provide an input file or --prepare")
    if args.input.suffix.lower() == ".srt":
        out = (args.output_dir or args.input.parent) / (args.input.stem.removesuffix(".ja") + ".en.srt")
        print(write_new(out, translate_srt(args.input.read_text(encoding="utf-8-sig"), MarianTranslator(args.model, args.threads))))
    else:
        for p in run_media(args.input, args.output_dir, args.threads, model=args.model, keep_audio=args.audio,
                           progress=lambda stage, fraction: print(f"{stage}: {fraction:.0%}", flush=True)):
            if p:
                print(p)


if __name__ == "__main__":
    main()

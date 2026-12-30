"""RySRT Japanese-to-English offline subtitle extension.

Run from the RySRT checkout: python ja_en.py video.mp4
"""
import argparse
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path

MODEL_ID = "Helsinki-NLP/opus-mt-ja-en"
MODEL_DIR = Path(os.environ.get("RYSRT_CT2_MODEL", str(Path(__file__).resolve().parent / "tinyasr_data" / "translation" / "opus-mt-ja-en-int8"))).expanduser()
TOKENIZER_FILES = ("source.spm", "target.spm", "vocab.json", "tokenizer_config.json")
MODEL_FILES = ("model.bin", "config.json", *TOKENIZER_FILES)
MAX_SOURCE_TOKENS = 512
DEFAULT_BATCH_SIZE = 32
DEFAULT_BEAM_SIZE = 3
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


def translate_srt(source, translator, batch_size=DEFAULT_BATCH_SIZE, progress=None):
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


def model_ready(model):
    model = Path(model)
    return all((model / name).is_file() and (model / name).stat().st_size > 0 for name in MODEL_FILES)


def convert_model(model=MODEL_DIR, converter=None):
    """Convert the official Marian model to INT8 once, atomically."""
    model = Path(model).expanduser().resolve()
    if model_ready(model):
        return model
    if model.exists():
        raise RuntimeError(f"Incomplete CT2 model directory: {model}. Move it aside and retry.")
    executable = converter or shutil.which("ct2-transformers-converter")
    if not executable:
        raise RuntimeError("Install the conversion dependencies first, or use bash install-aio.sh.")
    model.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ct2-conversion-", dir=model.parent) as folder:
        target = Path(folder) / "converted"
        subprocess.run([str(executable), "--model", MODEL_ID, "--output_dir", str(target),
                        "--quantization", "int8", "--copy_files", *TOKENIZER_FILES], check=True)
        if not model_ready(target):
            raise RuntimeError("Conversion did not produce a complete model.")
        target.rename(model)
    return model


class CT2Translator:
    """Batched, offline INT8 Marian inference on CPU; no PyTorch runtime."""
    def __init__(self, model=MODEL_DIR, threads=4, beam_size=DEFAULT_BEAM_SIZE, batch_size=DEFAULT_BATCH_SIZE):
        import ctranslate2
        from transformers import MarianTokenizer
        if min(threads, beam_size, batch_size) < 1:
            raise ValueError("Threads, beam size and batch size must be positive.")
        model = Path(model).expanduser().resolve()
        if not model_ready(model):
            raise RuntimeError(f"CT2 model missing: {model}. Run bash install-aio.sh or python ja_en.py --prepare.")
        if "int8" not in ctranslate2.get_supported_compute_types("cpu"):
            raise RuntimeError("CTranslate2 INT8 is not supported by this CPU.")
        self.tokenizer = MarianTokenizer.from_pretrained(str(model), local_files_only=True)
        self.translator = ctranslate2.Translator(str(model), device="cpu", compute_type="int8",
                                                 inter_threads=1, intra_threads=threads)
        self.beam_size, self.batch_size = beam_size, batch_size

    def __call__(self, texts):
        if not texts:
            return []
        source = [self.tokenizer.convert_ids_to_tokens(self.tokenizer.encode(text, truncation=False)) for text in texts]
        if any(len(tokens) > MAX_SOURCE_TOKENS for tokens in source):
            raise ValueError("Subtitle cue is too long for translation; split it first.")
        results = self.translator.translate_batch(source, beam_size=self.beam_size,
                                                  max_batch_size=self.batch_size, batch_type="examples",
                                                  max_input_length=0, max_decoding_length=256)
        return [self.tokenizer.decode(self.tokenizer.convert_tokens_to_ids(result.hypotheses[0]),
                                      skip_special_tokens=True) for result in results]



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


def prepare(threads=4, model=MODEL_DIR, converter=None):
    from tinyasr_core import LIB, Engine, build_engine, fetch_model, model_path
    if not LIB.is_file():
        build_engine()
    for name in ("ja.tzf", "silero_vad.onnx"):
        fetch_model(name, lambda fraction, msg: print(msg, flush=True))
    engine = Engine(model_path("ja.tzf"), threads)
    try:
        if "ja" not in engine.languages:
            raise RuntimeError(f"Japanese language code not supported: {engine.languages}")
    finally:
        engine.close()
    convert_model(model, converter)
    translator = CT2Translator(model, threads)
    sample = translator(["こんにちは。"])
    if not sample or not sample[0].strip():
        raise RuntimeError("INT8 translation smoke test returned no text.")
    print("INT8 smoke test:", sample[0], flush=True)


def run_media(video, directory=None, threads=4, beam=4, model=MODEL_DIR, keep_audio=False, progress=None, translation_beam=DEFAULT_BEAM_SIZE, batch_size=DEFAULT_BATCH_SIZE):
    from tinyasr_core import Engine, LIB, model_path, valid_model
    from media_transcribe import transcribe_media, find_ffmpeg
    from subtitle_srt import SubtitleSettings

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
    if not model_ready(model):
        raise RuntimeError("CT2 model missing; run installation first.")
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
        translated = translate_srt(original, CT2Translator(model, threads, translation_beam, batch_size), batch_size=batch_size, progress=lambda percent: report("Translating to English", percent))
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
    parser.add_argument("--model", type=Path, default=MODEL_DIR, help="Local INT8 CTranslate2 model directory")
    parser.add_argument("--converter", help="Path to ct2-transformers-converter (only for --prepare)")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--translation-beam", type=int, default=DEFAULT_BEAM_SIZE)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--audio", action="store_true", help="Export separate 16 kHz WAV")
    args = parser.parse_args()
    if min(args.threads, args.batch_size, args.translation_beam) < 1:
        parser.error("Threads, batch size and beam must be positive")
    if args.prepare:
        prepare(args.threads, args.model, args.converter)
        return
    if not args.input:
        parser.error("Provide an input file or --prepare")
    if args.input.suffix.lower() == ".srt":
        out = (args.output_dir or args.input.parent) / (args.input.stem.removesuffix(".ja") + ".en.srt")
        print(write_new(out, translate_srt(args.input.read_text(encoding="utf-8-sig"), CT2Translator(args.model, args.threads, args.translation_beam, args.batch_size), batch_size=args.batch_size)))
    else:
        for p in run_media(args.input, args.output_dir, args.threads, model=args.model, keep_audio=args.audio, translation_beam=args.translation_beam, batch_size=args.batch_size,
                           progress=lambda stage, fraction: print(f"{stage}: {fraction:.0%}", flush=True)):
            if p:
                print(p)


if __name__ == "__main__":
    main()

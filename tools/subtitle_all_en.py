"""Recursively generate missing English subtitles with local Japanese ASR + CT2."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.avi', '.mov', '.m4v', '.wmv', '.webm', '.ts', '.m2ts'}
SUBTITLE_EXTENSIONS = {'.srt', '.ass', '.ssa', '.vtt'}
ENGLISH_SUFFIX = re.compile(r'^[.-](?:en|eng|english)(?:[.-](?:[a-z]{2}|forced|sdh|cc|default))*$', re.I)


def discover(directory):
    def fail(error):
        raise error
    for parent, directories, files in os.walk(directory, followlinks=False, onerror=fail):
        directories.sort()
        for name in sorted(files):
            path = Path(parent) / name
            if not name.startswith('._') and path.suffix.lower() in VIDEO_EXTENSIONS and path.is_file():
                yield path


def english_sidecar(video):
    stem = video.stem.casefold()
    for path in sorted(video.parent.iterdir()):
        if path.suffix.lower() not in SUBTITLE_EXTENSIONS or not path.is_file():
            continue
        name = path.stem.casefold()
        if name.startswith(stem) and ENGLISH_SUFFIX.fullmatch(name[len(stem):]) and path.stat().st_size:
            return path
    return None


def embedded_english(video):
    result = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 's',
                             '-show_entries', 'stream_tags=language', '-of', 'json', str(video)],
                            check=True, capture_output=True, text=True, timeout=120)
    for stream in json.loads(result.stdout).get('streams', []):
        language = stream.get('tags', {}).get('language', '').lower().replace('_', '-')
        if language.split('-')[0] in ('en', 'eng'):
            return True
    return False


def skip_reason(video):
    sidecar = english_sidecar(video)
    if sidecar:
        return f'English sidecar: {sidecar.name}'
    if embedded_english(video):
        return 'embedded English subtitles'
    return None


def run_command(command, log):
    """Own a process group so cancellation also stops FFmpeg grandchildren."""
    process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        if process.wait():
            raise RuntimeError(f'Command failed ({process.returncode}); see log')
    except BaseException:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        raise


def translation_python():
    return os.environ.get('TRANSLATION_PYTHON', sys.executable)


def preflight(threads):
    from ja_en import MODEL_DIR, model_ready
    if not shutil.which('ffmpeg'):
        raise RuntimeError('ffmpeg is required on PATH')
    for relative in ('tinyasr_data/engine-src/target/release/libtinyasr.so',
                     'tinyasr_data/models/ja.tzf', 'tinyasr_data/models/silero_vad.onnx'):
        path = ROOT / relative
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f'Missing {path}; run bash setup_tinyasr_ja.sh')
    if not model_ready(MODEL_DIR):
        raise RuntimeError(f'Complete local translation model required: {MODEL_DIR}; see README-translation.md')
    check = """
import sys
from pathlib import Path
import tempfile
sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / 'tools')]
from ja_en import CT2Translator
from transcribe_ja import publish
CT2Translator(threads=int(sys.argv[2]))
with tempfile.TemporaryDirectory() as folder:
    source = Path(folder) / 'a'
    source.touch()
    publish(source, Path(folder) / 'b')
"""
    # Validate the actual translator and atomic rename API before recognition.
    result = subprocess.run([translation_python(), '-c', check, str(ROOT), str(threads)],
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError('Translation/runtime preflight failed:\n' + result.stderr.strip()
                           + '\nInstall requirements-translation.txt in a compatible Python environment; '
                           'set TRANSLATION_PYTHON=/absolute/path/to/that/python. '
                           'See README-translation.md. No videos were processed.')


def translate(source, output, threads):
    from ja_en import CT2Translator, parse_srt as parse_translated, translate_srt
    from shorten_ja_srt import parse_srt, render, shorten, timestamp_ms
    from transcribe_ja import publish
    partial = output.with_name(output.name + '.partial')
    if any(path.exists() or path.is_symlink() for path in (output, partial)):
        raise FileExistsError(f'Output or partial already exists: {output}')
    original = source.read_text(encoding='utf-8-sig')
    original_cues = parse_srt(original)
    cues = shorten(original_cues)
    exceptions = sum(len(c.text) > 40 or c.end - c.start > 5000 for c in cues)
    print(f'Shortening Japanese: {len(original_cues)} → {len(cues)} cues; '
          f'{exceptions} limit exceptions. Split timings are approximate.', flush=True)
    # Feed whole Japanese chunks to CT2, without display-line spaces inside words.
    prepared = render(cues, max(len(c.text) for c in cues))
    translator = CT2Translator(threads=threads)
    translated = translate_srt(prepared, translator,
                               progress=lambda fraction: print(f'Translation: {fraction:.0%}', flush=True))
    blocks = []
    english_exceptions = 0
    for cue, (_, _, text) in zip(cues, parse_translated(translated)):
        lines = textwrap.wrap(text, width=42, break_long_words=True, break_on_hyphens=False)
        duration = cue.end - cue.start
        count = min((len(lines) + 1) // 2, duration)
        for i in range(count):
            # Group wrapped English lines without splitting ordinary words.
            body = lines[len(lines) * i // count:len(lines) * (i + 1) // count]
            start = cue.start + duration * i // count
            end = cue.start + duration * (i + 1) // count
            english_exceptions += len(body) > 2 or end - start > 5000
            blocks.append(f'{len(blocks) + 1}\n{timestamp_ms(start)} --> {timestamp_ms(end)}\n'
                          + '\n'.join(body) + '\n\n')
    translated = ''.join(blocks)
    print(f'Short English output: {len(blocks)} cues; {english_exceptions} limit exceptions.', flush=True)
    with partial.open('x', encoding='utf-8', newline='\n') as target:
        target.write(translated)
        target.flush()
        os.fsync(target.fileno())
    publish(partial, output)


def process_video(video, threads, log):
    ja, en = video.with_suffix('.ja.srt'), video.with_suffix('.en.srt')
    if en.exists() or en.with_name(en.name + '.partial').exists():
        raise FileExistsError(f'Existing empty output or partial requires review: {en}')
    if ja.exists():
        if not ja.is_file() or not ja.stat().st_size:
            raise ValueError(f'Existing Japanese subtitle is empty or invalid: {ja}')
    else:
        run_command([sys.executable, str(ROOT / 'tools/transcribe_ja.py'), str(video),
                     '-o', str(ja), '--threads', str(threads)], log)
    run_command([translation_python(), str(Path(__file__).resolve()),
                 '--translate-source', str(ja), '--translate-output', str(en),
                 '--threads', str(threads)], log)


def batch(args):
    if not args.directory.is_dir():
        raise ValueError(f'Directory not found: {args.directory}')
    if not shutil.which('ffprobe'):
        raise RuntimeError('ffprobe is required on PATH (also for dry-run)')
    lock = None
    try:
        if not args.dry_run:
            jobs = ROOT / 'tinyasr_data/jobs'
            jobs.mkdir(parents=True, exist_ok=True)
            lock = (jobs / 'subtitle-all-en.lock').open('a')
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError('Another English subtitle batch is running') from None
            preflight(args.threads)
        generated = skipped = failed = planned = 0
        videos = (args.video,) if getattr(args, 'video', None) is not None else discover(args.directory)
        for video in videos:
            try:
                reason = skip_reason(video)
                if reason:
                    skipped += 1
                    print(f'SKIP {str(video)!r}: {reason}', flush=True)
                elif args.dry_run:
                    planned += 1
                    print(f'WOULD GENERATE {str(video.with_suffix(".en.srt"))!r}', flush=True)
                else:
                    log_path = jobs / f'batch-en-{time.time_ns()}.log'
                    print(f'PROCESS {str(video)!r} | log: {log_path}', flush=True)
                    with log_path.open('x', encoding='utf-8') as log:
                        log.write(f'Input: {video!s}\n')
                        log.flush()
                        try:
                            process_video(video, args.threads, log)
                        except Exception as error:
                            log.write(f"FAILED: {error}\n")
                            raise
                    generated += 1
                    print(f'GENERATED {str(video.with_suffix(".en.srt"))!r}', flush=True)
            except Exception as error:
                failed += 1
                print(f'FAILED {str(video)!r}: {error}', file=sys.stderr, flush=True)
        print(f'generated={generated} skipped={skipped} failed={failed} planned={planned}', flush=True)
        return int(failed > 0)
    finally:
        if lock:
            lock.close()


def main(argv=None, single_video=False):
    parser = argparse.ArgumentParser(
        prog='subtitle_en.sh' if single_video else 'subtitle_all_en.sh',
        description='Generate short English subtitles for one Japanese video.' if single_video else __doc__)
    if single_video:
        parser.add_argument('video', type=Path, help='video to process; subtitles are saved beside it')
    else:
        parser.add_argument('directory', nargs='?', type=Path, default=Path('/nas/SR'))
    parser.add_argument('--dry-run', action='store_true', help='Scan and probe only; no files written or models loaded')
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--translate-source', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--translate-output', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.threads < 1:
        parser.error('--threads must be positive')
    if args.translate_source or args.translate_output:
        if not (args.translate_source and args.translate_output):
            parser.error('Both internal translation paths are required')
        translate(args.translate_source, args.translate_output, args.threads)
        return 0
    if single_video:
        # Keep the supplied filename when the input is a symlink to another folder.
        args.video = args.video.expanduser().absolute()
        if not args.video.is_file():
            parser.error(f'Video file not found: {args.video}')
        if args.video.suffix.lower() not in VIDEO_EXTENSIONS:
            parser.error(f'Unsupported video extension: {args.video.suffix}')
        args.directory = args.video.parent
    else:
        args.directory = args.directory.expanduser().resolve()
    return batch(args)


def interrupted(*_):
    raise KeyboardInterrupt


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, interrupted)
    try:
        single_video = sys.argv[1:2] == ['--single-video']
        sys.exit(main(sys.argv[2:] if single_video else None, single_video=single_video))
    except KeyboardInterrupt:
        print('Interrupted; existing Japanese subtitles and partials retained.', file=sys.stderr)
        sys.exit(130)
    except Exception as error:
        print(f'ERROR: {error}', file=sys.stderr)
        sys.exit(1)

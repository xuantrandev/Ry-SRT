"""Standalone Japanese SRT generation with tinyasr C API v10 (no UI dependencies)."""
import argparse
import array
import ctypes as C
import json
import logging
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
RATE = 16000


def timestamp(seconds):
    ms = round(seconds * 1000)
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    seconds, ms = divmod(ms, 1000)
    return f'{hours:02}:{minutes:02}:{seconds:02},{ms:03}'


class JapaneseSrt:
    """Keep only one pending cue; Japanese timed units remain individually breakable."""
    def __init__(self, output):
        self.output = output
        self.pending = []
        self.count = 0
        self.previous_end = 0.0

    def add(self, words):
        for word in words:
            text = word['text'].strip()
            if not text:
                continue
            start, end = float(word['start']), float(word['end'])
            if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start:
                raise ValueError('Invalid timestamps returned by tinyasr')
            if self.pending:
                length = sum(len(w['text']) for w in self.pending)
                if (length + len(text) > 40 or end - self.pending[0]['start'] > 5
                        or start - self.pending[-1]['end'] >= 0.6):
                    self.flush()
            # Japanese text has no inserted spaces; Latin runs remain within native units.
            self.pending.append(dict(text=text, start=start, end=end))
            if text.endswith(('。', '！', '？', '!', '?')):
                self.flush()

    def flush(self):
        if not self.pending:
            return
        start = max(self.previous_end, self.pending[0]['start'])
        end = max(start + 0.001, self.pending[-1]['end'])
        # Wrap only between model-timed units, never invent per-character times.
        lines, line = [], ''
        for word in self.pending:
            text = word['text']
            if line and len(line) + len(text) > 20:
                lines.append(line)
                line = ''
            line += text
        if line:
            lines.append(line)
        self.count += 1
        self.output.write(f'{self.count}\n{timestamp(start)} --> {timestamp(end)}\n'
                          + '\n'.join(lines) + '\n\n')
        self.output.flush()
        self.previous_end = end
        self.pending.clear()


class Engine:
    def __init__(self, library, model, vad, threads, beam, language):
        self.dll = C.CDLL(str(library))
        self.model = self.handle = None
        p, s, z, u = C.c_void_p, C.c_char_p, C.c_size_t, C.c_uint32
        signatures = {
            'version': ([], u),
            'load_file': ([s, s, p, z], p),
            'free': ([p], None), 'set_threads': ([p, u], None),
            'lang_count': ([p], u), 'lang': ([p, u], s),
            'file_new': ([p, s, u, p, z], p),
            'file_push': ([p, p, z], None), 'file_finish': ([p], None),
            'file_next': ([p], s), 'file_free': ([p], None),
        }
        for name, (args, result) in signatures.items():
            function = getattr(self.dll, 'tinyasr_' + name)
            function.argtypes, function.restype = args, result
            setattr(self, name, function)
        if self.version() != 10:
            raise RuntimeError('This command requires tinyasr API v10; rebuild the pinned engine.')
        error = C.create_string_buffer(2048)
        self.model = self.load_file(os.fsencode(model), os.fsencode(vad), error, len(error))
        if not self.model:
            raise RuntimeError(error.value.decode('utf-8', errors='replace'))
        try:
            languages = [self.lang(self.model, i).decode() for i in range(self.lang_count(self.model))]
            logging.info('tinyasr API %s; available languages: %s', self.version(), ', '.join(languages))
            if language not in languages:
                raise ValueError(f'Language {language!r} unavailable; choose from {languages}')
            self.set_threads(self.model, threads)
            self.handle = self.file_new(self.model, language.encode(), beam, error, len(error))
            if not self.handle:
                raise RuntimeError(error.value.decode('utf-8', errors='replace'))
        except BaseException:
            self.close()
            raise

    def push(self, data):
        samples = array.array('f')
        samples.frombytes(data)
        if sys.byteorder != 'little':
            samples.byteswap()
        buffer = (C.c_float * len(samples)).from_buffer(samples)
        self.file_push(self.handle, buffer, len(samples))

    def drain(self):
        while True:
            raw = self.file_next(self.handle)
            if not raw:
                break
            yield json.loads(raw)

    def close(self):
        if self.handle:
            self.file_free(self.handle)
            self.handle = None
        if self.model:
            self.free(self.model)
            self.model = None


def publish(partial, output):
    """Linux atomic rename without replacing an existing destination, including on NAS."""
    libc = C.CDLL(None, use_errno=True)
    rename = libc.renameat2
    rename.argtypes = [C.c_int, C.c_char_p, C.c_int, C.c_char_p, C.c_uint]
    rename.restype = C.c_int
    if rename(-100, os.fsencode(partial), -100, os.fsencode(output), 1):
        code = C.get_errno()
        raise OSError(code, os.strerror(code), str(output))


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('must be finite and greater than zero')
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('-o', '--output', type=Path)
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--beam', type=int, default=4)
    parser.add_argument('--language', default='ja')
    parser.add_argument('--start', type=float, default=0, help='excerpt start in seconds; timestamps retain this offset')
    parser.add_argument('--duration', type=positive, help='process only this many seconds')
    args = parser.parse_args()
    if args.threads < 1 or args.beam < 1 or not math.isfinite(args.start) or args.start < 0:
        parser.error('threads and beam must be positive; start must be finite and nonnegative')
    source = args.input.expanduser().resolve()
    if not source.is_file():
        parser.error(f'Input file not found: {source}')
    output = (args.output or source.with_suffix('.ja.srt')).expanduser().resolve()
    if output == source:
        parser.error('Output must differ from input')
    partial = output.with_name(output.name + '.partial')
    if output.exists() or partial.exists():
        parser.error(f'Output or partial file already exists: {output}; choose another output path')
    ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        parser.error('ffmpeg and ffprobe must be installed on PATH')
    result = subprocess.run([ffprobe, '-v', 'error', '-show_format', '-show_streams',
                             '-of', 'json', str(source)], check=True, capture_output=True, text=True)
    metadata = json.loads(result.stdout)
    if not any(stream['codec_type'] == 'audio' for stream in metadata['streams']):
        parser.error('Input has no audio stream')
    duration = float(metadata['format']['duration'])
    total = max(0, duration - args.start)
    if args.duration:
        total = min(total, args.duration)
    if not total:
        parser.error('Start is beyond the media duration')
    logs = ROOT / 'tinyasr_data' / 'jobs'
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f'{source.stem}-{time.time_ns()}.log'
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.StreamHandler(), logging.FileHandler(log, encoding='utf-8')])
    logging.info('Input: %s; output: %s; log: %s', source, output, log)
    engine = Engine(ROOT / 'tinyasr_data/engine-src/target/release/libtinyasr.so',
                    ROOT / 'tinyasr_data/models/ja.tzf', ROOT / 'tinyasr_data/models/silero_vad.onnx',
                    args.threads, args.beam, args.language)
    process = None
    writer = None
    started, samples_read = time.monotonic(), 0
    try:
        with partial.open('x', encoding='utf-8', newline='\n') as target, tempfile.TemporaryFile() as errors:
            writer = JapaneseSrt(target)

            def drain():
                for words in engine.drain():
                    for word in words:
                        word['start'] += args.start
                        word['end'] += args.start
                        word['end'] = min(word['end'], args.start + total)
                        word['start'] = min(word['start'], word['end'])
                    writer.add(words)

            command = [ffmpeg, '-nostdin', '-v', 'error', '-threads', '1']
            if args.start:
                command += ['-ss', str(args.start)]
            command += ['-i', str(source), '-map', '0:a:0', '-vn', '-sn', '-dn']
            if args.duration:
                command += ['-t', str(args.duration)]
            command += ['-ac', '1', '-ar', str(RATE), '-f', 'f32le', '-']
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
            last_report = 0.0
            while data := process.stdout.read(RATE * 4 * 5):
                if len(data) % 4:
                    raise RuntimeError('Truncated PCM sample from ffmpeg')
                engine.push(data)
                samples_read += len(data) // 4
                drain()
                elapsed = time.monotonic() - started
                if elapsed - last_report >= 10:
                    done = samples_read / RATE
                    logging.info('%.1f%% | %.1f / %.1f seconds | %s cues | %.1fx realtime',
                                 min(100, done / total * 100), done, total, writer.count, done / elapsed)
                    last_report = elapsed
            process.stdout.close()
            if process.wait():
                errors.seek(0)
                raise RuntimeError('ffmpeg failed: ' + errors.read().decode(errors='replace')[-4000:])
            if abs(samples_read / RATE - total) > 2:
                raise RuntimeError('Decoded duration differs from requested duration by more than 2 seconds')
            engine.file_finish(engine.handle)
            drain()
            writer.flush()
            if not writer.count:
                raise RuntimeError('No speech recognized; partial output retained, no final SRT created')
            target.flush()
            os.fsync(target.fileno())
        publish(partial, output)
        logging.info('Complete: %s cues, %.1f seconds processed in %.1f seconds. Saved %s',
                     writer.count, samples_read / RATE, time.monotonic() - started, output)
    except BaseException:
        if writer:
            # The pending cue may not have been committed when the stream failed.
            logging.error('Incomplete job; committed cues remain at %s', partial)
        raise
    finally:
        if process:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            if process.stdout:
                process.stdout.close()
        engine.close()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        logging.error('Interrupted by user')
        sys.exit(130)
    except Exception:
        logging.exception('Transcription failed')
        sys.exit(1)

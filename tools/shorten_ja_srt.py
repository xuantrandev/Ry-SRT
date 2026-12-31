"""Shorten an existing Japanese SRT; split timings are approximate, not forced alignment."""
import argparse
from dataclasses import dataclass
import math
from pathlib import Path
import re
import sys

from transcribe_ja import publish


@dataclass(frozen=True)
class Cue:
    start: int  # Integer milliseconds avoid rounding gaps at split boundaries.
    end: int
    text: str


TIME = r'(\d{2,}):([0-5]\d):([0-5]\d),(\d{3})'
TIMING = re.compile(TIME + r' --> ' + TIME)
PUNCTUATION = '。、！？!?，,；;'


def parse_srt(source):
    source = source.removeprefix('\ufeff').replace('\r\n', '\n').replace('\r', '\n')
    cues = []
    for block in re.split(r'\n[ \t]*\n', source.strip('\n')):
        lines = block.split('\n')
        match = TIMING.fullmatch(lines[1]) if len(lines) >= 3 else None
        if not lines[0].isdigit() or not match:
            raise ValueError(f'Malformed SRT cue {len(cues) + 1}')
        values = list(map(int, match.groups()))
        start, end = [((h * 60 + m) * 60 + s) * 1000 + ms
                      for h, m, s, ms in (values[:4], values[4:])]
        text = ''.join(lines[2:])
        if not text.strip() or end <= start or (cues and start < cues[-1].end):
            raise ValueError(f'Empty text, invalid duration, or overlapping timestamps in cue {len(cues) + 1}')
        cues.append(Cue(start, end, text))
    return cues


def split_text(text, count, capacity):
    chunks = []
    for slots in range(count, 1, -1):
        # Feasible boundaries leave enough room and at least one character per chunk.
        low = max(1, len(text) - capacity * (slots - 1))
        high = min(capacity, len(text) - slots + 1)
        target = max(low, min(high, round(len(text) / slots)))
        choices = [i for i in range(max(low, target - 5), min(high, target + 5) + 1)
                   if text[i - 1] in PUNCTUATION]
        boundary = min(choices, key=lambda i: (abs(i - target), i)) if choices else target
        chunks.append(text[:boundary])
        text = text[boundary:]
    return chunks + [text]


def shorten(cues, max_chars=20, max_lines=2, max_duration_ms=5000):
    if min(max_chars, max_lines, max_duration_ms) <= 0:
        raise ValueError('Limits must be positive')
    capacity = max_chars * max_lines
    result = []
    for cue in cues:
        duration = cue.end - cue.start
        count = max((len(cue.text) + capacity - 1) // capacity,
                    (duration + max_duration_ms - 1) // max_duration_ms)
        # Never emit empty text or zero-duration cues when limits cannot all be met.
        count = min(count, len(cue.text), duration)
        effective_capacity = max(capacity, (len(cue.text) + count - 1) // count)
        chunks = split_text(cue.text, count, effective_capacity)
        for i, chunk in enumerate(chunks):
            result.append(Cue(cue.start + duration * i // count,
                              cue.start + duration * (i + 1) // count, chunk))
    return result


def timestamp_ms(value):
    seconds, ms = divmod(value, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02},{ms:03}'


def render(cues, max_chars):
    return ''.join(f'{i}\n{timestamp_ms(cue.start)} --> {timestamp_ms(cue.end)}\n'
                   + '\n'.join(cue.text[j:j + max_chars] for j in range(0, len(cue.text), max_chars))
                   + '\n\n' for i, cue in enumerate(cues, 1))


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError('must be a positive integer')
    return number


def duration_ms(value):
    number = float(value)
    if not math.isfinite(number) or number < 0.001:
        raise argparse.ArgumentTypeError('must be finite and at least 0.001 seconds')
    return math.floor(number * 1000)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('-o', '--output', type=Path, required=True)
    parser.add_argument('--max-chars', type=positive_int, default=20, help='characters per line (default: 20)')
    parser.add_argument('--max-lines', type=positive_int, default=2, help='lines per cue (default: 2)')
    parser.add_argument('--max-duration', type=duration_ms, default=5000, metavar='SECONDS',
                        help='seconds per cue (default: 5)')
    args = parser.parse_args(argv)
    partial = Path(str(args.output) + '.partial')
    try:
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError(f'Output already exists: {args.output}')
        original = parse_srt(args.input.read_text(encoding='utf-8-sig'))
        cues = shorten(original, args.max_chars, args.max_lines, args.max_duration)
        with partial.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(render(cues, args.max_chars))
        publish(partial, args.output)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Error: {exc}\n')
    exceptions = sum(len(c.text) > args.max_chars * args.max_lines
                     or c.end - c.start > args.max_duration for c in cues)
    print(f'Wrote {args.output}: {len(original)} → {len(cues)} cues; {exceptions} limit exceptions.')
    print('Split timings are approximate. Original cue start/end boundaries and text are preserved.')
    if exceptions:
        print('Some cues have too little text or time to satisfy every limit without empty cues.', file=sys.stderr)


if __name__ == '__main__':
    main()

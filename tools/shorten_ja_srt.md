# Shorten an existing Japanese SRT

From the project directory:

```bash
.venv/bin/python tools/shorten_ja_srt.py /nas/SR/rbd-375-C.ja.srt -o /nas/SR/rbd-375-C.short.ja.srt
```

The command uses Python's standard library and the existing Linux atomic
publication helper. It does not load the speech engine or modify the input.
An existing output or `<output>.partial` file is rejected. Publication failures
keep the partial file for inspection; move it aside before retrying.

Defaults are 20 characters per line, two lines per cue, and five seconds per cue.
Override these with `--max-chars`, `--max-lines`, and `--max-duration` (seconds).
Output is UTF-8 SRT, with sequential numbering. The input must contain plain text
cues with valid, positive-duration, nonoverlapping SRT timestamps.

Original line breaks are replaced with wrapping; all other text stays in order.
Long cues are divided into balanced chunks, preferring nearby Japanese punctuation.
The chunks receive equal portions of the original cue's duration, rounded to
milliseconds. Original cue start/end boundaries and gaps stay intact. Split timing
is approximate: review the new file during playback for speech alignment.

Limits can conflict when a cue has too few characters or too little time. The
command prioritizes keeping all text and creating nonempty cues lasting at least
one millisecond, and reports any remaining limit exceptions.

Run the tests with:

```bash
.venv/bin/python -m unittest discover -s tests -p test_shorten_ja_srt.py -v
```

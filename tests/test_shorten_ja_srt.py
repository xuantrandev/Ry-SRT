import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from shorten_ja_srt import Cue, parse_srt, render, shorten


class ShortenTests(unittest.TestCase):
    def test_long_text_and_duration_preserve_content_boundaries_and_gaps(self):
        source = [Cue(300, 19981, 'あ' * 55 + '。' + 'い' * 57), Cue(22000, 23000, '次です。')]
        result = shorten(source)
        self.assertEqual(''.join(c.text for c in result), ''.join(c.text for c in source))
        self.assertEqual((result[0].start, result[-2].end), (300, 19981))
        self.assertEqual(result[-1], source[-1])
        self.assertTrue(all(0 < c.end - c.start <= 5000 and len(c.text) <= 40 for c in result))
        self.assertTrue(all(a.end <= b.start for a, b in zip(result, result[1:])))
        blocks = render(result, 20).strip().split('\n\n')
        for i, block in enumerate(blocks, 1):
            lines = block.splitlines()
            self.assertEqual(lines[0], str(i))
            self.assertLessEqual(len(lines[2:]), 2)
            self.assertTrue(all(len(line) <= 20 for line in lines[2:]))
        self.assertEqual(parse_srt(render(result, 20)), result)

    def test_balanced_split_prefers_nearby_punctuation(self):
        result = shorten([Cue(0, 8000, 'あ' * 18 + '。' + 'い' * 21)])
        self.assertEqual(result[0].text, 'あ' * 18 + '。')
        self.assertEqual([(c.start, c.end) for c in result], [(0, 4000), (4000, 8000)])

    def test_duration_only_and_custom_limits(self):
        result = shorten([Cue(0, 12001, 'あ' * 12)], 3, 1, 3000)
        self.assertEqual(len(result), 5)
        self.assertTrue(all(len(c.text) <= 3 and c.end - c.start <= 3000 for c in result))

    def test_impossible_limits_never_drop_text_or_emit_empty_cues(self):
        for cue in [Cue(0, 20000, 'あ'), Cue(0, 1, 'あ' * 100)]:
            result = shorten([cue])
            self.assertEqual(''.join(c.text for c in result), cue.text)
            self.assertTrue(all(c.text and c.end > c.start for c in result))

    def test_bom_crlf_and_wrapping(self):
        self.assertEqual(parse_srt('\ufeff1\r\n00:00:01,000 --> 00:00:02,000\r\n今日\r\nです。\r\n'),
                         [Cue(1000, 2000, '今日です。')])

    def test_invalid_input(self):
        for source in ['', '1\ninvalid\nあ', '1\n00:00:02,000 --> 00:00:01,000\nあ',
                       '1\n00:60:00,000 --> 01:00:01,000\nあ',
                       render([Cue(0, 2000, 'あ'), Cue(1000, 3000, 'い')], 20)]:
            with self.subTest(source=source), self.assertRaises(ValueError):
                parse_srt(source)

    def test_cli_safe_output_and_validation(self):
        script = Path(__file__).resolve().parents[1] / 'tools' / 'shorten_ja_srt.py'
        with tempfile.TemporaryDirectory() as folder:
            source, output = Path(folder) / 'input.srt', Path(folder) / 'output.srt'
            original = render([Cue(0, 19000, 'あ' * 90)], 90)
            source.write_text(original)
            command = [sys.executable, str(script), str(source), '-o', str(output)]
            run = lambda args: subprocess.run(args, cwd='/', capture_output=True, text=True)
            self.assertEqual(run(command).returncode, 0)
            saved = output.read_bytes()
            self.assertNotEqual(run(command).returncode, 0)
            self.assertEqual(output.read_bytes(), saved)
            self.assertEqual(source.read_text(), original)
            output.unlink()
            partial = Path(str(output) + '.partial')
            partial.write_text('keep')
            self.assertNotEqual(run(command).returncode, 0)
            self.assertEqual(partial.read_text(), 'keep')
            partial.unlink()
            for option, value in [('--max-chars', '0'), ('--max-lines', '-1'),
                                  ('--max-duration', 'nan')]:
                self.assertNotEqual(run(command + [option, value]).returncode, 0)
            source.write_text('broken')
            self.assertNotEqual(run(command).returncode, 0)
            self.assertFalse(output.exists())
            self.assertFalse(partial.exists())


if __name__ == '__main__':
    unittest.main()

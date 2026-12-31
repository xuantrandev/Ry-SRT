"""Standalone Japanese formatting and safe output publication."""
import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from transcribe_ja import JapaneseSrt, publish, timestamp


def units(text, step=0.1, offset=0):
    return [dict(text=char, start=offset + i * step, end=offset + (i + 1) * step, join=i > 0)
            for i, char in enumerate(text)]


class JapaneseSrtTests(unittest.TestCase):
    def test_punctuation_spacing_and_incremental_cues(self):
        target = io.StringIO()
        writer = JapaneseSrt(target)
        writer.add(units('今日は晴れです。'))
        writer.add(units('明日も晴れます！', offset=2))
        writer.flush()
        text = target.getvalue()
        self.assertIn('今日は晴れです。\n\n2\n', text)
        self.assertIn('明日も晴れます！', text)
        self.assertNotIn('今 日', text)
        self.assertEqual(writer.count, 2)

    def test_joined_characters_wrap_and_split(self):
        target = io.StringIO()
        writer = JapaneseSrt(target)
        writer.add(units('あ' * 45))
        writer.flush()
        blocks = target.getvalue().strip().split('\n\n')
        self.assertEqual(len(blocks), 2)
        self.assertTrue(all(len(line) <= 20 for block in blocks for line in block.splitlines()[2:]))
        self.assertEqual(''.join(line for block in blocks for line in block.splitlines()[2:]), 'あ' * 45)

    def test_pause_and_duration_boundaries(self):
        target = io.StringIO()
        writer = JapaneseSrt(target)
        writer.add(units('あいうえお', step=1))
        writer.add(units('かき', offset=6))
        writer.flush()
        self.assertEqual(writer.count, 2)
        self.assertIn('00:00:06,000', target.getvalue())

    def test_invalid_native_times_rejected(self):
        for start, end in [(float('nan'), 1), (0, float('inf')), (2, 1), (-1, 1)]:
            with self.subTest(start=start, end=end):
                with self.assertRaises(ValueError):
                    JapaneseSrt(io.StringIO()).add([dict(text='あ', start=start, end=end)])

    def test_timestamp_rounding(self):
        self.assertEqual(timestamp(3599.9996), '01:00:00,000')


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux renameat2 publication')
class PublicationTests(unittest.TestCase):
    def test_atomic_publish_preserves_existing_subtitle(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'out.srt'
            partial = Path(folder) / 'out.srt.partial'
            output.write_text('existing')
            partial.write_text('new')
            with self.assertRaises(FileExistsError):
                publish(partial, output)
            self.assertEqual(output.read_text(), 'existing')
            self.assertEqual(partial.read_text(), 'new')
            output.unlink()
            publish(partial, output)
            self.assertEqual(output.read_text(), 'new')
            self.assertFalse(partial.exists())


if __name__ == '__main__':
    unittest.main()

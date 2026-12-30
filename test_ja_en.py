import tempfile
import unittest
from pathlib import Path
from ja_en import parse_srt, translate_srt, write_new

SRT = "1\n00:00:01,000 --> 00:00:03,000\nこんにちは。\n\n2\n00:00:04,000 --> 00:00:05,500\nありがとう。\n"

class TranslationTests(unittest.TestCase):
    def test_timing_preserved(self):
        out = translate_srt(SRT, lambda texts: ["Hello.", "Thank you."])
        self.assertEqual([c[:2] for c in parse_srt(SRT)], [c[:2] for c in parse_srt(out)])
        self.assertIn("Thank you.", out)

    def test_batches(self):
        events = []
        translate_srt(SRT, lambda texts: ["Hello"] * len(texts), 1, events.append)
        self.assertEqual(events, [0.5, 1])

    def test_bad_translation(self):
        with self.assertRaises(RuntimeError):
            translate_srt(SRT, lambda texts: [])

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder) / "video.en.srt"
            write_new(p, "old")
            with self.assertRaises(FileExistsError):
                write_new(p, "new")
            self.assertEqual(p.read_text(), "old")

    def test_empty(self):
        self.assertEqual(translate_srt("", lambda _: self.fail("Called")), "")

if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path
from ja_en import CT2Translator, MODEL_FILES, TOKENIZER_FILES, convert_model, model_ready, parse_srt, translate_srt, write_new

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

class CT2Tests(unittest.TestCase):
    def fake_model(self, root):
        root.mkdir(parents=True)
        for name in MODEL_FILES:
            (root / name).write_text("mock", encoding="utf-8")

    def test_model_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "model"
            self.assertFalse(model_ready(root))
            self.fake_model(root)
            self.assertTrue(model_ready(root))
            (root / "source.spm").unlink()
            self.assertFalse(model_ready(root))

    def test_conversion_int8_and_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "model"
            def fake_run(args, check):
                self.assertEqual(args[args.index("--quantization")+1], "int8")
                self.assertEqual(args[args.index("--copy_files")+1:], list(TOKENIZER_FILES))
                self.fake_model(Path(args[args.index("--output_dir")+1]))
            with patch("ja_en.subprocess.run", side_effect=fake_run) as call:
                self.assertEqual(convert_model(root, "converter"), root)
                self.assertEqual(convert_model(root, "converter"), root)
                self.assertEqual(call.call_count, 1)

    def test_conversion_failure_keeps_no_partial_target(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "model"
            with patch("ja_en.subprocess.run"):
                with self.assertRaises(RuntimeError):
                    convert_model(root, "converter")
            self.assertFalse(root.exists())

    def test_int8_batch_inference(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "model"
            self.fake_model(root)
            tokenizer = Mock()
            tokenizer.encode.side_effect = lambda text, **kw: [1, 2]
            tokenizer.convert_ids_to_tokens.return_value = ["word", "</s>"]
            tokenizer.convert_tokens_to_ids.return_value = [3]
            tokenizer.decode.return_value = "Hello."
            backend = Mock()
            backend.translate_batch.return_value = [SimpleNamespace(hypotheses=[["hello"]])] * 2
            ct2 = SimpleNamespace(get_supported_compute_types=lambda device: {"int8"}, Translator=Mock(return_value=backend))
            hf = SimpleNamespace(MarianTokenizer=SimpleNamespace(from_pretrained=Mock(return_value=tokenizer)))
            with patch.dict(sys.modules, {"ctranslate2": ct2, "transformers": hf}):
                translator = CT2Translator(root, threads=4, beam_size=3, batch_size=32)
                self.assertEqual(translator(["こんにちは", "ありがとう"]), ["Hello.", "Hello."])
            ct2.Translator.assert_called_once_with(str(root), device="cpu", compute_type="int8", inter_threads=1, intra_threads=4)
            self.assertTrue(hf.MarianTokenizer.from_pretrained.call_args.kwargs["local_files_only"])
            self.assertEqual(backend.translate_batch.call_args.kwargs["max_batch_size"], 32)
            self.assertEqual(backend.translate_batch.call_args.kwargs["beam_size"], 3)
            self.assertEqual(backend.translate_batch.call_args.kwargs["max_input_length"], 0)

if __name__ == "__main__":
    unittest.main()

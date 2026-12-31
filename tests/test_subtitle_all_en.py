"""Batch subtitle discovery and orchestration without model inference."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import subtitle_all_en as batch


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def file(self, name, content='data'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def test_recursive_discovery_handles_names_and_ignores_metadata(self):
        expected = [self.file('child/a $video\n.MP4'), self.file('other/movie.mkv')]
        self.file('._metadata.mp4')
        self.file('notes.txt')
        (self.root / 'symlink').symlink_to(self.root / 'child', target_is_directory=True)
        self.assertEqual(list(batch.discover(self.root)), expected)

    def test_single_video_dry_run_does_not_scan_siblings_or_write(self):
        video = self.file('folder/my $video.MP4')
        self.file('folder/other.mp4')
        with patch.object(batch, 'discover') as discover, \
                patch.object(batch, 'skip_reason', return_value=None) as skip, \
                patch.object(batch, 'preflight') as preflight, \
                patch.object(batch, 'process_video') as process, \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(batch.main([str(video), '--dry-run'], single_video=True), 0)
        discover.assert_not_called()
        preflight.assert_not_called()
        process.assert_not_called()
        skip.assert_called_once_with(video)
        self.assertIn('planned=1', output.getvalue())
        self.assertEqual(set(video.parent.iterdir()), {video, video.parent / 'other.mp4'})

    def test_single_video_reuses_processing_logging_and_thread_selection(self):
        video = self.file('movie.mp4')
        with patch.object(batch, 'ROOT', self.root), \
                patch.object(batch, 'preflight') as preflight, \
                patch.object(batch, 'skip_reason', return_value=None), \
                patch.object(batch, 'process_video') as process, \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(batch.main([str(video), '--threads', '3'], single_video=True), 0)
        preflight.assert_called_once_with(3)
        self.assertEqual(process.call_count, 1)
        self.assertEqual(process.call_args.args[:2], (video, 3))
        self.assertEqual(len(list((self.root / 'tinyasr_data/jobs').glob('batch-en-*.log'))), 1)
        self.assertIn('generated=1', output.getvalue())

    def test_single_video_validation_precedes_processing(self):
        video = self.file('movie.mp4')
        unsupported = self.file('notes.txt')
        for arguments in ([], [str(self.root)], [str(self.root / 'missing.mp4')],
                          [str(unsupported)], [str(video), '--threads', '0']):
            with self.subTest(arguments=arguments), patch.object(batch, 'batch') as run, \
                    patch('sys.stderr', io.StringIO()), self.assertRaises(SystemExit) as error:
                batch.main(arguments, single_video=True)
            self.assertEqual(error.exception.code, 2)
            run.assert_not_called()

    def test_single_video_failure_returns_nonzero(self):
        video = self.file('movie.mp4')
        with patch.object(batch, 'ROOT', self.root), patch.object(batch, 'preflight'), \
                patch.object(batch, 'skip_reason', return_value=None), \
                patch.object(batch, 'process_video', side_effect=RuntimeError('failed')), \
                patch('sys.stdout', new_callable=io.StringIO) as output, patch('sys.stderr', io.StringIO()):
            self.assertEqual(batch.main([str(video)], single_video=True), 1)
        self.assertIn('failed=1', output.getvalue())

    def test_single_video_shell_help_and_skip_from_another_directory(self):
        launcher = Path(__file__).resolve().parents[1] / 'subtitle_en.sh'
        video = self.file('folder with spaces/movie $name.mp4')
        self.file('folder with spaces/movie $name.en.srt', 'existing')
        for arguments in (['--help'], [str(video), '--dry-run']):
            with self.subTest(arguments=arguments):
                result = subprocess.run(['bash', str(launcher), *arguments], cwd='/',
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('subtitle_en.sh' if arguments == ['--help'] else 'skipped=1', result.stdout)
        self.assertEqual((video.parent / 'movie $name.en.srt').read_text(), 'existing')

    def test_english_sidecar_variants_and_exact_stem(self):
        video = self.file('movie.mp4')
        for suffix in ('.en.srt', '-en.srt', '.ENG.ass', '.english.vtt', '.en-US.forced.srt', '.en.sdh.SSA'):
            with self.subTest(suffix=suffix):
                sub = self.file('movie' + suffix)
                self.assertEqual(batch.english_sidecar(video), sub)
                sub.unlink()
        for name in ('movie.srt', 'movie.ja.srt', 'movie2.en.srt', 'movie.englishish.srt'):
            self.file(name)
        self.file('movie.en.srt', '')
        self.assertIsNone(batch.english_sidecar(video))

    def test_embedded_language_tags(self):
        for language, expected in [('eng', True), ('en-US', True), ('EN_us', True), ('ja', False), ('und', False)]:
            result = subprocess.CompletedProcess([], 0, json.dumps({'streams': [{'tags': {'language': language}}]}))
            with self.subTest(language=language), patch.object(batch.subprocess, 'run', return_value=result):
                self.assertEqual(batch.embedded_english(Path('movie.mkv')), expected)

    def test_sidecar_avoids_unnecessary_probe(self):
        video = self.file('movie.mp4')
        self.file('movie.en.srt')
        with patch.object(batch, 'embedded_english') as probe:
            self.assertIn('sidecar', batch.skip_reason(video))
            probe.assert_not_called()

    def test_processing_reuses_japanese_or_runs_transcriber(self):
        video = self.file('movie.mp4')
        with patch.object(batch, 'run_command') as run:
            batch.process_video(video, 2, io.StringIO())
            self.assertEqual(run.call_count, 2)
            self.assertIn(str(batch.ROOT / 'tools/transcribe_ja.py'), run.call_args_list[0].args[0])
        self.file('movie.ja.srt')
        with patch.object(batch, 'run_command') as run:
            batch.process_video(video, 2, io.StringIO())
            self.assertEqual(run.call_count, 1)
            self.assertIn('--translate-source', run.call_args.args[0])

    def test_existing_output_and_partials_are_preserved(self):
        video = self.file('movie.mp4')
        for name in ('movie.en.srt', 'movie.en.srt.partial'):
            with self.subTest(name=name):
                existing = self.file(name, 'original')
                with patch.object(batch, 'run_command') as run, self.assertRaises(FileExistsError):
                    batch.process_video(video, 2, io.StringIO())
                run.assert_not_called()
                self.assertEqual(existing.read_text(), 'original')
                existing.unlink()

    def test_dry_run_continues_after_probe_failure_without_writes(self):
        first = self.file('a.mp4')
        second = self.file('b.mp4')
        args = argparse.Namespace(directory=self.root, dry_run=True, threads=2)
        output = io.StringIO()
        with patch.object(batch, 'skip_reason', side_effect=[ValueError('bad media'), None]), \
                patch.object(batch, 'preflight') as preflight, \
                patch.object(batch, 'process_video') as process, \
                patch('sys.stdout', output), patch('sys.stderr', io.StringIO()):
            self.assertEqual(batch.batch(args), 1)
        preflight.assert_not_called()
        process.assert_not_called()
        self.assertIn('failed=1 planned=1', output.getvalue())
        self.assertEqual(set(self.root.iterdir()), {first, second})

    def test_translation_preserves_timestamps_and_publishes(self):
        source = self.file('movie.ja.srt', '1\n00:00:01,000 --> 00:00:02,000\nこんにちは。\n\n')
        output = self.root / 'movie.en.srt'
        with patch('ja_en.CT2Translator', return_value=lambda texts: ['Hello.']):
            batch.translate(source, output, 2)
        self.assertIn('00:00:01,000 --> 00:00:02,000\nHello.', output.read_text())
        self.assertFalse(output.with_name(output.name + '.partial').exists())
        with self.assertRaises(FileExistsError):
            batch.translate(source, output, 2)

    def test_translation_shortens_japanese_without_changing_source_or_adding_spaces(self):
        from ja_en import parse_srt as parse_translated
        from shorten_ja_srt import Cue, parse_srt, render
        text = 'あ' * 55 + '。' + 'い' * 57
        original = render([Cue(300, 19981, text), Cue(22000, 23000, '次です。')], 20)
        source = self.file('movie.ja.srt', original)
        output = self.root / 'movie.en.srt'
        seen = []

        def translator(texts):
            seen.extend(texts)
            return ['Hello.'] * len(texts)

        with patch('ja_en.CT2Translator', return_value=translator), patch('sys.stdout', io.StringIO()):
            batch.translate(source, output, 2)
        result = parse_srt(output.read_text())
        self.assertEqual(''.join(seen), text + '次です。')
        self.assertTrue(all(len(t) <= 40 and ' ' not in t for t in seen))
        self.assertEqual(len(result), 5)
        self.assertEqual((result[0].start, result[-2].end), (300, 19981))
        self.assertEqual((result[-1].start, result[-1].end), (22000, 23000))
        self.assertTrue(all(0 < c.end - c.start <= 5000 for c in result))
        self.assertTrue(all(a.end <= b.start for a, b in zip(result, result[1:])))
        self.assertEqual([c[0] for c in parse_translated(output.read_text())], list(map(str, range(1, 6))))
        self.assertEqual(source.read_text(), original)

    def test_english_expansion_splits_on_words_and_preserves_text_and_boundaries(self):
        from ja_en import parse_srt
        from shorten_ja_srt import parse_srt as parse_timing
        original = '1\n00:00:01,000 --> 00:00:05,001\nこんにちは。\n\n'
        source = self.file('movie.ja.srt', original)
        output = self.root / 'movie.en.srt'
        english = ' '.join(['This is a longer translated sentence with ordinary words.'] * 5)
        with patch('ja_en.CT2Translator', return_value=lambda texts: [english]), patch('sys.stdout', io.StringIO()):
            batch.translate(source, output, 2)
        result = output.read_text()
        cues = parse_timing(result)
        self.assertGreater(len(cues), 1)
        self.assertEqual((cues[0].start, cues[-1].end), (1000, 5001))
        self.assertTrue(all(a.end == b.start for a, b in zip(cues, cues[1:])))
        self.assertEqual(' '.join(c[2] for c in parse_srt(result)), english)
        for block in result.strip().split('\n\n'):
            lines = block.splitlines()[2:]
            self.assertLessEqual(len(lines), 2)
            self.assertTrue(all(len(line) <= 42 for line in lines))

    def test_too_little_text_or_time_reports_limit_exceptions(self):
        from ja_en import parse_srt
        for index, (end, japanese, english) in enumerate([
                ('00:00:20,000', 'あ', 'Hello.'),
                ('00:00:00,001', 'あ', 'hello ' * 100)]):
            with self.subTest(end=end):
                source = self.file(f'movie{index}.ja.srt', f'1\n00:00:00,000 --> {end}\n{japanese}\n\n')
                output = self.root / f'movie{index}.en.srt'
                with patch('ja_en.CT2Translator', return_value=lambda texts: [english]), \
                        patch('sys.stdout', new_callable=io.StringIO) as log:
                    batch.translate(source, output, 2)
                self.assertIn('1 limit exceptions', log.getvalue())
                self.assertEqual(len(parse_srt(output.read_text())), 1)
                self.assertEqual(parse_srt(output.read_text())[0][2], english.strip())

    def test_invalid_japanese_and_translation_failure_do_not_publish(self):
        for index, original in enumerate(['', 'broken', '1\n00:00:02,000 --> 00:00:01,000\nあ\n\n',
                                          '1\n00:00:01,000 --> 00:00:02,000\nあ\n\n']):
            with self.subTest(original=original):
                source = self.file(f'movie{index}.ja.srt', original)
                output = self.root / f'movie{index}.en.srt'
                with patch('ja_en.CT2Translator', side_effect=RuntimeError('model failed')), \
                        patch('sys.stdout', io.StringIO()), self.assertRaises((ValueError, RuntimeError)):
                    batch.translate(source, output, 2)
                self.assertFalse(output.exists())
                self.assertFalse(Path(str(output) + '.partial').exists())
                self.assertEqual(source.read_text(), original)

    def test_translation_preserves_existing_partial(self):
        source = self.file('movie.ja.srt', '1\n00:00:01,000 --> 00:00:02,000\nあ\n\n')
        output = self.root / 'movie.en.srt'
        partial = self.file('movie.en.srt.partial', 'keep')
        with patch('ja_en.CT2Translator') as translator, self.assertRaises(FileExistsError):
            batch.translate(source, output, 2)
        translator.assert_not_called()
        self.assertEqual(partial.read_text(), 'keep')
        self.assertFalse(output.exists())

    def test_interrupt_terminates_worker_process_group(self):
        with patch.object(batch.subprocess, 'Popen') as popen, patch.object(batch.os, 'killpg') as kill:
            process = popen.return_value
            process.pid = 12345
            process.wait.side_effect = [KeyboardInterrupt, 0]
            process.poll.return_value = None
            with self.assertRaises(KeyboardInterrupt):
                batch.run_command(['worker'], io.StringIO())
            kill.assert_called_once_with(12345, batch.signal.SIGTERM)
            self.assertTrue(popen.call_args.kwargs['start_new_session'])

    def test_transcriber_refuses_existing_japanese_partial(self):
        video = self.file('movie.mp4')
        partial = self.file('movie.ja.srt.partial', 'preserved')
        with (self.root / 'job.log').open('w') as log, self.assertRaises(RuntimeError):
            batch.process_video(video, 2, log)
        self.assertEqual(partial.read_text(), 'preserved')
        self.assertFalse(video.with_suffix('.ja.srt').exists())
        self.assertFalse(video.with_suffix('.en.srt').exists())

    def test_preflight_failure_prevents_all_processing(self):
        self.file('a.mp4')
        args = argparse.Namespace(directory=self.root, dry_run=False, threads=2)
        with patch.object(batch, 'ROOT', self.root), \
                patch.object(batch, 'preflight', side_effect=RuntimeError('dependencies missing')), \
                patch.object(batch, 'process_video') as process:
            with self.assertRaisesRegex(RuntimeError, 'dependencies missing'):
                batch.batch(args)
        process.assert_not_called()

    def test_batch_lock_rejects_concurrent_run(self):
        jobs = self.root / 'tinyasr_data/jobs'
        jobs.mkdir(parents=True)
        args = argparse.Namespace(directory=self.root, dry_run=False, threads=2)
        with (jobs / 'subtitle-all-en.lock').open('a') as lock:
            batch.fcntl.flock(lock, batch.fcntl.LOCK_EX | batch.fcntl.LOCK_NB)
            with patch.object(batch, 'ROOT', self.root), patch.object(batch, 'preflight') as preflight:
                with self.assertRaisesRegex(RuntimeError, 'Another English subtitle batch'):
                    batch.batch(args)
            preflight.assert_not_called()

    def test_processing_failure_does_not_stop_next_video(self):
        self.file('a.mp4')
        self.file('b.mp4')
        args = argparse.Namespace(directory=self.root, dry_run=False, threads=2)
        with patch.object(batch, 'ROOT', self.root), patch.object(batch, 'preflight'), \
                patch.object(batch, 'skip_reason', return_value=None), \
                patch.object(batch, 'process_video', side_effect=[RuntimeError('failed'), None]) as process, \
                patch('sys.stdout', new_callable=io.StringIO) as output, patch('sys.stderr', io.StringIO()):
            self.assertEqual(batch.batch(args), 1)
        self.assertEqual(process.call_count, 2)
        self.assertIn('generated=1 skipped=0 failed=1', output.getvalue())


if __name__ == '__main__':
    unittest.main()

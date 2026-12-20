"""GUI preset resources remain available and writable after wheel installation."""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aeslibs.gui_resources import (
    bundled_examples_directory, prepare_gui_examples, resolve_gui_reference,
)


class TestGUIResources(unittest.TestCase):
    def test_checkout_presets_and_references_are_located(self):
        directory = bundled_examples_directory()
        self.assertTrue((directory / 'gaas_tobin1990_benchmark.json').is_file())
        self.assertTrue((directory / 'experimental_data/qw_dingle1975_energy_vs_width.csv').is_file())
        self.assertEqual(prepare_gui_examples(), directory)

    def test_copy_preserves_existing_user_files_and_reference_bytes(self):
        bundled = bundled_examples_directory()
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / 'examples'
            prepare_gui_examples(target)
            for source in bundled.glob('experimental_data/*.csv'):
                self.assertEqual((target / 'experimental_data' / source.name).read_bytes(),
                                 source.read_bytes())
            project = target / 'gaas_tobin1990_benchmark.json'
            project.write_text('{"user_edited": true}\n')
            prepare_gui_examples(target)
            self.assertEqual(project.read_text(), '{"user_edited": true}\n')
            self.assertNotEqual(project.read_bytes(), (bundled / project.name).read_bytes())
            self.assertFalse((target / 'sample_pn.py').exists())

    def test_failed_preset_copy_does_not_leave_partial_file(self):
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / 'examples'
            with patch('aeslibs.gui_resources.shutil.copyfileobj',
                       side_effect=OSError('simulated read failure')):
                with self.assertRaises(OSError):
                    prepare_gui_examples(target)
            self.assertEqual(list(target.rglob('*.json')), [])
            self.assertEqual(list(target.rglob('*.csv')), [])
            prepare_gui_examples(target)
            self.assertTrue((target / 'gaas_tobin1990_benchmark.json').is_file())

    def test_preset_reference_paths_resolve_outside_checkout(self):
        with TemporaryDirectory() as temporary:
            target = prepare_gui_examples(Path(temporary) / 'examples')
            name = 'qw_dingle1975_energy_vs_width.csv'
            # Windows temporary paths may use 8.3 aliases; normalize both sides.
            expected = (target / 'experimental_data' / name).resolve()
            previous = Path.cwd()
            try:
                os.chdir(temporary)
                for reference in (name, 'experimental_data/' + name,
                                  'examples/experimental_data/' + name):
                    self.assertEqual(Path(resolve_gui_reference(reference, target)).resolve(), expected)
                self.assertEqual(resolve_gui_reference('missing.csv', target), 'missing.csv')
            finally:
                os.chdir(previous)

    def test_explicit_absolute_reference_is_not_replaced_by_same_named_resource(self):
        with TemporaryDirectory() as temporary:
            target = prepare_gui_examples(Path(temporary) / 'examples')
            path = Path(temporary) / 'custom/qw_dingle1975_energy_vs_width.csv'
            self.assertEqual(resolve_gui_reference(path, target), str(path))
            path.parent.mkdir()
            path.write_text('custom data')
            self.assertEqual(resolve_gui_reference(path, target), str(path))


class TestGUIResourceCopyFailures(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.bundled = root / 'bundled'
        self.bundled.mkdir()
        self.source = self.bundled / 'preset.json'
        self.source.write_bytes(b'{"T": 300}\n')
        self.destination = root / 'workspace'
        self.target = self.destination / self.source.name
        bundled = patch('aeslibs.gui_resources.bundled_examples_directory',
                        return_value=self.bundled)
        bundled.start()
        self.addCleanup(bundled.stop)

    def assert_copy_retries_after_failure(self):
        self.assertFalse(self.target.exists())
        self.assertEqual(prepare_gui_examples(self.destination), self.destination)
        self.assertEqual(self.target.read_bytes(), self.source.read_bytes())

    def test_concurrent_destination_creation_preserves_the_other_file(self):
        original_open = Path.open

        def create_before_exclusive_open(path, mode='r', *args, **kwargs):
            if path == self.target and mode == 'xb':
                with original_open(path, 'wb') as other:
                    other.write(b'created by another launch')
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, 'open', create_before_exclusive_open):
            with patch('aeslibs.gui_resources.shutil.copyfileobj') as copy:
                self.assertEqual(prepare_gui_examples(self.destination), self.destination)
                copy.assert_not_called()
        self.assertEqual(self.target.read_bytes(), b'created by another launch')

    def test_source_open_file_exists_error_propagates_and_allows_retry(self):
        original_open = Path.open
        failure = FileExistsError('source read failed')

        def fail_source_read(path, mode='r', *args, **kwargs):
            if path == self.source and mode == 'rb':
                raise failure
            return original_open(path, mode, *args, **kwargs)

        with patch.object(Path, 'open', fail_source_read):
            with self.assertRaises(FileExistsError) as caught:
                prepare_gui_examples(self.destination)
        self.assertIs(caught.exception, failure)
        self.assert_copy_retries_after_failure()

    def test_partial_copy_file_exists_error_propagates_and_allows_retry(self):
        failure = FileExistsError('copy failed')

        def fail_after_partial_write(source, destination):
            destination.write(b'partial')
            raise failure

        with patch('aeslibs.gui_resources.shutil.copyfileobj',
                   side_effect=fail_after_partial_write):
            with self.assertRaises(FileExistsError) as caught:
                prepare_gui_examples(self.destination)
        self.assertIs(caught.exception, failure)
        self.assert_copy_retries_after_failure()

    def test_destination_close_file_exists_error_propagates_and_allows_retry(self):
        original_open = Path.open
        failure = FileExistsError('destination close failed')

        class FailedClose:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self.stream.__enter__()

            def __exit__(self, *exc):
                self.stream.__exit__(*exc)
                raise failure

        def fail_destination_close(path, mode='r', *args, **kwargs):
            stream = original_open(path, mode, *args, **kwargs)
            return FailedClose(stream) if path == self.target and mode == 'xb' else stream

        with patch.object(Path, 'open', fail_destination_close):
            with self.assertRaises(FileExistsError) as caught:
                prepare_gui_examples(self.destination)
        self.assertIs(caught.exception, failure)
        self.assert_copy_retries_after_failure()

    def test_interrupt_during_copy_propagates_and_removes_partial_file(self):
        for exception in (KeyboardInterrupt, SystemExit):
            with self.subTest(exception=exception):
                failure = exception('copy interrupted')

                def interrupt_copy(source, destination):
                    destination.write(b'partial')
                    raise failure

                with patch('aeslibs.gui_resources.shutil.copyfileobj',
                           side_effect=interrupt_copy):
                    with self.assertRaises(exception) as caught:
                        prepare_gui_examples(self.destination)
                self.assertIs(caught.exception, failure)
                self.assertFalse(self.target.exists())
        self.assert_copy_retries_after_failure()

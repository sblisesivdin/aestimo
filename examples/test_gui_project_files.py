"""Check GUI file handling without creating a Tk window."""
import builtins
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aestimo_gui import AestimoGUI
from aeslibs.file_io import write_json_atomically


class GUIProjectFilesTests(unittest.TestCase):
    def test_default_project_preserves_existing_user_file(self):
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'untitled_project.json'
            original = b'{"user_edited": true}\n'
            project.write_bytes(original)
            app = SimpleNamespace(examples_dir=directory,
                                  get_current_configuration=Mock())
            AestimoGUI.auto_save_default_project(app)
            self.assertEqual(project.read_bytes(), original)
            app.get_current_configuration.assert_not_called()

    def test_default_project_creates_missing_file(self):
        with TemporaryDirectory() as directory:
            config = {'description': 'InGaN quantum well'}
            app = SimpleNamespace(examples_dir=str(Path(directory) / 'examples'),
                                  get_current_configuration=lambda: config)
            AestimoGUI.auto_save_default_project(app)
            project = Path(app.examples_dir) / 'untitled_project.json'
            self.assertEqual(json.loads(project.read_text(encoding='utf-8')), config)

    def test_default_project_handles_concurrent_creation(self):
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'untitled_project.json'
            def configuration():
                project.write_text('{"other_launch": true}', encoding='utf-8')
                return {'replacement': True}
            app = SimpleNamespace(examples_dir=directory,
                                  get_current_configuration=configuration)
            AestimoGUI.auto_save_default_project(app)
            self.assertEqual(json.loads(project.read_text()), {'other_launch': True})

    def test_failed_default_project_serialization_leaves_no_file(self):
        with TemporaryDirectory() as directory:
            app = SimpleNamespace(examples_dir=directory,
                                  get_current_configuration=lambda: {'invalid': object()})
            with patch('builtins.print'):
                AestimoGUI.auto_save_default_project(app)
            self.assertFalse((Path(directory) / 'untitled_project.json').exists())

    def test_failed_default_project_write_removes_partial_file(self):
        with TemporaryDirectory() as directory:
            app = SimpleNamespace(examples_dir=directory,
                                  get_current_configuration=lambda: {'ready': True})
            with patch('aeslibs.file_io.os.fsync', side_effect=OSError('disk full')), \
                    patch('builtins.print'):
                AestimoGUI.auto_save_default_project(app)
            self.assertFalse((Path(directory) / 'untitled_project.json').exists())

    def test_failed_console_log_save_preserves_existing_file(self):
        with TemporaryDirectory() as directory:
            logfile = Path(directory) / 'console.log'
            logfile.write_text('old log', encoding='utf-8')
            app = SimpleNamespace(examples_dir=directory, project_name='project',
                                  console_text=Mock(), status_label=Mock())
            app.console_text.get.return_value = 'new log'
            with patch('tkinter.filedialog.asksaveasfilename', return_value=str(logfile)), \
                    patch('aeslibs.file_io.os.replace', side_effect=OSError('disk full')), \
                    patch('tkinter.messagebox.showerror') as error:
                AestimoGUI.save_console_log(app)
            self.assertEqual(logfile.read_text(encoding='utf-8'), 'old log')
            error.assert_called_once()
            self.assertFalse(list(Path(directory).glob('*.tmp')))

    def test_failed_project_save_does_not_truncate_existing_file(self):
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'project.json'
            original = b'{"user_edited": true}\n'
            project.write_bytes(original)
            app = SimpleNamespace(examples_dir=directory, project_name='project',
                                  get_current_configuration=lambda: {'invalid': object()},
                                  status_label=Mock())
            with patch('tkinter.filedialog.asksaveasfilename', return_value=str(project)), \
                    patch('tkinter.messagebox.showerror') as error:
                AestimoGUI.save_project(app)
            self.assertEqual(project.read_bytes(), original)
            self.assertEqual(list(Path(directory).glob('*.tmp')), [])
            error.assert_called_once()

    def test_atomic_json_replacement_cleans_up_on_io_error(self):
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'project.json'
            project.write_text('{"original": true}', encoding='utf-8')
            with patch('aeslibs.file_io.os.replace', side_effect=OSError('disk error')):
                with self.assertRaises(OSError):
                    write_json_atomically(project, {'replacement': True})
            self.assertEqual(project.read_text(encoding='utf-8'), '{"original": true}')
            self.assertEqual(list(Path(directory).glob('*.tmp')), [])

    def test_malformed_database_import_does_not_update_any_section(self):
        with TemporaryDirectory() as directory:
            payload = {'materialproperty': {'New': {'Eg': 1.2}},
                       'alloyproperty': ['invalid section']}
            path = Path(directory) / 'bad_database.json'
            path.write_text(json.dumps(payload), encoding='utf-8')
            materials = {'Original': {'Eg': 1.1}}
            app = SimpleNamespace(examples_dir=directory, db_selector=Mock(),
                                  update_material_editor=Mock())
            with patch('aestimo_gui.database.materialproperty', materials), \
                    patch('tkinter.filedialog.askopenfilename', return_value=str(path)), \
                    patch('tkinter.messagebox.showerror') as error, \
                    patch('tkinter.messagebox.showinfo') as info:
                AestimoGUI.load_database_from_file(app)
            self.assertEqual(materials, {'Original': {'Eg': 1.1}})
            error.assert_called_once()
            info.assert_not_called()
            app.update_material_editor.assert_not_called()

    def test_valid_database_import_preserves_existing_keys(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'database.json'
            path.write_text(json.dumps({'materialproperty': {'New': {'Eg': 1.2}},
                                        'alloyproperty': {'NewAlloy': {'B': 0.5}}}),
                            encoding='utf-8')
            materials = {'Original': {'Eg': 1.1}}
            alloys = {}
            app = SimpleNamespace(examples_dir=directory, db_selector=Mock(),
                                  update_material_editor=Mock())
            with patch('aestimo_gui.database.materialproperty', materials), \
                    patch('aestimo_gui.database.alloyproperty', alloys), \
                    patch('tkinter.filedialog.askopenfilename', return_value=str(path)), \
                    patch('tkinter.messagebox.showerror') as error, \
                    patch('tkinter.messagebox.showinfo') as info:
                AestimoGUI.load_database_from_file(app)
            self.assertEqual(materials['Original'], {'Eg': 1.1})
            self.assertEqual(materials['New'], {'Eg': 1.2})
            self.assertEqual(alloys['NewAlloy'], {'B': 0.5})
            error.assert_not_called()
            info.assert_called_once()
            app.update_material_editor.assert_called_once()

    def test_utf8_project_load_is_independent_of_system_encoding(self):
        with TemporaryDirectory() as directory:
            project = Path(directory) / 'quantum_well.json'
            config = {'description': 'Türkçe – ψ electron state', 'material': []}
            project.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
            app = SimpleNamespace(load_configuration=Mock(), status_label=Mock(),
                                  load_previous_results_for_project=Mock(return_value=None))
            real_open = builtins.open
            def locale_open(file, mode='r', *args, **kwargs):
                if 'b' not in mode and 'encoding' not in kwargs:
                    kwargs['encoding'] = 'cp1252'
                return real_open(file, mode, *args, **kwargs)
            with patch('builtins.open', side_effect=locale_open), \
                    patch('tkinter.messagebox.showerror') as error:
                AestimoGUI.load_project(app, str(project))
            app.load_configuration.assert_called_once_with(config)
            error.assert_not_called()


if __name__ == '__main__':
    unittest.main()

"""Legacy log-size checks remain callable and figure selection uses existing tabs."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tkinter
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import aestimo_gui
from aestimo_gui import AestimoGUI


class TestLegacyLogMetadata(unittest.TestCase):
    def setUp(self):
        self.gui = SimpleNamespace(_closing=False, _last_log_size=-1, after=Mock())
        self.gui.poll_log_file = MethodType(AestimoGUI.poll_log_file, self.gui)

    def test_file_growth_truncation_and_removal_update_metadata_without_timers(self):
        previous = Path.cwd()
        with TemporaryDirectory() as temporary:
            try:
                os.chdir(temporary)
                self.assertIsNone(self.gui.poll_log_file())
                self.assertEqual(self.gui._last_log_size, -1)
                path = Path("aestimo.log")
                for content in (b"first\n", b"first\nsecond\n", b""):
                    path.write_bytes(content)
                    self.gui.poll_log_file()
                    self.assertEqual(self.gui._last_log_size, len(content))
                path.unlink()
                self.gui.poll_log_file()
                self.assertEqual(self.gui._last_log_size, -1)
            finally:
                os.chdir(previous)
        self.gui.after.assert_not_called()

    def test_metadata_check_never_reads_log_contents(self):
        with patch.object(aestimo_gui.os.path, "getsize", return_value=42):
            with patch("builtins.open", side_effect=AssertionError("log contents must not be read")):
                self.gui.poll_log_file()
        self.assertEqual(self.gui._last_log_size, 42)
        self.gui.after.assert_not_called()

    def test_filesystem_error_is_reported_and_preserves_last_known_size(self):
        self.gui._last_log_size = 42
        error = PermissionError("metadata access denied")
        with patch.object(aestimo_gui.os.path, "getsize", side_effect=error):
            with patch.object(aestimo_gui.aestimo.logger, "warning") as warning:
                self.gui.poll_log_file()
        warning.assert_called_once()
        self.assertIs(warning.call_args.args[1], error)
        self.assertEqual(self.gui._last_log_size, 42)
        self.gui.after.assert_not_called()

    def test_unexpected_errors_and_interrupts_propagate(self):
        for error_type in (RuntimeError, TypeError, KeyboardInterrupt, SystemExit):
            with self.subTest(error=error_type.__name__):
                with patch.object(aestimo_gui.os.path, "getsize", side_effect=error_type("unexpected failure")):
                    with self.assertRaises(error_type):
                        self.gui.poll_log_file()
        self.gui.after.assert_not_called()

    def test_closed_gui_does_not_query_metadata(self):
        self.gui._closing = True
        with patch.object(aestimo_gui.os.path, "getsize") as getsize:
            self.gui.poll_log_file()
        getsize.assert_not_called()
        self.gui.after.assert_not_called()

    def test_legacy_benchmark_does_not_create_a_hundred_pending_timers(self):
        from examples import benchmark_gui_speed

        previous = Path.cwd()
        with TemporaryDirectory() as temporary:
            try:
                os.chdir(temporary)
                with redirect_stdout(io.StringIO()):
                    metrics = benchmark_gui_speed.benchmark_log_poller(self.gui)
                self.assertEqual(self.gui._last_log_size, Path("aestimo.log").stat().st_size)
            finally:
                os.chdir(previous)
        self.assertEqual(set(metrics), {"total_ms", "us_per_poll"})
        self.gui.after.assert_not_called()


class TestFigureTabSelection(unittest.TestCase):
    def setUp(self):
        self.views = []
        self.selection_error = None
        self.old_widget = Mock()
        self.gui = SimpleNamespace(results_container=Mock())
        self.gui.results_container.winfo_children.return_value = [self.old_widget]
        tab_patch = patch.object(aestimo_gui.customtkinter, "CTkTabview", side_effect=self.create_tabview)
        self.tab_constructor = tab_patch.start()
        self.addCleanup(tab_patch.stop)
        for target, attribute in (("FigureCanvasTkAgg", "canvas"), ("NavigationToolbar2Tk", "toolbar")):
            replacement = patch.object(aestimo_gui, target)
            setattr(self, attribute, replacement.start())
            self.addCleanup(replacement.stop)
        label_patch = patch.object(aestimo_gui.customtkinter, "CTkLabel")
        self.label = label_patch.start()
        self.addCleanup(label_patch.stop)

    def create_tabview(self, *args, **kwargs):
        view = SimpleNamespace(tabs={}, selected=None, pack=Mock())

        def add(name):
            view.tabs[name] = Mock()
            if view.selected is None:
                view.selected = name

        def select(name):
            if self.selection_error is not None:
                raise self.selection_error
            if name not in view.tabs:
                raise ValueError(f"No tab named {name}")
            view.selected = name

        view.add = Mock(side_effect=add)
        view.tab = Mock(side_effect=view.tabs.__getitem__)
        view.set = Mock(side_effect=select)
        self.views.append(view)
        return view

    def display(self, figures, **kwargs):
        with redirect_stdout(io.StringIO()):
            AestimoGUI.display_figures(self.gui, figures, **kwargs)

    def test_missing_first_figure_selects_the_first_tab_actually_created(self):
        figure = SimpleNamespace(axes=[])
        self.display([None, figure])
        self.views[0].set.assert_called_once_with("Charge Density")
        self.assertEqual(self.views[0].selected, "Charge Density")
        self.assertIs(self.canvas.call_args.args[0], figure)
        self.canvas.return_value.draw.assert_called_once_with()
        self.old_widget.destroy.assert_called_once_with()

    def test_custom_titles_keep_fallback_names_and_original_figure_indices(self):
        self.display([None, SimpleNamespace(axes=[])], figure_titles=["First"])
        self.views[0].set.assert_called_once_with("Figure 2")

    def test_main_figures_keep_focus_when_study_figures_are_added(self):
        self.display([SimpleNamespace(axes=[])], study_figures=[SimpleNamespace(axes=[])])
        self.views[0].set.assert_called_once_with("Band Diagram")
        self.assertEqual(self.views[0].selected, "Band Diagram")
        self.assertIn("Solar Study", self.views[0].tabs)
        self.assertEqual(self.canvas.return_value.draw.call_count, 2)

    def test_study_only_results_do_not_select_a_nonexistent_main_figure(self):
        self.display([None], study_figures=[SimpleNamespace(axes=[])])
        self.views[0].set.assert_not_called()
        self.assertEqual(self.views[0].selected, "Solar Study")
        self.assertIn("J-V Characteristic", self.views[1].tabs)

    def test_absent_figures_do_not_attempt_tab_selection(self):
        self.display([None, None])
        self.views[0].set.assert_not_called()
        self.canvas.assert_not_called()

    def test_tab_selection_errors_are_visible(self):
        for error_type in (RuntimeError, tkinter.TclError):
            with self.subTest(error=error_type.__name__):
                error = error_type("tab selection failed")
                self.selection_error = error
                with self.assertRaises(error_type) as caught:
                    self.display([SimpleNamespace(axes=[])])
                self.assertIs(caught.exception, error)

    def test_empty_results_keep_the_existing_placeholder(self):
        self.display([])
        self.label.assert_called_once_with(self.gui.results_container, text="No figures generated.")
        self.tab_constructor.assert_not_called()
        self.canvas.assert_not_called()

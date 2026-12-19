"""Read failures and partial stress exports must not leak files or tracing state."""
import importlib.util
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tracemalloc
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch, sentinel

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class TestLegacyPackageReadme(unittest.TestCase):
    def execute_package(self, stream):
        name = "aestimo_legacy_resource_test"
        spec = importlib.util.spec_from_file_location(
            name, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
        package = importlib.util.module_from_spec(spec)
        modules = {name: package}
        for child_name in ("aestimo", "config", "database", "intersubband_optical_transitions"):
            child = ModuleType(name + "." + child_name)
            setattr(package, child_name, child)
            modules[child.__name__] = child
        package.aestimo.run_aestimo = sentinel.run_aestimo
        package.aestimo.StructureFrom = sentinel.StructureFrom
        package.aestimo.output_directory = "legacy-output"
        package.aestimo.__version__ = "4.0.0"
        # Stub relative imports to isolate this legacy initializer's file lifetime.
        with patch.dict(sys.modules, modules), patch("builtins.open", return_value=stream):
            spec.loader.exec_module(package)
        return package

    def test_readme_closes_and_package_metadata_and_exports_are_preserved(self):
        stream = io.StringIO("README: μ and scientific software\n")
        package = self.execute_package(stream)
        self.assertTrue(stream.closed)
        self.assertEqual(package.__doc__, "README: μ and scientific software\n")
        self.assertEqual(package.__version__, "4.0.0")
        self.assertIs(package.run_aestimo, sentinel.run_aestimo)
        self.assertIs(package.StructureFrom, sentinel.StructureFrom)
        self.assertEqual(package.output_directory, "legacy-output")
        self.assertEqual(package.localpath("README.md"), str(ROOT / "README.md"))

    def test_read_failure_closes_the_handle_and_propagates(self):
        class BrokenReadme(io.StringIO):
            def read(self, *args, **kwargs):
                raise OSError("README read failed")

        stream = BrokenReadme("partial README")
        with self.assertRaisesRegex(OSError, "README read failed"):
            self.execute_package(stream)
        self.assertTrue(stream.closed)


class TestStressResourceCleanup(unittest.TestCase):
    def setUp(self):
        from examples import stress_test_suite
        self.stress = stress_test_suite
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        examples = self.root / "examples"
        examples.mkdir()
        self.config = examples / "laser_nakamura1996_blue_mqw.json"
        self.config.write_text(json.dumps({"layers": [{"material": "GaN"}]}), encoding="utf-8")
        # A pre-existing legacy export folder must remain untouched.
        original_folder = examples / "temp_stress_export"
        original_folder.mkdir()
        self.original_export = original_folder / "stress_export.png"
        self.original_export.write_bytes(b"existing user data")
        self.export_directories = []

        def export_directory(*args, **kwargs):
            directory = TemporaryDirectory(*args, dir=self.root, **kwargs)
            self.export_directories.append(Path(directory.name))
            return directory

        self.trace = Mock()
        self.trace.is_tracing.return_value = False
        before = Mock()
        after = Mock()
        after.compare_to.return_value = [SimpleNamespace(size_diff=2048)]
        self.trace.take_snapshot.side_effect = [before, after]
        self.trace_patch = patch.object(self.stress, "tracemalloc", self.trace)
        self.trace_patch.start()
        self.addCleanup(self.trace_patch.stop)

        patches = (
            (patch.object(self.stress, "BASE_DIR", str(self.root)), None),
            (patch.object(self.stress, "TemporaryDirectory", side_effect=export_directory), None),
            (patch.object(self.stress, "logger"), "logger"),
            (patch.object(self.stress.plt, "Figure", side_effect=[sentinel.render_figure, sentinel.export_figure]), "figures"),
            (patch.object(self.stress.plt, "close"), "close"),
            (patch.object(self.stress.sd, "render_device_diagram"), "render"),
            (patch.object(self.stress.sd, "export_publication_figure", side_effect=self.write_export), "export"),
        )
        for replacement, attribute in patches:
            value = replacement.start()
            self.addCleanup(replacement.stop)
            if attribute is not None:
                setattr(self, attribute, value)

    def write_export(self, figure, filename, dpi=300, format=None):
        Path(filename).write_bytes((f"{format}:{dpi}\n" * 200).encode("ascii"))

    def assert_exports_cleaned(self):
        self.assertEqual(len(self.export_directories), 1)
        self.assertFalse(self.export_directories[0].exists())
        self.assertEqual(self.original_export.read_bytes(), b"existing user data")

    def test_success_preserves_render_and_export_workload_and_cleans_its_resources(self):
        self.stress.test_phase_5_resource_leak_stability()
        self.assertEqual(self.render.call_count, 51)
        self.assertEqual([Path(item.args[1]).name for item in self.export.call_args_list],
                         ["stress_export.png", "stress_export.svg", "stress_export.pdf"])
        self.assertEqual([item.kwargs["format"] for item in self.export.call_args_list], ["png", "svg", "pdf"])
        self.assertTrue(all(item.kwargs["dpi"] == 300 for item in self.export.call_args_list))
        self.assertEqual(self.close.call_args_list, [call(sentinel.render_figure), call(sentinel.export_figure)])
        self.trace.start.assert_called_once_with()
        self.trace.stop.assert_called_once_with()
        self.assert_exports_cleaned()

    def test_partial_export_failure_closes_figures_and_removes_partial_files(self):
        def fail_svg(figure, filename, dpi=300, format=None):
            self.write_export(figure, filename, dpi=dpi, format=format)
            if format == "svg":
                raise OSError("SVG export failed")

        self.export.side_effect = fail_svg
        with self.assertRaisesRegex(OSError, "SVG export failed"):
            self.stress.test_phase_5_resource_leak_stability()
        self.assertEqual(self.export.call_count, 2)
        self.assertEqual(self.close.call_args_list, [call(sentinel.render_figure), call(sentinel.export_figure)])
        self.trace.stop.assert_called_once_with()
        self.assert_exports_cleaned()

    def test_cycle_render_failure_closes_figure_and_stops_owned_tracing(self):
        self.render.side_effect = RuntimeError("cycle render failed")
        with self.assertRaisesRegex(RuntimeError, "cycle render failed"):
            self.stress.test_phase_5_resource_leak_stability()
        self.close.assert_called_once_with(sentinel.render_figure)
        self.trace.stop.assert_called_once_with()
        self.export.assert_not_called()
        self.assertEqual(self.export_directories, [])

    def test_export_render_failure_cleans_figure_and_directory(self):
        def render(figure, *args, **kwargs):
            if figure is sentinel.export_figure:
                raise RuntimeError("export render failed")

        self.render.side_effect = render
        with self.assertRaisesRegex(RuntimeError, "export render failed"):
            self.stress.test_phase_5_resource_leak_stability()
        self.assertEqual(self.close.call_args_list, [call(sentinel.render_figure), call(sentinel.export_figure)])
        self.trace.stop.assert_called_once_with()
        self.export.assert_not_called()
        self.assert_exports_cleaned()

    def test_invalid_configuration_stops_tracing_before_allocating_figures(self):
        self.config.write_text("{", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            self.stress.test_phase_5_resource_leak_stability()
        self.trace.stop.assert_called_once_with()
        self.figures.assert_not_called()
        self.assertEqual(self.export_directories, [])

    def test_caller_owned_tracing_is_not_stopped_on_success(self):
        self.trace.is_tracing.return_value = True
        self.stress.test_phase_5_resource_leak_stability()
        self.trace.start.assert_not_called()
        self.trace.stop.assert_not_called()
        self.assert_exports_cleaned()

    def test_caller_owned_tracing_is_not_stopped_on_failure(self):
        self.trace.is_tracing.return_value = True
        self.render.side_effect = RuntimeError("render failed")
        with self.assertRaisesRegex(RuntimeError, "render failed"):
            self.stress.test_phase_5_resource_leak_stability()
        self.trace.start.assert_not_called()
        self.trace.stop.assert_not_called()
        self.close.assert_called_once_with(sentinel.render_figure)

    def test_real_caller_tracing_remains_enabled(self):
        self.trace_patch.stop()
        tracing_was_active = tracemalloc.is_tracing()
        if not tracing_was_active:
            tracemalloc.start()
        try:
            self.stress.test_phase_5_resource_leak_stability()
            self.assertTrue(tracemalloc.is_tracing())
            self.assert_exports_cleaned()
        finally:
            if not tracing_was_active:
                tracemalloc.stop()

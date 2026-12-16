"""Optional input errors remain recoverable without hiding unexpected failures."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aeslibs import experimental_validation as validation
import run_baseline


class TestExperimentalMetadataErrors(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / "measurements.csv"

    def load(self, text):
        self.source.write_text(text, encoding="utf-8")
        return validation.load_experimental_metadata(self.source)

    def test_valid_headers_and_header_boundary_are_preserved(self):
        metadata = self.load(
            "# Area: 1e-4 cm^2\n"
            "# Doping: p-side: 1e18 cm^-3, n-side: 2e17 cm^-3\n"
            "0.0,1e-9\n# Area: 2.0 cm^2\n"
        )
        self.assertEqual(metadata, {"area_cm2": 1e-4, "doping_p": 1e18, "doping_n": 2e17})

    def test_bad_area_retains_previous_value_and_continues(self):
        with self.assertLogs(validation.__name__, level="WARNING") as logs:
            metadata = self.load(
                "# Area: 1e-4 cm^2\n# Area: invalid cm^2\n"
                "# Doping: n-side: 2e17 cm^-3\n0,0\n"
            )
        self.assertEqual(metadata, {"area_cm2": 1e-4, "doping_n": 2e17})
        self.assertIn("invalid area metadata", logs.output[0])
        self.assertIn("line 2", logs.output[0])

    def test_bad_doping_preserves_partial_metadata_and_continues(self):
        cases = [
            ("p-side: 1e18 cm^-3, n-side: invalid cm^-3", {"doping_p": 1e18}),
            ("p-side: invalid cm^-3, n-side: 2e17 cm^-3", {}),
        ]
        for header, expected in cases:
            with self.subTest(header=header):
                with self.assertLogs(validation.__name__, level="WARNING") as logs:
                    metadata = self.load(f"# Doping: {header}\n# Area: 1e-4 cm^2\n0,0\n")
                self.assertEqual(metadata, dict(expected, area_cm2=1e-4))
                self.assertIn("invalid doping metadata", logs.output[0])

    def test_missing_file_remains_optional(self):
        self.assertEqual(validation.load_experimental_metadata(self.source), {})

    def test_read_errors_keep_the_existing_warning_and_empty_result(self):
        self.source.write_text("# Area: 1e-4 cm^2\n", encoding="utf-8")
        errors = [PermissionError("denied"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                output = io.StringIO()
                with patch("builtins.open", side_effect=error), redirect_stdout(output):
                    self.assertEqual(validation.load_experimental_metadata(self.source), {})
                self.assertIn("Warning: Could not parse metadata", output.getvalue())

    def test_interrupts_and_unexpected_conversion_errors_propagate(self):
        for text in ("# Area: 1e-4 cm^2\n", "# Doping: n-side: 1e18 cm^-3\n"):
            self.source.write_text(text, encoding="utf-8")
            for error in (KeyboardInterrupt, SystemExit, RuntimeError):
                with self.subTest(text=text, error=error.__name__):
                    with patch.object(validation, "float", side_effect=error, create=True):
                        with self.assertRaises(error):
                            validation.load_experimental_metadata(self.source)


class TestBaselineConfigurationErrors(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / "baseline.json"

    def save(self, config):
        self.source.write_text(json.dumps(config), encoding="utf-8")

    def test_numeric_conversion_layers_and_aliases_are_preserved(self):
        self.save({
            "layers": [{"thickness": "10", "material": "GaAs", "doping": "1e18",
                        "doping_type": "n", "type": "barrier"}],
            "temp": "300", "field": "1e5", "vstep": "0.05", "area": "1e-4",
            "mat_sys": "Zincblende", "sub_e": "2", "device_type": "Solar Cell",
        })
        config = run_baseline.build_config(self.source)
        self.assertEqual(config["material"], [[10.0, "GaAs", 0.0, 0.0, 1e18, "n", "barrier"]])
        self.assertNotIn("layers", config)
        self.assertEqual(config["temp"], 300.0)
        self.assertEqual(config["Fapplied"], 1e5)
        self.assertEqual(config["Each_Step"], 0.05)
        self.assertEqual(config["device_area"], 1e-4)
        self.assertEqual(config["mat_type"], "Zincblende")
        self.assertEqual(config["subnumber_e"], 2)
        self.assertEqual(config["comp_scheme"], 9)
        self.assertTrue(config["photovoltaic_mode"])
        self.assertFalse(config["enable_experimental_validation"])

    def test_invalid_numeric_values_are_retained_with_a_warning(self):
        for value in ("auto", None, [], {}, 10 ** 400):
            with self.subTest(value_type=type(value).__name__):
                self.save({"area": value, "vstep": "0.1"})
                with self.assertLogs(run_baseline.__name__, level="WARNING") as logs:
                    config = run_baseline.build_config(self.source)
                self.assertEqual(config["area"], value)
                self.assertEqual(config["device_area"], value)
                self.assertEqual(config["Each_Step"], 0.1)
                self.assertIn("baseline setting area", logs.output[0])

    def test_interrupts_and_unexpected_conversion_errors_propagate(self):
        self.save({"temp": "300"})
        for error in (KeyboardInterrupt, SystemExit, RuntimeError):
            with self.subTest(error=error.__name__):
                with patch.object(run_baseline, "float", side_effect=error, create=True):
                    with self.assertRaises(error):
                        run_baseline.build_config(self.source)

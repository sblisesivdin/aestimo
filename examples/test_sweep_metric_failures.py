"""Failed sweep metrics must not be exported as fabricated zero measurements."""
from contextlib import ExitStack, redirect_stdout
import csv
import io
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run_sweeps
import run_other_sweeps


class TestSweepMetricFailures(unittest.TestCase):
    def setUp(self):
        self.voltage = np.array([0.0, 0.5, 1.0])
        self.current_density = np.array([-0.010, -0.005, 0.005])
        self.expected = (10.0, 0.75, 100.0 / 3.0, 2.5)
        self.extractors = (
            run_sweeps.extract_solar_metrics,
            run_other_sweeps.extract_metrics,
        )

    def test_valid_curve_preserves_units_and_interpolated_metrics(self):
        for extract in self.extractors:
            with self.subTest(extract=extract.__name__):
                np.testing.assert_allclose(extract(self.voltage, self.current_density), self.expected)

    def test_successful_zero_metrics_remain_valid(self):
        for extract in self.extractors:
            with self.subTest(extract=extract.__name__):
                self.assertEqual(extract(self.voltage, np.array([0.0, 0.005, 0.010])), (0.0, 0.0, 0.0, 0.0))

    def test_incomplete_curves_raise_instead_of_returning_zeros(self):
        for extract in self.extractors:
            for v_count, j_count in ((0, 0), (1, 1), (1, 3), (3, 1)):
                with self.subTest(extract=extract.__name__, lengths=(v_count, j_count)):
                    with self.assertRaisesRegex(ValueError, "at least two I-V samples"):
                        extract(self.voltage[:v_count], self.current_density[:j_count])

    def test_voc_interpolation_failures_and_interrupts_propagate(self):
        for extract in self.extractors:
            for error_type in (ValueError, RuntimeError, KeyboardInterrupt, SystemExit):
                with self.subTest(extract=extract.__name__, error=error_type.__name__):
                    error = error_type("interpolation failed")
                    with patch.object(np, "interp", side_effect=[-10.0, error]):
                        with self.assertRaises(error_type) as caught:
                            extract(self.voltage, self.current_density)
                    self.assertIs(caught.exception, error)

    def test_sweeps_report_incomplete_points_and_export_only_valid_results(self):
        cases = (
            (run_sweeps, run_sweeps.run_thickness_sweep, 5,
             "results/thickness_sweep/thickness_results.csv", "Thickness(nm)"),
            (run_other_sweeps, run_other_sweeps.run_defect_sweep, 4,
             "results/defect_sweep/defect_results.csv", "Tau(s)"),
            (run_other_sweeps, run_other_sweeps.run_indium_sweep, 4,
             "results/high_indium/indium_results.csv", "Mole"),
        )

        def base_config():
            return {"device_area": 1.0, "material": [
                [40.0, "InGaN", 0.57, 0.0, 1e16, "p", "b"],
                [60.0, "InGaN", 0.57, 0.0, 2e17, "n", "b"],
            ]}

        for module, run, point_count, filename, parameter in cases:
            with self.subTest(sweep=run.__name__), TemporaryDirectory() as temporary:
                destination = Path(temporary) / filename
                destination.parent.mkdir(parents=True)
                samples = [(self.voltage[:1], self.current_density[:1])]
                samples += [(self.voltage, self.current_density)] * (point_count - 1)
                output = io.StringIO()
                previous_directory = Path.cwd()
                try:
                    os.chdir(temporary)
                    with ExitStack() as stack:
                        stack.enter_context(patch.object(module, "get_base_config", side_effect=base_config))
                        solver = stack.enter_context(patch.object(module.aestimo, "run_aestimo"))
                        stack.enter_context(patch.object(module, "load_current_from_avcurr",
                                                        return_value=(self.voltage, self.current_density)))
                        stack.enter_context(patch.object(module, "apply_parasitic_resistances", side_effect=samples))
                        stack.enter_context(redirect_stdout(output))
                        run()
                finally:
                    os.chdir(previous_directory)

                self.assertEqual(solver.call_count, point_count)
                self.assertEqual(output.getvalue().count("  Failed for "), 1)
                self.assertIn("at least two I-V samples", output.getvalue())
                with destination.open(newline="") as stream:
                    rows = list(csv.reader(stream))
                self.assertEqual(rows[0], [parameter, "Jsc(mA/cm2)", "Voc(V)", "FF(%)", "Pmax"])
                self.assertEqual(len(rows), point_count)  # Header plus successful points.
                for row in rows[1:]:
                    np.testing.assert_allclose([float(value) for value in row[1:]], self.expected)

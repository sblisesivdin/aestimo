"""Regression checks for CodeQL-identified low-risk edge cases."""
import sys
from pathlib import Path
from unittest import TestCase

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aeslibs.func_lib import Ubern, Ubernoulli


class BernoulliSelectorTests(TestCase):
    def test_supported_selectors_keep_existing_values(self):
        values = np.array([-1.0, -0.02, 0.0, 0.02, 1.0])
        pairs = [Ubern(value) for value in values]
        np.testing.assert_array_equal(Ubernoulli(values, 1), [p[0] for p in pairs])
        np.testing.assert_array_equal(Ubernoulli(values, 0), [p[1] for p in pairs])

    def test_invalid_selector_is_reported(self):
        with self.assertRaisesRegex(ValueError, "sg must be 0 or 1"):
            Ubernoulli(np.array([0.0, 0.1]), 2)


class GUIBenchmarkDispatchTests(TestCase):
    def test_benchmarks_still_run_in_order_and_close_gui(self):
        from unittest.mock import Mock, patch
        from contextlib import ExitStack
        from examples import benchmark_gui_speed as benchmark

        app = Mock()
        observed = []
        benchmark_names = (
            "benchmark_project_loading",
            "benchmark_structure_diagram_rendering",
            "benchmark_figure_display",
            "benchmark_log_poller",
            "benchmark_property_cache",
        )
        with patch.object(benchmark, "AestimoGUI", return_value=app):
            with ExitStack() as stack:
                for name in benchmark_names:
                    stack.enter_context(
                        patch.object(
                            benchmark,
                            name,
                            side_effect=lambda *args, _name=name: observed.append(_name),
                        )
                    )
                benchmark.main()
        self.assertEqual(observed, list(benchmark_names))
        app.withdraw.assert_called_once_with()
        app.destroy.assert_called_once_with()


    def test_material_property_cache_retains_all_cold_and_warm_calls(self):
        from unittest.mock import patch
        from examples import benchmark_gui_speed as benchmark

        # The cache must still receive one cold lookup and 10,000 warm lookups.
        with patch.object(benchmark.sd, "_LAYER_PROPERTY_CACHE", {}):
            with patch.object(
                benchmark.sd, "extract_layer_properties", return_value={}
            ) as extract:
                metrics = benchmark.benchmark_property_cache()

        self.assertEqual(extract.call_count, 10001)
        self.assertEqual(set(metrics), {"cold_us", "cached_us"})

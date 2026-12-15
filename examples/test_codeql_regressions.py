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

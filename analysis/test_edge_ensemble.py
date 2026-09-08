import math
import unittest

from edge_ensemble import decomposition, selected, summarize, validate_profile


def profile(cost, concentration):
    return {
        "total_link_demand": cost,
        "peak_to_mean": concentration,
        "peak_expected_utilization": cost * concentration / 100,
    }


class EnsembleAnalysis(unittest.TestCase):
    def test_three_factor_identity(self):
        r = decomposition(profile(15, 2), profile(10, 3), 0.24, 0.30)
        self.assertAlmostEqual(r["capacity_cost_ratio"], 1.5)
        self.assertAlmostEqual(r["concentration_ratio"], 2 / 3)
        self.assertAlmostEqual(r["expected_peak_ratio"], 1)
        self.assertAlmostEqual(r["realization_factor"], 0.8)
        self.assertAlmostEqual(r["actual_peak_ratio"], 0.8)

    def test_geometric_aggregation_preserves_identity_not_product_of_means(self):
        a = decomposition(profile(15, 2), profile(10, 3), 0.24, 0.30)
        b = decomposition(profile(40, 2), profile(10, 4), 0.96, 0.40)
        r = summarize([("a", a), ("a", a), ("b", b), ("c", None)])
        self.assertEqual(r["requested_graphs"], 3)
        self.assertEqual(r["supported_graphs"], 2)
        self.assertAlmostEqual(r["actual_peak_ratio"], 1.6)
        self.assertAlmostEqual(r["geometric_actual_peak_ratio"], math.sqrt(0.8 * 2.4))
        self.assertAlmostEqual(
            r["geometric_actual_peak_ratio"],
            r["geometric_capacity_cost_ratio"]
            * r["geometric_concentration_ratio"]
            * r["geometric_realization_factor"],
        )
        self.assertIsNone(summarize([("a", None)])["expected_peak_ratio"])

    def test_selection_has_no_outcome_filter(self):
        self.assertTrue(selected({"family": "bridged-regular", "degree": 4}))
        self.assertTrue(selected({"family": "regular", "degree": 6}))
        self.assertFalse(selected({"family": "regular", "degree": 4}))
        self.assertFalse(selected({"family": "clos", "degree": 4}))

    def test_bad_overlap_and_load_rejected(self):
        p = {
            "offered_demand": 2,
            "total_link_demand": 2,
            "peak_expected_utilization": 0.2,
            "edges": [
                {
                    "expected_demand": 2,
                    "utilization": 0.2,
                    "pair_utilization_squares": 0.02,
                    "cross_pair_products": 0.01,
                }
            ],
        }
        validate_profile(p, 2)
        p["edges"][0]["cross_pair_products"] = 0.2
        with self.assertRaisesRegex(ValueError, "overlap"):
            validate_profile(p, 2)


if __name__ == "__main__":
    unittest.main()

import copy
import unittest

import controls as c


def row(profile="primary", value=0.8, graph="g"):
    return {
        "graph": graph,
        "shape": "same-shape",
        "state": "intact",
        "routing_seed": "1",
        "workload": 0,
        "profile": profile,
        "stratum": "test",
        "heldout_eligible": False,
        "status": "supported",
        **{k: value for k in c.METRICS},
    }


class ControlsTests(unittest.TestCase):
    def test_summary_is_mean_of_ratios_and_tolerates_float_ties(self):
        result = c.summary([0.5, 1.5, 1 - 1e-12])
        self.assertEqual(result["below_one"], 1)
        self.assertAlmostEqual(result["mean"], 1)
        self.assertIsNone(c.summary([])["mean"])

    def test_duplicate_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            c.validate([row(), row()])

    def test_invalid_ratio_rejected(self):
        for v in [float("nan"), float("inf"), None, 0, -1]:
            with self.subTest(v=v), self.assertRaisesRegex(ValueError, "invalid"):
                c.validate([row(value=v)])

    def test_unsupported_preserved_not_zero(self):
        bad = row(graph="bad") | {
            "status": "unsupported",
            **{k: None for k in c.METRICS},
        }
        c.validate([row(), bad])
        group = c.aggregate([row(), bad], ("profile",))[0]
        self.assertEqual(group["requested_rows"], 2)
        self.assertEqual(group["supported_rows"], 1)
        self.assertEqual(group["hash_ratio"]["mean"], 0.8)

    def test_shape_count_does_not_imply_independent_graphs(self):
        group = c.aggregate([row(), row(graph="g2")], ("profile",))[0]
        self.assertEqual(group["graph_slots"], ["g", "g2"])
        self.assertEqual(group["parent_shapes"], ["same-shape"])
        self.assertEqual(group["heldout_eligible_slots"], [])

    def test_paired_reversal_and_missing_primary(self):
        a, b = row(), row("uniform", 1.2)
        contrast = c.contrasts([a, b])[0]
        self.assertEqual(contrast["primary_win_control_loss"], 1)
        self.assertAlmostEqual(contrast["mean_hash_ratio_change"], 0.4)
        with self.assertRaisesRegex(ValueError, "missing matched"):
            c.contrasts([b])

    def test_group_order_invariance(self):
        rows = [row(), row("uniform", 1.2), row(graph="g2")]
        before = copy.deepcopy(rows)
        self.assertEqual(
            c.aggregate(rows, ("profile",)),
            c.aggregate(list(reversed(rows)), ("profile",)),
        )
        self.assertEqual(rows, before)


if __name__ == "__main__":
    unittest.main()

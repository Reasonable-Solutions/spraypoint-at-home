"""Frozen design, leakage, physical transformations and finite-panel inference."""

import copy
import tempfile
import unittest
from pathlib import Path

import numpy as np

import regime_analysis as analysis
import regime_campaign as campaign
import regime_protocol as p
import regime_statistics as stats
from joint_maximum_campaign import read


def graph():
    return {
        "version": 1,
        "nodes": [{"id": i, "up": True} for i in range(4)],
        "edges": [
            {"id": i, "a": a, "b": b, "capacity": 1000, "cost": 1, "up": True}
            for i, (a, b) in enumerate([(0, 1), (1, 2), (2, 3), (0, 3), (0, 2)])
        ],
    }


class ProtocolTests(unittest.TestCase):
    def test_shared_fib_artifact_is_independent_of_winning_worker_label(self):
        first = [
            {
                "request": 0,
                "record": {
                    "kind": "header",
                    "case_digest": "tuple-a",
                    "forwarding_digest": "same-fib",
                    "edges": [],
                },
            }
        ]
        second = copy.deepcopy(first)
        second[0]["record"]["case_digest"] = "tuple-b"
        a = campaign.measurement_artifact("same-fib", [], [], first)
        b = campaign.measurement_artifact("same-fib", [], [], second)
        self.assertEqual(a, b)
        self.assertEqual(first[0]["record"]["case_digest"], "tuple-a")

    def test_full_grid_budget_and_seed_isolation(self):
        config = read(campaign.DEFAULT)
        p.validate(config)
        budget = 0
        for n in config["sizes"]:
            for d in config["degrees"]:
                if d >= n:
                    continue
                variants = 2 + 2 * (d < n / 2)
                budget += variants * 8 * len(p.parameters(config, d)) * 4 * 4 * 4 * 256
        self.assertEqual(budget, 983040000)
        self.assertIn((2, 2, 1), p.parameters(config, 3))
        self.assertNotIn((1, 1, None), p.parameters(config, 3))
        self.assertNotEqual(
            p.seed(config, "validation", 1), p.seed(config, "discovery", 1)
        )
        self.assertTrue(
            set(p.sampling(config, "discovery")[0]["seeds"]).isdisjoint(
                p.sampling(config, "validation")[0]["seeds"]
            )
        )
        for change in [
            {"sizes": [256, 8]},
            {"degrees": [3, 3]},
            {"routing_seeds": True},
            {"workers": 0},
            {"practical_ratio": 1},
        ]:
            with self.assertRaises(ValueError):
                p.validate(config | change)

    def test_node_failure_preserves_matched_demands_and_design_degree(self):
        g = graph()
        f = p.failures(g, 12)
        c = {
            "graph": g,
            "endpoints": [0, 1, 2, 3],
            "flows": [
                {"src": i, "dst": (i + 1) % 4, "flow_id": i, "demand": i + 1}
                for i in range(4)
            ],
            "params": {"design_degree": 3},
            "demand_scale": {"numerator": 2, "denominator": 5},
        }
        original = copy.deepcopy(c)
        before = p.materialize(c, "node-before", f)
        after = p.materialize(c, "node-after", f)
        self.assertEqual(c, original)
        self.assertEqual(before["flows"], after["flows"])
        self.assertEqual(before["demand_scale"], c["demand_scale"])
        self.assertEqual(after["params"], c["params"])
        target = f["node"]["selected"]
        self.assertNotIn(target, after["endpoints"])
        self.assertFalse(
            any(e["a"] == target or e["b"] == target for e in after["graph"]["edges"])
        )
        self.assertTrue(p.network(after["graph"]).number_of_nodes() == 3)

    def test_atomic_immutable_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "value.json.gz"
            campaign.write(path, {"a": 2**100})
            raw = path.read_bytes()
            campaign.write(path, {"a": 2**100})
            self.assertEqual(raw, path.read_bytes())
            with self.assertRaises(ValueError):
                campaign.write(path, {"a": 2})

    def test_selection_rejects_validation_and_incomplete_tuples(self):
        def row(parameter, ratio, cohort="discovery"):
            return {
                "cohort": cohort,
                "parameter": parameter,
                "state": "intact",
                "ratios": [{"ratios": {"hash": ratio}}],
            }

        rows = [row("a", 0.7), row("b", 0.8)]
        self.assertEqual(stats.select(rows, 1)["selected"], "a")
        self.assertIsNone(stats.select(rows, 2)["selected"])
        with self.assertRaises(ValueError):
            stats.select(rows + [row("c", 0.1, "validation")], 1)
        rows[0]["ratios"] = None
        self.assertEqual(stats.select(rows, 1)["selected"], "b")

    def test_simultaneous_bootstrap_replays_and_keeps_paired_constant_ratios(self):
        b = np.array([[1, 2, 3, 4], [4, 1, 3, 2]], dtype=float)
        a = b * 0.8
        first = stats.simultaneous_upper(a, b, 100, 7)
        self.assertEqual(first, stats.simultaneous_upper(a, b, 100, 7))
        np.testing.assert_allclose(first["upper"], [0.8, 0.8], atol=1e-12)
        with self.assertRaises(ValueError):
            stats.simultaneous_upper(a, b[:1], 100, 7)

    def test_ridge_training_statistics_do_not_depend_on_validation_outcomes(self):
        first = stats.ridge_fit_predict(
            [[1, 2], [2, 4], [3, 6]], [1, 2, 3], [[100, 200]]
        )
        second = stats.ridge_fit_predict(
            [[1, 2], [2, 4], [3, 6]], [1, 2, 3], [[-100, -200]]
        )
        self.assertEqual(first["mean"], second["mean"])
        self.assertEqual(first["coefficients"], second["coefficients"])

    def test_graph_features_relabeling_and_verified_cut_witnesses(self):
        g = graph()
        original = analysis.structural_features(g)
        other = copy.deepcopy(g)
        mapping = {0: 3, 1: 1, 2: 0, 3: 2}
        for e in other["edges"]:
            e["a"], e["b"] = mapping[e["a"]], mapping[e["b"]]
        relabeled = analysis.structural_features(other)
        for field in [
            "mean_degree",
            "density",
            "diameter",
            "mean_distance",
            "edge_connectivity",
            "normalized_laplacian_lambda2",
            "max_edge_betweenness",
            "mean_neighbor_jaccard",
            "mean_residual_components",
        ]:
            self.assertAlmostEqual(original[field], relabeled[field])
        self.assertEqual(original["edge_connectivity"], 2)
        for cut in original["cut_profiles"]:
            s = set(cut["nodes"])
            self.assertEqual(
                cut["cut_edges"],
                sum((e["a"] in s) != (e["b"] in s) for e in g["edges"]),
            )


if __name__ == "__main__":
    unittest.main()

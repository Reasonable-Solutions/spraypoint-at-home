import copy
import tempfile
import unittest
from pathlib import Path

import exemplars as e
from check import check


def row(seed, params, value, routing="spraypoint", status="success"):
    return {
        "graph_id": "g",
        "seed": seed,
        "p": params[0],
        "h": params[1],
        "ell": params[2],
        "routing": routing,
        "status": status,
        "traffic": "permutation",
        "flow_ids": 16,
        "max_utilization": value,
        "mean_delivered_hops": 2,
        "reachable_demand": 10,
        "mean_sampled_paths": 2,
        "mean_permitted_paths": 3,
        "mean_permitted_edge_disjoint": 2,
        "mean_permitted_stretch": 1.5,
        "shortened_fanouts": 0,
        "exhausted_frontiers": 0,
    }


def selection_cell(graph, traffic, value, unsupported=False):
    return {
        "graph_id": graph,
        "params": [2, 2, 1],
        "flow_ids": 16,
        "traffic": traffic,
        "unsupported_seeds": [1] if unsupported else [],
        "baselines": {"spf_ecmp": {"peak_ratio": {"mean": value}}},
    }


class ExemplarsTests(unittest.TestCase):
    def test_checker_rejects_changed_or_unlisted_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            e.write(folder / "data.json", {"value": 1})
            e.write(folder / "manifest.json", {"files": {"data.json": "wrong-digest"}})
            with self.assertRaisesRegex(ValueError, "hash/inventory"):
                check(folder)

    def test_support_and_matched_parameters_use_common_seeds_only(self):
        rows = [
            row(0, e.ANCHOR, 2),
            row(1, e.ANCHOR, None, status="unsupported_construction"),
            row(0, (2, 1, 0), 1),
            row(1, (2, 1, 0), 10),
        ]
        for seed in [0, 1]:
            for baseline in e.BASELINES:
                rows.append(
                    row(seed, (1, 1, 0), 2 if baseline == "spf_ecmp" else 4, baseline)
                )
        lookup = {e.surface.key(r): r for r in rows}
        values = e.cells(rows, lookup, [0, 1])
        candidate = next(c for c in values if c["params"] == [2, 1, 0])
        anchor = next(c for c in values if c["params"] == list(e.ANCHOR))
        self.assertEqual(candidate["matched_anchor_peak_ratio"]["mean"], 0.5)
        self.assertEqual(candidate["matched_anchor_peak_ratio"]["count"], 1)
        self.assertEqual(candidate["baselines"]["spf_ecmp"]["peak_ratio"]["mean"], 2.75)
        self.assertEqual(
            candidate["baselines"]["spf_single"]["peak_ratio"]["mean"], 1.375
        )
        self.assertEqual(anchor["unsupported_seeds"], [1])
        self.assertEqual(anchor["requested_seeds"], [0, 1])
        self.assertEqual(anchor["baselines"]["spf_ecmp"]["peak_ratio"]["count"], 1)

    def test_missing_or_duplicate_seed_is_not_a_win(self):
        value = row(0, e.ANCHOR, 1)
        for rows in [[value], [value, value]]:
            with self.assertRaisesRegex(ValueError, "missing or duplicate"):
                e.cells(rows, {}, [0, 1])

    def test_unsupported_performance_remains_null(self):
        values = e.cells(
            [row(0, e.ANCHOR, None, status="unsupported_construction")], {}, [0]
        )
        self.assertIsNone(values[0]["baselines"]["spf_ecmp"]["peak_ratio"]["mean"])
        self.assertEqual(values[0]["supported_seeds"], [])

    def test_selection_is_order_independent_and_excludes_partial_support(self):
        graphs = {
            "two": {"n": 2, "m": 1},
            "a": {"n": 8, "m": 16},
            "b": {"n": 8, "m": 28},
            "incomplete": {"n": 8, "m": 12},
        }
        values = []
        for graph in ["a", "b", "incomplete"]:
            for traffic in e.surface.TRAFFIC:
                ratio = (
                    (0.5 if traffic == "permutation" else 2)
                    if graph != "incomplete"
                    else 0.1
                )
                values.append(
                    selection_cell(graph, traffic, ratio, graph == "incomplete")
                )
        chosen, count = e.select(values, graphs)
        reversed_chosen, _ = e.select(list(reversed(values)), graphs)
        self.assertEqual(chosen, reversed_chosen)
        self.assertEqual(count, 2)
        for role in [
            "permutation_winner",
            "all_pairs_loser",
            "traffic_reversal",
            "degree_capped_permutation_winner",
            "eight_node_low_link_winner",
        ]:
            self.assertEqual(chosen[role]["graph_id"], "a")
        self.assertEqual(chosen["two_router_reference"]["graph_id"], "two")

    def test_no_reversal_is_reported_explicitly(self):
        graphs = {"two": {"n": 2, "m": 1}, "a": {"n": 8, "m": 16}}
        values = [selection_cell("a", t, 1) for t in e.surface.TRAFFIC]
        before = copy.deepcopy(values)
        chosen, _ = e.select(values, graphs)
        self.assertIsNone(chosen["traffic_reversal"]["graph_id"])
        self.assertEqual(chosen["traffic_reversal"]["candidates"], 0)
        self.assertEqual(values, before)

    def test_degree_cap_does_not_imply_sparse_density(self):
        graphs = {
            "two": {"n": 2, "m": 1},
            "k5": {"n": 5, "m": 10},
            "eight": {"n": 8, "m": 16},
        }
        values = [
            selection_cell(g, t, 0.5 if g == "k5" else 0.8)
            for g in ["k5", "eight"]
            for t in e.surface.TRAFFIC
        ]
        chosen, _ = e.select(values, graphs)
        self.assertEqual(chosen["degree_capped_permutation_winner"]["graph_id"], "k5")
        self.assertEqual(chosen["eight_node_low_link_winner"]["graph_id"], "eight")

    def test_bad_baseline_demand_is_rejected(self):
        r = row(0, e.ANCHOR, 1)
        lookup = {
            e.surface.baseline_key(r, b): row(0, (1, 1, 0), 2, b)
            | {"reachable_demand": 9}
            for b in e.BASELINES
        }
        with self.assertRaisesRegex(ValueError, "demand mismatch"):
            e.cells([r], lookup, [0])


if __name__ == "__main__":
    unittest.main()

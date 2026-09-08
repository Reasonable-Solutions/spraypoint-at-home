"""Failure/matching/accounting regressions independent of the Rust calculator."""

import copy
import unittest
from fractions import Fraction

import failure_transfer as study
from test_allocation_bound import graph


def case(g):
    return {
        "graph": g,
        "failures": [],
        "endpoints": [n["id"] for n in g["nodes"]],
        "flows": [
            {"src": 0, "dst": 2, "demand": 7, "flow_id": 91},
            {"src": 1, "dst": 2, "demand": 2, "flow_id": 92},
        ],
        "demand_scale": {"numerator": 3, "denominator": 11},
        "params": {"p": 2, "h": 2, "levels": 1, "design_degree": 2},
        "routing_seed": 42,
    }


class FailureTransferTests(unittest.TestCase):
    def setUp(self):
        self.g = graph(4, [(0, 1, 10), (1, 2, 10), (2, 3, 10), (0, 3, 10)])

    def test_edge_identity_and_source_immutability(self):
        c = case(self.g)
        saved = copy.deepcopy(c)
        before, after = study.matched(c, {"kind": "edge", "id": 1})
        self.assertEqual(c, saved)
        self.assertEqual(before, c)
        self.assertEqual([e["id"] for e in after["graph"]["edges"]], [0, 2, 3])
        self.assertEqual(after["flows"], before["flows"])
        self.assertTrue(study.physical(after)["connected"])

    def test_node_matching_no_renormalization(self):
        c = case(self.g)
        before, after = study.matched(c, {"kind": "node", "id": 1})
        self.assertEqual(before["flows"], [c["flows"][0]])
        self.assertEqual(after["flows"], before["flows"])
        self.assertEqual(before["endpoints"], [0, 2, 3])
        self.assertEqual(after["endpoints"], before["endpoints"])
        self.assertEqual([n["id"] for n in after["graph"]["nodes"]], [0, 2, 3])
        self.assertEqual(len(before["graph"]["nodes"]), 4)
        for k in ["params", "routing_seed", "demand_scale"]:
            self.assertEqual(before[k], c[k])
            self.assertEqual(after[k], c[k])

    def test_disconnection_is_not_routing_failure(self):
        c = case(graph(3, [(0, 1, 10), (1, 2, 10)]))
        _, after = study.matched(c, {"kind": "edge", "id": 0})
        p = study.physical(after)
        self.assertFalse(p["connected"])
        self.assertEqual(p["components"], [[0], [1, 2]])
        self.assertEqual(p["unreachable_raw"], 7)
        self.assertEqual(p["offered_raw"], 9)
        self.assertEqual(p["unreachable_flow_ids"], [91])
        self.assertIsNone(p["diameter"])
        self.assertEqual(p["edge_connectivity"], 0)
        self.assertEqual(p["reachable_demand_mean_shortest_hops"], 1)

    def test_predeclared_failure_selection_and_ties(self):
        self.assertEqual(
            study.select_failures(self.g),
            [
                {"kind": "edge", "id": 0},
                {"kind": "node", "id": 0},
            ],
        )
        line = graph(4, [(0, 1, 10), (1, 2, 10), (2, 3, 10)])
        self.assertEqual(
            study.select_failures(line),
            [
                {"kind": "edge", "id": 1},
                {"kind": "node", "id": 1},
            ],
        )

    def test_invalid_targets_and_duplicate_physical_ids(self):
        for f in [
            {"kind": "edge", "id": 999},
            {"kind": "node", "id": 999},
            {"kind": "other", "id": 0},
        ]:
            with self.assertRaises(ValueError):
                study.matched(case(self.g), f)
        g = copy.deepcopy(self.g)
        g["edges"][1]["id"] = g["edges"][0]["id"]
        with self.assertRaises(ValueError):
            study.network(g)

    def test_cost_concentration_accounts_for_changed_edge_count(self):
        def profile(loads):
            total, peak = sum(loads), max(loads)
            return {
                "capacity_cost": total,
                "peak_share": peak / total,
                "expected_peak": peak,
                "peak_to_mean": peak * len(loads) / total,
                "directions": len(loads),
                "modes": {"hash": {"mean_peak": peak * 1.2}},
            }

        r = study.ratios(profile([2, 1]), profile([1, 1, 1, 1]))
        self.assertEqual(r["expected_peak"], 2)
        self.assertAlmostEqual(r["capacity_cost"] * r["peak_share"], 2)
        self.assertAlmostEqual(
            r["capacity_cost"] * r["peak_to_mean"] * r["direction_count_factor"], 2
        )
        self.assertNotAlmostEqual(r["capacity_cost"] * r["peak_to_mean"], 2)

    def test_expected_and_realized_are_distinct_capacity_weighted(self):
        h = {
            "edges": [{"mean": 0.2, "capacity": 10}, {"mean": 0.1, "capacity": 20}],
            "demand_scale": {"numerator": 1, "denominator": 2},
            "offered_raw": 4,
        }
        samples = [{"mode": m, "loads": [8, 0]} for m in ["hash", "independent"]]
        p = study.profile(h, samples)
        self.assertAlmostEqual(p["capacity_cost"], 0.3)
        self.assertAlmostEqual(p["expected_peak"], 0.2)
        self.assertAlmostEqual(p["modes"]["hash"]["mean_peak"], 0.4)
        self.assertEqual(p["expected_mean_hops"], 2)
        self.assertEqual(Fraction(**h["demand_scale"]), Fraction(1, 2))


if __name__ == "__main__":
    unittest.main()

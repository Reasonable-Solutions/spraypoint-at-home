"""Seed crossing preserves inputs and does not inflate graph/support counts."""

import copy
import unittest

import failure_routing_seeds as seeds
from test_failure_replication import row


def seeded(label, seed, value=0.8, status="supported"):
    r = row(label, hash_after=value)
    r["routing_seed"] = seed
    for state in ["before", "after"]:
        r[state]["header"] = {
            "forwarding_digest": f"{label}-{seed}-{state}",
            "error": None,
        }
    if status != "supported":
        r["after"] = {
            "status": status,
            "header": {"forwarding_digest": None, "error": {"kind": "unsupported"}},
        }
    return r


class RoutingSeedTests(unittest.TestCase):
    def test_protocol_anchor_duplicates_and_budget(self):
        config = seeds.read(seeds.DEFAULT)
        seeds.validate_config(config, 620001)
        self.assertEqual(256 * (len(config["routing_seeds"]) - 1) * 2 * 256, 393216)
        for bad in [
            [1, 2],
            [620001, 620001],
            [620001, -1],
            [620001, True],
            [620001, 2**64],
        ]:
            with self.assertRaises(ValueError):
                seeds.validate_config({"version": 1, "routing_seeds": bad}, 620001)

    def test_only_routing_seed_changes_and_source_is_immutable(self):
        c = {
            "routing": "spraypoint",
            "routing_seed": 42,
            "flows": [{"flow_id": 1}],
            "graph": {"nodes": [0, 1]},
            "params": {"p": 2},
            "demand_scale": {"numerator": 1, "denominator": 9},
        }
        original = copy.deepcopy(c)
        result = seeds.reseed(c, 71)
        self.assertEqual(c, original)
        self.assertEqual(result, c | {"routing_seed": 71})
        result["flows"][0]["flow_id"] = 99
        self.assertEqual(c, original)
        with self.assertRaises(ValueError):
            seeds.reseed(c | {"routing": "spf_ecmp"}, 71)

    def test_seed_variation_and_all_seed_robust_wins(self):
        rs = {"a": seeded("g", 1, 0.8), "b": seeded("g", 2, 1.2)}
        s = seeds.summarize(rs, [1, 2])
        c = s["cells"][0]["after"]
        self.assertFalse(c["hash_robust_win"])
        self.assertTrue(c["hash_mixed_outcomes"])
        self.assertEqual(c["hash_wins"], 1)
        self.assertAlmostEqual(c["moments"]["hash_ratio"]["population_sd"], 0.2)
        self.assertEqual(s["unique_constructions"], {"supported": 4})

    def test_missing_or_duplicate_seed_is_fatal(self):
        a = seeded("g", 1)
        for rs in [{"a": a}, {"a": a, "b": copy.deepcopy(a)}]:
            with self.assertRaises(ValueError):
                seeds.summarize(rs, [1, 2])

    def test_unsupported_is_not_a_robust_win_and_not_imputed_zero(self):
        s = seeds.summarize(
            {
                "a": seeded("g", 1),
                "b": seeded("g", 2, status="construction_unsupported"),
            },
            [1, 2],
        )
        c = s["cells"][0]["after"]
        self.assertEqual(c["supported_seeds"], 1)
        self.assertFalse(c["hash_robust_win"])
        self.assertEqual(c["moments"]["hash_ratio"]["mean"], 0.8)
        self.assertEqual(s["strata"][0]["after"]["complete_graphs"], 0)
        self.assertEqual(s["strata"][0]["after"]["requested_graph_seed_cells"], 2)

    def test_traffic_rows_do_not_multiply_construction_trials(self):
        a, b = seeded("g", 1), seeded("g", 2)
        c, d = copy.deepcopy(a), copy.deepcopy(b)
        c["size"] = d["size"] = "elephant80"
        s = seeds.summarize({"a": a, "b": b, "c": c, "d": d}, [1, 2])
        self.assertEqual(len(s["cells"]), 2)
        self.assertEqual(s["unique_constructions"], {"supported": 4})
        c["after"]["header"]["forwarding_digest"] = "inconsistent"
        with self.assertRaises(ValueError):
            seeds.summarize({"a": a, "b": b, "c": c, "d": d}, [1, 2])

    def test_equal_graph_weighting_and_explicit_support_denominators(self):
        rs = {
            f"{g}-{seed}": seeded(g, seed, value)
            for g, value in [("a", 0.5), ("b", 1.5)]
            for seed in [1, 2]
        }
        s = seeds.summarize(rs, [1, 2])["strata"][0]
        self.assertEqual(s["graphs"], 2)
        self.assertEqual(s["after"]["hash_robust_win_graphs"], 1)
        self.assertEqual(
            s["after"]["complete_graph_mean_of_seed_means"]["hash_ratio"]["mean"], 1
        )

    def test_reference_and_actual_hash_are_not_merged(self):
        a, b = seeded("g", 1, 1.1), seeded("g", 2, 1.2)
        for r in [a, b]:
            r["after"]["relative_to_ecmp"]["realized_mean_peak"]["independent"] = 0.9
        c = seeds.summarize({"a": a, "b": b}, [1, 2])["cells"][0]["after"]
        self.assertFalse(c["hash_robust_win"])
        self.assertTrue(c["reference_robust_win"])


if __name__ == "__main__":
    unittest.main()

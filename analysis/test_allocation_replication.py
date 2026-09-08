import copy
import unittest

from allocation_replication import balanced, compare, expected_keys, validate


def observation(route="spraypoint", h=1):
    return {
        "treatment": {
            "routing": route,
            "h": h,
            "routing_seed": 42,
            "traffic": "all-pairs",
            "traffic_seed": 909,
            "flow_seed": 271828,
            "flow_ids": 1,
        },
        "graph_digest": "g",
        "matrix_digest": "matrix",
        "forwarding_digest": f"{route}-{h}",
        "error": None,
        "metrics": {
            "max_utilization": {"numerator": 1, "denominator": 2},
            "offered_demand": {"numerator": 3, "denominator": 1},
            "delivered_demand": {"numerator": 3, "denominator": 1},
            "mean_hops": 2,
            "mean_sampled_paths": 1,
            "mean_permitted_paths": 2,
        },
    }


class AllocationAnalysis(unittest.TestCase):
    def test_schedule_has_independent_axes_without_all_pairs_pseudoreplication(self):
        req = {
            "routing_seeds": [0, 1, 42, 72555],
            "traffic_seeds": [909, 910, 911, 912],
            "flow_seeds": [271828, 271829, 271830, 271831],
            "flow_counts": [1, 16],
        }
        keys = expected_keys(req)
        self.assertEqual(len(keys), 1152)
        self.assertEqual({k[4] for k in keys if k[3] == "all-pairs"}, {909})
        self.assertEqual(len({(k[4], k[5]) for k in keys if k[3] == "hub"}), 16)

    def test_comparison_pairs_matrix_and_demand(self):
        a = observation()
        b = observation(h=2)
        b["metrics"]["max_utilization"]["numerator"] = 2
        self.assertEqual(
            compare(a, b, observation("spf_ecmp"), observation("spf_single"))[
                "load_ratio"
            ],
            2,
        )
        b["matrix_digest"] = "different"
        with self.assertRaisesRegex(ValueError, "unpaired matrices"):
            compare(a, b, a, a)
        b = copy.deepcopy(a)
        b["metrics"]["offered_demand"]["numerator"] = 99
        with self.assertRaisesRegex(ValueError, "unpaired offered demand"):
            compare(a, b, a, a)

    def test_graph_weighting_and_unsupported(self):
        metrics = compare(observation(), observation(), observation(), observation())
        bigger = {k: v * 3 for k, v in metrics.items()}
        result = balanced([("a", metrics), ("a", metrics), ("a", None), ("b", bigger)])
        self.assertEqual(result["load_ratio"], 2)
        self.assertEqual(result["requested_pairs"], 4)
        self.assertEqual(result["supported_pairs"], 3)
        self.assertIsNone(balanced([("a", None)])["load_ratio"])

    def test_incomplete_or_duplicate_data_rejected(self):
        req = {
            "graph": {"nodes": [0, 1, 2]},
            "routing_seeds": [42],
            "traffic_seeds": [909],
            "flow_seeds": [271828],
            "flow_counts": [1],
        }
        with self.assertRaisesRegex(ValueError, "coverage mismatch"):
            validate([observation()], req, "g")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate([observation(), observation()], req, "g")


if __name__ == "__main__":
    unittest.main()

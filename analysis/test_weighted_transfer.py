import unittest

from weighted_transfer import balanced, expected_keys, specs


class WeightedTransfer(unittest.TestCase):
    def test_scope_and_schedule(self):
        self.assertEqual(len(specs()), 8)
        self.assertEqual(
            {s["family"] for s in specs()},
            {"grid", "clos", "bridged-regular", "connected-random"},
        )
        r = {
            "allocation": {
                "routing_seeds": [42, 72555],
                "traffic_seeds": [909, 910],
                "flow_seeds": [1, 2, 3, 4],
                "flow_counts": [1, 4, 16],
            },
            "size_seeds": [12345, 67890],
        }
        keys = expected_keys(r)
        self.assertEqual(len(keys), 864)
        self.assertFalse(any(k[3] == "hub" for k in keys))
        self.assertEqual(sum(k[7] == "elephant80" for k in keys), 576)

    def test_conditional_graph_balance(self):
        r = balanced([("a", 1), ("a", 1), ("b", 3), ("c", None)])
        self.assertEqual(r, {"requested_pairs": 4, "supported_pairs": 3, "mean": 2})
        self.assertIsNone(balanced([("c", None)])["mean"])


if __name__ == "__main__":
    unittest.main()

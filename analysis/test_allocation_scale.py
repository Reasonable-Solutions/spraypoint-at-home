import unittest

from allocation_scale import specs, summarize_graphs


class ScaleStudy(unittest.TestCase):
    def test_predeclared_selection_is_balanced_and_exact_size(self):
        selected = specs()
        self.assertEqual(len(selected), 24)
        for n in [16, 32, 64]:
            group = [s for s in selected if s["n"] == n]
            self.assertEqual(len(group), 8)
            self.assertEqual(sum(s["family"] == "regular" for s in group), 4)
            for s in group:
                actual = s["generator_n"]
                if s["family"] == "clos":
                    actual += s["degree"]
                elif s["family"] == "grid":
                    actual *= s["degree"]
                self.assertEqual(actual, n)

    def test_unsupported_kept_in_denominator_and_graphs_weighted_equally(self):
        names = [
            "load_ratio",
            "hop_ratio",
            "sampled_paths_ratio",
            "ecmp_h1",
            "ecmp_h2",
            "spf_single_h1",
            "spf_single_h2",
        ]

        def record(value, count):
            return {
                "supported_graphs": int(value is not None),
                "requested_pairs": 4,
                "supported_pairs": count,
                **dict.fromkeys(names, value),
            }

        result = summarize_graphs([record(1, 1), record(3, 4), record(None, 0)])
        self.assertEqual(result["requested_graphs"], 3)
        self.assertEqual(result["supported_graphs"], 2)
        self.assertEqual(result["supported_pairs"], 5)
        self.assertEqual(result["load_ratio"], 2)
        self.assertIsNone(summarize_graphs([record(None, 0)])["load_ratio"])


if __name__ == "__main__":
    unittest.main()

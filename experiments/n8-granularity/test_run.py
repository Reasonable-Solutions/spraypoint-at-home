import copy
import unittest

import run as r


def cases():
    result = []
    for skew, count, _ in r.treatments():
        flows = [
            {
                "src": src,
                "dst": (src + 1) % 8,
                "flow_id": src * count + i,
                "demand": 28 if skew == "pair80" and src == 0 else 1,
            }
            for src in range(8)
            for i in range(count)
        ]
        scale = r.Fraction(8, sum(f["demand"] for f in flows))
        result.append(
            {
                "graph": {},
                "endpoints": list(range(8)),
                "flows": flows,
                "demand_scale": {
                    "numerator": scale.numerator,
                    "denominator": scale.denominator,
                },
            }
        )
    return result


class GranularityTests(unittest.TestCase):
    def test_complete_balanced_factorial(self):
        panel = cases()
        r.validate_demands(panel)
        self.assertEqual(len(panel), 32)
        self.assertEqual(len(set(r.treatments())), 32)

    def test_flow_count_preserves_pair_demand(self):
        panel = cases()
        for start in [0, 16]:
            self.assertEqual(
                r.pair_demands(panel[start]), r.pair_demands(panel[start + 12])
            )

    def test_missing_treatment_rejected(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            r.validate_demands(cases()[:-1])

    def test_mapping_change_rejected(self):
        panel = cases()
        for f in panel[-1]["flows"]:
            f["dst"] = (f["src"] + 2) % 8
        with self.assertRaisesRegex(ValueError, "changed pair demand"):
            r.validate_demands(panel)

    def test_duplicate_ids_rejected(self):
        panel = cases()
        panel[0]["flows"][0]["flow_id"] = 1
        with self.assertRaisesRegex(ValueError, "IDs"):
            r.validate_demands(panel)

    def test_topology_change_rejected(self):
        panel = cases()
        panel[-1]["graph"] = {"changed": True}
        with self.assertRaisesRegex(ValueError, "topology"):
            r.validate_demands(panel)

    def test_validator_does_not_modify_inputs(self):
        panel = cases()
        original = copy.deepcopy(panel)
        r.validate_demands(panel)
        self.assertEqual(original, panel)

    def test_summary_is_cell_mean_not_pooling(self):
        self.assertEqual(r.summarize([0.5, 1.5])["mean"], 1)
        self.assertEqual(r.summarize([0.5, 1.5])["wins"], 1)


if __name__ == "__main__":
    unittest.main()

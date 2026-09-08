import copy
import json
import unittest
from pathlib import Path

from witnesses import relabel, summarize


class WitnessTools(unittest.TestCase):
    def test_relabeling_is_reproducible_and_preserves_edge_identities(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "docs/sweeps/small-v1/witnesses/low-case.json"
        )
        case = json.loads(path.read_text())
        original = copy.deepcopy(case)
        for index in range(16):
            renamed, pairs = relabel(case, index)
            self.assertEqual((renamed, pairs), relabel(case, index))
            inverse = {new: old for old, new in pairs}
            self.assertEqual(len(inverse), len(case["graph"]["nodes"]))
            for before, after in zip(
                case["graph"]["edges"], renamed["graph"]["edges"], strict=True
            ):
                self.assertEqual(
                    {before["a"], before["b"]},
                    {inverse[after["a"]], inverse[after["b"]]},
                )
                self.assertEqual(
                    {k: v for k, v in before.items() if k not in ("a", "b")},
                    {k: v for k, v in after.items() if k not in ("a", "b")},
                )
        self.assertEqual(case, original)

    def test_summary_retains_empty_support_cells(self):
        witness = {
            "graph_id": "test",
            "original": [],
            "extended_summary": {"unsupported": 1},
            "extended": [{"seed": 0, "supported": False}],
            "relabelings": [],
            "surface": [{"p": 1, "h": 1, "levels": 1, "seed": 0, "supported": False}],
        }
        summary = summarize({"witnesses": {"low": witness}})["witnesses"]["low"]
        self.assertEqual(summary["surface"][0]["requested_seeds"], [0])
        self.assertEqual(summary["surface"][0]["supported_seeds"], [])


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import finalize

o = finalize.o


class FinalizeTests(unittest.TestCase):
    def exercise(self, match):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out, evidence = root / "campaign", root / "evidence"
            candidate = {
                "version": 1,
                "strata": {"g": {"selected": "p1"}},
                "discovery_jobs_digest": "same",
            }
            o.write(out / "plan.json", {})
            o.write(evidence / "selection.json", candidate)
            o.write(
                evidence / "pending-comparison.json",
                {
                    "sources": {},
                    "plan_sha256": o.base.sha(out / "plan.json"),
                    "candidate_sha256": o.base.sha(evidence / "selection.json"),
                    "selection_digest": o.protocol.digest(candidate),
                },
            )
            with (
                patch.object(finalize.runner.selector, "identity", return_value={}),
                patch.object(o, "frozen"),
            ):
                self.assertFalse(finalize.finish(out, evidence))
                self.assertFalse((evidence / "report.json").exists())
                reference = (
                    candidate
                    if match
                    else candidate | {"strata": {"g": {"selected": "p2"}}}
                )
                o.write(out / "selection.json", reference)
                if match:
                    self.assertTrue(finalize.finish(out, evidence))
                    self.assertTrue(finalize.finish(out, evidence))
                    self.assertTrue(o.read(evidence / "report.json")["reference_equal"])
                else:
                    with self.assertRaisesRegex(ValueError, "outputs differ"):
                        finalize.finish(out, evidence)
                    self.assertFalse((evidence / "report.json").exists())
                    self.assertIn(
                        "g", o.read(evidence / "comparison-mismatch.json")["strata"]
                    )

    def test_missing_then_matching_reference_without_recalculation(self):
        self.exercise(True)

    def test_mismatch_preserves_results_and_writes_diff(self):
        self.exercise(False)


if __name__ == "__main__":
    unittest.main()

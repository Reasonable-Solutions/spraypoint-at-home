import argparse
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import features
import resume
from test_features import path_graph

campaign = features.campaign
analysis = features.analysis


class ResumeTests(unittest.TestCase):
    def test_original_verifier_accepts_normalized_replay_and_writes_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            graph = path_graph(11)
            digest = campaign.protocol.digest(graph)
            campaign.write(
                out / "constructions/example.json.gz",
                {
                    "case": {"graph": graph},
                    "summary": {"calculation": {"Err": {}}, "strict": {"Err": {}}},
                },
            )
            # Store the original representation, not the amended one.
            campaign.write(
                out / "scores/example.json.gz",
                {
                    "graph_digest": digest,
                    "features": features.original_features(graph),
                },
            )
            before = campaign.base.sha(out / "scores/example.json.gz")
            with patch.object(
                analysis, "analyze", return_value={"counts": {}}
            ) as replay:
                with patch.object(
                    analysis, "structural_features", features.structural_features
                ):
                    analysis.verify(argparse.Namespace(directory=out))
                replay.assert_called_once()
                self.assertTrue(replay.call_args.args[1])
            self.assertEqual(before, campaign.base.sha(out / "scores/example.json.gz"))
            manifest = campaign.read(out / "verification.json.gz")
            self.assertEqual(manifest["report_replay"], "identical")
            self.assertEqual(manifest["artifacts"]["scores/example.json.gz"], before)

    def test_audit_inventory_and_plan_are_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            campaign.write(out / "plan.json", {"version": 1})
            campaign.write(out / "scores/example.json.gz", {"value": 1})
            audit = {
                "exact_after_histogram_key_normalization": True,
                "plan_sha256": campaign.base.sha(out / "plan.json"),
                "sources": {"features.py": campaign.base.sha(Path(features.__file__))},
                "scores": {
                    "example.json.gz": campaign.base.sha(out / "scores/example.json.gz")
                },
            }
            campaign.write(out / "audit.json", audit)
            self.assertEqual(resume.check_audit(out, out / "audit.json"), audit)
            campaign.write(out / "scores/unexpected.json.gz", {"value": 2})
            with self.assertRaisesRegex(ValueError, "inventory changed"):
                resume.check_audit(out, out / "audit.json")
            campaign.write(out / "wrong-audit.json", audit | {"plan_sha256": "wrong"})
            with self.assertRaisesRegex(ValueError, "different plan"):
                resume.check_audit(out, out / "wrong-audit.json")
            campaign.write(
                out / "wrong-source.json", audit | {"sources": {"features.py": "wrong"}}
            )
            with self.assertRaisesRegex(ValueError, "source changed"):
                resume.check_audit(out, out / "wrong-source.json")


if __name__ == "__main__":
    unittest.main()

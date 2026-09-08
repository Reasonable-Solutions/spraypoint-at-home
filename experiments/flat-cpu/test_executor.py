"""The amendment dispatches only realizations and fails closed on identity changes."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import campaign as adapter


class ExecutorTests(unittest.TestCase):
    def test_dispatch_provenance_and_tamper_guard(self):
        original = adapter.campaign.invoke
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            folder = out / "executors/flat-cpu-v1"
            folder.mkdir(parents=True)
            (out / "bin").mkdir()
            (out / "jobs").mkdir()
            binary = folder / "spraypoint-flat-cpu"
            binary.write_bytes(b"flat")
            oracle = out / "bin/spraypoint-experiments"
            oracle.write_bytes(b"original")
            (out / "plan.json").write_bytes(b"{}")
            receipt = {
                "sources": {"test": "source"},
                "binary_sha256": adapter.sha(binary),
                "oracle_sha256": adapter.sha(oracle),
                "plan_sha256": adapter.sha(out / "plan.json"),
                "validation": [{"archive_equal": True}],
            }
            adapter.campaign.write(folder / "activation.json", receipt)
            try:
                with (
                    patch.object(adapter, "sources", return_value=receipt["sources"]),
                    patch.object(adapter.campaign, "frozen"),
                    patch.object(
                        adapter.campaign, "invoke", return_value=[{"exact": 2**100}]
                    ) as call,
                ):
                    adapter.install(out)
                    adapter.campaign.invoke(oracle, "construction-summary", {})
                    self.assertEqual(call.call_args.args[0], oracle)
                    result = adapter.campaign.invoke(
                        oracle, "realization-batch", {"batch": 1}, lines=True
                    )
                    self.assertEqual(call.call_args.args[0], binary)
                    self.assertEqual(result, [{"exact": 2**100}])
                    self.assertEqual(
                        len(list((folder / "batches").glob("*.json.gz"))), 1
                    )
                    # Identical repeated batches leave the same immutable receipt.
                    adapter.campaign.invoke(
                        oracle, "realization-batch", {"batch": 1}, lines=True
                    )
                    binary.write_bytes(b"changed")
                    with self.assertRaisesRegex(ValueError, "executor binary changed"):
                        adapter.campaign.invoke(
                            oracle, "realization-batch", {"batch": 1}, lines=True
                        )
                    with self.assertRaisesRegex(
                        ValueError, "activation identity changed"
                    ):
                        adapter.install(out)
            finally:
                adapter.campaign.invoke = original


if __name__ == "__main__":
    unittest.main()

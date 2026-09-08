import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import handoff
import runner


class HandoffTests(unittest.TestCase):
    def test_full_proof_rejects_unverified_or_different_selection(self):
        out = Path("/example/campaign")
        evidence = Path("/example/evidence")
        for report, chosen in [
            ({"reference_equal": False}, {"selection": 1}),
            ({"reference_equal": True}, {"selection": 2}),
        ]:
            with (
                patch.object(runner.original, "frozen", return_value=({}, {})),
                patch.object(
                    runner.original,
                    "read",
                    side_effect=[report, {"selection": 1}, chosen],
                ),
                self.assertRaisesRegex(ValueError, "equivalence/identity gate failed"),
            ):
                runner.proof(out, evidence)

    def exercise(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            evidence = folder / "evidence"
            evidence.mkdir()
            if mode not in ["waiting", "waiting_reference", "user_stopped"]:
                runner.original.write(evidence / "report.json", {})
            if mode == "waiting_reference":
                runner.original.write(evidence / "pending-comparison.json", {})
            arm = {
                "campaign": str(folder / "campaign"),
                "evidence": str(evidence),
                "sources": runner.sources(),
                "original_invocation": "old",
                "check_invocation": "check",
            }
            runner.original.write(folder / "arm.json", arm)
            calls = 0

            def state(unit):
                nonlocal calls
                if unit == handoff.CHECK:
                    return {"ActiveState": "active", "InvocationID": "check"}
                calls += 1
                if mode == "user_stopped" or calls >= 4:
                    return {"ActiveState": "inactive", "InvocationID": "old"}
                return {
                    "ActiveState": "active",
                    "InvocationID": "new" if mode == "replaced" else "old",
                }

            with (
                patch.object(handoff, "state", side_effect=state),
                patch.object(
                    runner,
                    "proof",
                    side_effect=ValueError("mismatch") if mode == "mismatch" else None,
                    return_value={"verified": True},
                ),
                patch.object(handoff, "terminal") as terminal,
                patch.object(handoff.finalize, "finish", return_value=False),
                patch.object(handoff.subprocess, "run") as command,
                patch.object(
                    handoff,
                    "launch",
                    return_value=subprocess.CompletedProcess([], 0, "ok", ""),
                ) as launch,
            ):
                handoff.attempt(folder)
                if mode == "ready":
                    command.assert_called_once_with(
                        ["systemctl", "--user", "stop", handoff.UNIT], check=True
                    )
                    launch.assert_called_once()
                    terminal.assert_not_called()
                    self.assertTrue((folder / "launched.json").exists())
                else:
                    command.assert_not_called()
                    launch.assert_not_called()
                    if mode in ["waiting", "waiting_reference"]:
                        terminal.assert_not_called()
                    else:
                        self.assertEqual(
                            terminal.call_args.args[1],
                            "blocked" if mode == "mismatch" else "cancelled",
                        )

    def test_wait_does_not_touch_campaign(self):
        self.exercise("waiting")
        self.exercise("waiting_reference")

    def test_stop_or_replacement_cancels(self):
        self.exercise("user_stopped")
        self.exercise("replaced")

    def test_mismatch_never_stops_original(self):
        self.exercise("mismatch")

    def test_verified_handoff_stops_then_launches(self):
        self.exercise("ready")

    def test_cached_result_must_still_equal_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            config, catalog, reference = {"config": 1}, {"catalog": 1}, {"selection": 1}
            activation = {
                "evidence": str(out),
                "sources": runner.sources(),
                "config_digest": runner.original.protocol.digest(config),
                "catalog_digest": runner.original.protocol.digest(catalog),
                "namespace": "test",
            }
            runner.original.write(
                out / "executors/cached-selection-v1/activation.json", activation
            )
            runner.original.write(out / "selection.json", reference)
            old = runner.original.selection
            try:
                with (
                    patch.object(runner, "proof", return_value=activation),
                    patch.object(runner.flat, "install"),
                    patch.object(runner.original, "frozen"),
                    patch.object(
                        runner.selector,
                        "select",
                        return_value=(reference, {"counts": {}}),
                    ) as select,
                ):
                    runner.install(out)
                    self.assertEqual(
                        runner.original.selection(out, config, catalog), reference
                    )
                    select.return_value = ({"selection": 2}, {"counts": {}})
                    with self.assertRaisesRegex(ValueError, "changed from verified"):
                        runner.original.selection(out, config, catalog)
                    with self.assertRaisesRegex(ValueError, "unexpected cached"):
                        runner.original.selection(out, {}, catalog)
            finally:
                runner.original.selection = old


if __name__ == "__main__":
    unittest.main()

"""One-shot guarded handoff, polled by a transient systemd timer (no busy wait)."""

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import finalize
import runner

UNIT = "spraypoint-regime-v1.service"
CHECK = "spraypoint-selection-check-v1.service"
TIMER = "spraypoint-cached-handoff-v1.timer"
ROOT = runner.ROOT
o = runner.original


def state(unit):
    raw = subprocess.check_output(
        [
            "systemctl",
            "--user",
            "show",
            unit,
            "-p",
            "ActiveState",
            "-p",
            "InvocationID",
            "-p",
            "MainPID",
        ],
        text=True,
    )
    return dict(line.split("=", 1) for line in raw.splitlines())


def eligible(current, arm):
    return (
        current.get("ActiveState") == "active"
        and current.get("InvocationID") == arm["original_invocation"]
    )


def terminal(folder, status, detail):
    o.write(folder / "terminal.json", {"status": status, "detail": detail})
    subprocess.run(["systemctl", "--user", "stop", TIMER], check=True)
    print(json.dumps({"status": status, "detail": detail}), flush=True)


def launch(out, script):
    return subprocess.run(
        [
            "systemd-run",
            "--user",
            "--unit=spraypoint-regime-v1",
            "--description=SprayPoint campaign (flat CPU + cached selection)",
            f"--property=WorkingDirectory={ROOT}",
            "--property=CPUQuota=1200%",
            "--property=Nice=10",
            "--property=MemoryAccounting=yes",
            "--property=KillMode=control-group",
            "--property=TimeoutStopSec=30s",
            "/run/current-system/sw/bin/nix",
            "develop",
            "-c",
            "python",
            str(script),
            "all",
            str(out),
            "--binary",
            str(out / "bin/spraypoint-experiments"),
            "--workers",
            "12",
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def attempt(folder):
    arm = o.read(folder / "arm.json")
    out = Path(arm["campaign"])
    if (folder / "terminal.json").exists():
        return
    if arm["sources"] != runner.sources():
        terminal(folder, "cancelled", "handoff source changed")
        return
    if (folder / "launched.json").exists():
        launched = o.read(folder / "launched.json")
        current = state(UNIT)
        if (
            current.get("ActiveState") != "active"
            or current.get("InvocationID") != launched["invocation"]
        ):
            terminal(
                folder,
                "blocked",
                "replacement stopped or changed before live cache verification",
            )
            return
        records = out / "executors/cached-selection-v1/runs"
        if records.exists() and any(
            p.stat().st_mtime_ns >= launched["started_ns"]
            for p in records.glob("*.json")
        ):
            terminal(
                folder,
                "activated",
                "replacement active and cached selection verified against reference",
            )
        else:
            print(
                "Replacement active; waiting for its first verified cached selection.",
                flush=True,
            )
        return
    if not eligible(state(UNIT), arm):
        terminal(
            folder,
            "cancelled",
            "original job stopped, completed or replaced; no restart",
        )
        return
    evidence = Path(arm["evidence"])
    if (
        not (evidence / "report.json").exists()
        and (evidence / "pending-comparison.json").exists()
    ):
        try:
            ready = finalize.finish(out, evidence)
        except (ValueError, OSError, KeyError, TypeError) as error:
            terminal(
                folder,
                "blocked",
                f"saved-output comparison failed: {error}; original untouched",
            )
            return
        if not ready:
            print(
                "Accelerated calculation complete; waiting for original selection result. No recalculation.",
                flush=True,
            )
            return
    if not (evidence / "report.json").exists():
        check = state(CHECK)
        if (
            check.get("ActiveState") != "active"
            or check.get("InvocationID") != arm["check_invocation"]
        ):
            terminal(
                folder,
                "blocked",
                "full comparison stopped without successful report; original untouched",
            )
        else:
            print(
                "Waiting for full-dataset equivalence; original job untouched.",
                flush=True,
            )
        return
    # Everything that can be validated without stopping runs before the stop.
    try:
        activation = runner.proof(out, evidence)
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
    ) as error:
        terminal(folder, "blocked", f"preflight failed: {error}; original untouched")
        return
    if not eligible(state(UNIT), arm):
        terminal(folder, "cancelled", "original invocation changed during preflight")
        return
    o.write(out / "executors/cached-selection-v1/activation.json", activation)
    o.write(
        folder / "preflight.json", {"activation": activation, "original": state(UNIT)}
    )
    subprocess.run(["systemctl", "--user", "stop", UNIT], check=True)
    if state(UNIT).get("ActiveState") not in ["inactive", "failed"]:
        terminal(folder, "blocked", "original did not stop; replacement not launched")
        return
    started_ns = time.time_ns()
    result = launch(out, ROOT / "experiments/cached-campaign/runner.py")
    if result.returncode:
        # Never retry indefinitely or start competing coordinators.
        terminal(
            folder, "blocked", f"restart failed; checkpoints preserved: {result.stderr}"
        )
        return
    o.write(
        folder / "launched.json",
        {
            "stdout": result.stdout,
            "stderr": result.stderr,
            "unit": UNIT,
            "invocation": state(UNIT).get("InvocationID"),
            "activation": "cached-selection-v1",
            "started_ns": started_ns,
        },
    )
    print(
        "Replacement launched; timer will verify live cached selection before disarming.",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["arm", "attempt"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    folder = args.folder.resolve()
    if args.command == "arm":
        if shutil.which("labelg") is None:
            raise ValueError("arm from the pinned Nix development shell (labelg is required)")
        current, check = state(UNIT), state(CHECK)
        if current.get("ActiveState") != "active" or (
            check.get("ActiveState") != "active"
            and not (ROOT / "target/selection-full-v1/pending-comparison.json").exists()
        ):
            raise ValueError(
                "original campaign must be running; require active comparison or preserved completed candidate"
            )
        folder.mkdir(parents=True, exist_ok=False)
        o.write(
            folder / "arm.json",
            {
                "version": 1,
                "campaign": str(ROOT / "target/regime-v1"),
                "evidence": str(ROOT / "target/selection-full-v1"),
                "sources": runner.sources(),
                "original_invocation": current["InvocationID"],
                "check_invocation": check["InvocationID"],
            },
        )
        subprocess.run(
            [
                "systemd-run",
                "--user",
                "--unit=spraypoint-cached-handoff-v1",
                "--description=Guarded cached-selection handoff",
                "--on-active=30s",
                "--on-unit-inactive=30s",
                "--timer-property=AccuracySec=1s",
                "--property=Type=oneshot",
                f"--property=WorkingDirectory={ROOT}",
                "--property=Nice=15",
                f"--setenv=PATH={os.environ['PATH']}",
                sys.executable,
                str(Path(__file__).resolve()),
                "attempt",
                str(folder),
            ],
            check=True,
        )
        print(
            "Armed: wait for exact full comparison, cancel on original job stop/replacement."
        )
    else:
        with (folder / "attempt.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            attempt(folder)


if __name__ == "__main__":
    main()

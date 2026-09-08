"""Complete the saved full selector comparison when its reference becomes available.

No selection computation is rerun. Recovery evidence is explicitly distinguished
from the original selector's missing report; timings are not reconstructed.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import runner

o = runner.original


def prepare(out, evidence):
    _config, catalog = o.frozen(out, out / "bin/spraypoint-experiments")
    verified = o.read(runner.ROOT / "experiments/selection/verification.json")
    if verified["sources"] != runner.selector.identity():
        raise ValueError("selector differs from recorded verified source")
    expected = [
        key
        for key, row in sorted(catalog.items())
        if row["status"] == "generated" and row["cohort"] == "discovery"
    ]
    invocation = o.read(runner.ROOT / "target/cached-handoff-v1/arm.json")[
        "check_invocation"
    ]
    raw = subprocess.check_output(
        [
            "journalctl",
            "--user",
            f"_SYSTEMD_INVOCATION_ID={invocation}",
            "-o",
            "json",
            "--no-pager",
        ]
    )
    progress = []
    for line in raw.splitlines():
        entry = json.loads(line)
        try:
            message = json.loads(entry.get("MESSAGE", ""))
        except (ValueError, TypeError):
            continue
        if isinstance(message, dict) and "graphs_done" in message:
            progress.append(message)
    if (
        [m["last"] for m in progress] != expected
        or [m["graphs_done"] for m in progress] != list(range(1, len(expected) + 1))
        or any(m["graphs_total"] != len(expected) for m in progress)
    ):
        raise ValueError(
            "journal does not prove completion of every expected graph group"
        )
    candidate = o.read(evidence / "selection.json")
    source = runner.selector.identity()
    namespace = o.protocol.digest(
        {"sources": source, "python": sys.version, "numpy": o.np.__version__}
    )
    if not (
        runner.ROOT / "target/selection-cache-v1" / f"{namespace}.sqlite"
    ).is_file():
        raise ValueError("completed selector cache missing")
    pending = {
        "version": 1,
        "sources": source,
        "namespace": namespace,
        "plan_sha256": o.base.sha(out / "plan.json"),
        "selection_digest": o.protocol.digest(candidate),
        "candidate_sha256": o.base.sha(evidence / "selection.json"),
        "completed_graphs": len(expected),
        "completion_counts": progress[-1]["counts"],
        "original_invocation": invocation,
        "progress_digest": o.protocol.digest(progress),
        "recovered_from_completed_output": True,
        "recovery_note": "All graph groups completed and candidate was saved; original final comparison failed because reference was not yet present. This report resumes only that comparison. No computation or timing claims are reconstructed.",
    }
    o.write(evidence / "pending-comparison.json", pending)
    print(
        f"Preserved completed {len(expected)}-group result; comparison can wait for reference."
    )


def finish(out, evidence):
    pending = o.read(evidence / "pending-comparison.json")
    if (
        pending["sources"] != runner.selector.identity()
        or pending["plan_sha256"] != o.base.sha(out / "plan.json")
        or pending["candidate_sha256"] != o.base.sha(evidence / "selection.json")
    ):
        raise ValueError("pending comparison identity changed")
    if not (out / "selection.json").exists():
        return False
    o.frozen(out, out / "bin/spraypoint-experiments")
    candidate = o.read(evidence / "selection.json")
    reference = o.read(out / "selection.json")
    if o.encoded(candidate) != o.encoded(reference):
        a, b = candidate["strata"], reference["strata"]
        diff = {
            key: {"candidate": a.get(key), "reference": b.get(key)}
            for key in sorted(a.keys() | b.keys())
            if a.get(key) != b.get(key)
        }
        o.write(
            evidence / "comparison-mismatch.json",
            {
                "strata": diff,
                "candidate_digest": o.protocol.digest(candidate),
                "reference_digest": o.protocol.digest(reference),
                "input_digest_equal": candidate["discovery_jobs_digest"]
                == reference["discovery_jobs_digest"],
            },
        )
        raise ValueError(
            "full saved selection outputs differ; graph-stratum diff recorded"
        )
    if pending["selection_digest"] != o.protocol.digest(candidate):
        raise ValueError("saved candidate digest differs")
    o.write(
        evidence / "report.json",
        pending
        | {
            "reference_equal": True,
            "reference_sha256": o.base.sha(out / "selection.json"),
        },
    )
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "finish"])
    parser.add_argument("campaign", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.campaign.resolve(), args.evidence.resolve())
    else:
        print(
            "matched"
            if finish(args.campaign.resolve(), args.evidence.resolve())
            else "waiting for reference"
        )


if __name__ == "__main__":
    main()

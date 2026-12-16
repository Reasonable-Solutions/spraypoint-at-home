"""Exhaustive sweep of `ReconcilePlan::staged_between` (`ReconcileStaged`) against all 204
retained 128-router mixed-FIB recovery schedules from Part 2 (`docs/sweeps/recovery.jsonl.gz`).

Usage:
  nix develop -c cargo build -p spraypoint-sim --release --bin spraypoint-sim --example sweep
  nix develop -c python3 analysis/verify_hitless_ofib.py
"""

from __future__ import annotations

import collections
import gzip
import json
import statistics
import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RECOVERY_GZ = REPO_ROOT / "docs" / "sweeps" / "recovery.jsonl.gz"
SWEEP_BIN = REPO_ROOT / "target" / "release" / "examples" / "sweep"
SIM_BIN = REPO_ROOT / "target" / "release" / "spraypoint-sim"


def load_recovery_rows(path: Path) -> list[dict]:
    with gzip.open(path, "rt") as f:
        return [json.loads(line) for line in f if line.strip()]


def case_key(row: dict) -> tuple:
    c = row["config"]
    return (
        row["strategy"],
        c["degree"],
        c["p"],
        c["h"],
        c["levels"],
        row["graph_seed"],
        row["route_seed"],
        row["fault"],
    )


def main() -> None:
    assert SWEEP_BIN.exists() and SIM_BIN.exists(), (
        "Build binaries first: nix develop -c cargo build -p spraypoint-sim "
        "--release --bin spraypoint-sim --example sweep"
    )
    rows = [r for r in load_recovery_rows(RECOVERY_GZ) if r["accepted"]]
    by_strat_orig = collections.defaultdict(list)
    for r in rows:
        by_strat_orig[r["strategy"]].append(r)

    unique_cases: dict[tuple, dict] = {}
    for r in rows:
        k = case_key(r)
        if k not in unique_cases:
            unique_cases[k] = r

    staged_cache: dict[tuple, dict] = {}
    with tempfile.TemporaryDirectory(prefix="spraypoint-ofib-sweep-") as tmp:
        tmp_dir = Path(tmp)
        for idx, (k, rep_row) in enumerate(unique_cases.items()):
            recipe = tmp_dir / f"row-{idx}.jsonl"
            scen_path = tmp_dir / f"scen-{idx}.json"
            staged_path = tmp_dir / f"staged-{idx}.json"
            out_path = tmp_dir / f"out-{idx}.json"

            recipe.write_text(json.dumps(rep_row) + "\n")
            subprocess.run(
                [str(SWEEP_BIN), "replay", str(recipe), "1", str(scen_path)],
                check=True,
                capture_output=True,
                text=True,
            )
            scen = json.loads(scen_path.read_text())
            obs_idx = next(
                i
                for i, ev in enumerate(scen["events"])
                if ev["action"]["kind"] == "observe_topology"
            )
            obs_ev = scen["events"][obs_idx]
            scen["events"] = scen["events"][: obs_idx + 1] + [
                {
                    "time": obs_ev["time"],
                    "sequence": obs_ev["sequence"] + 1,
                    "action": {"kind": "reconcile_staged"},
                }
            ]
            staged_path.write_text(json.dumps(scen))
            proc = subprocess.run(
                [str(SIM_BIN), "replay", str(staged_path), "--output", str(out_path)],
                check=False,
                capture_output=True,
                text=True,
            )
            assert proc.returncode == 0, f"replay failed on case {k}: {proc.stderr}"
            res = json.loads(out_path.read_text())
            assert not res["failures"], f"unexpected failure on {k}: {res['failures']}"

            # Snapshots from ObserveTopology onward: index 0 is pre-reconcile physical fault,
            # indices 1..=W are the W reverse-Kahn reconciliation waves.
            post_obs = res["timeline"][obs_idx:]
            wave_snaps = post_obs[1:]
            reach = rep_row["reachable_demand"]
            looped_by_wave = [s["metrics"]["looped_demand"] for s in wave_snaps]
            lost_by_wave = [
                reach - s["metrics"]["delivered_demand"] for s in wave_snaps
            ]
            assert max(looped_by_wave, default=0) == 0, (
                f"TRANSIENT LOOP in staged wave on {k}: {looped_by_wave}"
            )
            assert lost_by_wave[-1] == 0, (
                f"staged recovery did not converge to 100% delivery on {k}: {lost_by_wave}"
            )
            staged_cache[k] = {
                "waves": len(wave_snaps),
                "ops": sum(len(s["operations"]) for s in wave_snaps),
                "worst_looped": max(looped_by_wave, default=0),
                "lost_wave_sum": sum(lost_by_wave),
                "worst_lost_wave": max(lost_by_wave, default=0),
            }

    print(
        "### Part 2 128-Router Recovery Sweep: Router-by-Router vs. Reverse-Kahn Wave `oFIB`"
    )
    print(
        "| Strategy (`N` schedules) | Schedule Mode | Schedules w/ Loops | Peak Looped Demand | "
        "Median Steps / Waves | Median Lost Demand-Steps |"
    )
    print("| :--- | :--- | ---: | ---: | ---: | ---: |")
    for strat, label in [("spraypoint", "`SprayPoint`"), ("spf", "`SpfEcmp`")]:
        s_rows = by_strat_orig[strat]
        n_tot = len(s_rows)
        orig_loop_cnt = sum(1 for r in s_rows if r["worst_looped_demand"] > 0)
        orig_peak_loop = max(r["worst_looped_demand"] for r in s_rows)
        orig_steps = [len(r["lost_by_step"]) - 1 for r in s_rows]
        orig_lost = [r["lost_demand_steps"] for r in s_rows]

        st_items = [staged_cache[case_key(r)] for r in s_rows]
        st_loop_cnt = sum(1 for x in st_items if x["worst_looped"] > 0)
        st_peak_loop = max(x["worst_looped"] for x in st_items)
        st_waves = [x["waves"] for x in st_items]
        st_lost = [x["lost_wave_sum"] for x in st_items]

        assert st_loop_cnt == 0 and st_peak_loop == 0
        print(
            f"| {label} (`{n_tot}`) | Router-by-router (`asc`/`desc`/`seed`) | "
            f"`{orig_loop_cnt} / {n_tot}` (`{100.0 * orig_loop_cnt / n_tot:.1f}%`) | "
            f"`{orig_peak_loop:,}` (`{100.0 * orig_peak_loop / 524288.0:.2f}%`) | "
            f"`{int(statistics.median(orig_steps))}` routers | "
            f"`{int(statistics.median(orig_lost)):,}` |"
        )
        print(
            f"| {label} (`{n_tot}`) | **Reverse-Kahn Waves (`staged_between`)** | "
            f"**`0 / {n_tot}` (`0.0%`)** | **`0` (`0.00%`)** | "
            f"**`{int(statistics.median(st_waves))}` waves** (`{min(st_waves)}–{max(st_waves)}`) | "
            f"**`{int(statistics.median(st_lost)):,}`** |"
        )

    print(
        f"\nVerified all {len(rows)} accepted schedules ({len(unique_cases)} unique 128-router "
        "fault transitions): 0 transient loops across 100% of reverse-Kahn waves."
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Aggregate sokk-02 overnight FlowCut/MPTCP campaign results into one Markdown report."""

import json
import math
import sys
from collections import defaultdict
from pathlib import Path


def mean_std(xs):
    if not xs:
        return 0.0, 0.0
    m = sum(xs) / len(xs)
    var = sum((x - m) ** 2 for x in xs) / max(1, len(xs) - 1) if len(xs) > 1 else 0.0
    return m, math.sqrt(var)


def load_campaigns(out_dir: Path):
    loaded = {}
    for entry in sorted(out_dir.iterdir()):
        res_path = entry / "results" / "spraypoint-results" / "results.json"
        if res_path.exists():
            loaded[entry.name] = json.loads(res_path.read_text())
    return loaded


def write_report(out_dir: Path, report_path: Path):
    data = load_campaigns(out_dir)
    lines = [
        "# SprayPoint `sokk-02` Overnight Campaign Report",
        "",
        f"Completed campaigns loaded: **{len(data)}** (`{', '.join(sorted(data))}`)",
        "",
    ]

    # Campaign 1: Multi-seed mean +/- between-seed SD across seed means (seeds 1, 3, 4, 5, 6)
    c1_names = [k for k in sorted(data) if k.startswith("campaign-1-seed")]
    if c1_names:
        lines += [
            f"## Campaign 1 — Multi-Seed Statistical Confidence ({len(c1_names)} independent graph seeds; mean ± between-seed SD)",
            "",
            "| CC | Strategy | Pattern | Treatment | Seeds (Runs) | Goodput (Mbps) | Peak Util | Retrans | RTT (ms) |",
            "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        groups = defaultdict(lambda: defaultdict(list))
        for cname in c1_names:
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key][cname].append(row)
        for key in sorted(groups):
            by_seed = groups[key]
            rows = [r for srows in by_seed.values() for r in srows]
            seed_g = [
                mean_std([r["transport"]["received_bps"] / 1e6 for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            seed_u = [
                mean_std([r["links"]["peak_utilization"] for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            gm, gs = mean_std(seed_g)
            um, us = mean_std(seed_u)
            rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
            tm, _ = mean_std([r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows])
            cc, strat, pat, tr = key
            lines.append(
                f"| {cc} | {strat} | {pat} | {tr} | {len(by_seed)} ({len(rows)}) | "
                f"{gm:.1f} ± {gs:.1f} | {um:.3f} ± {us:.3f} | {rm:.0f} | {tm:.1f} |"
            )
        lines.append("")

    # Campaign 2: Hardware-budget topology showdown
    c2_meta = {
        "campaign-2-expander-16": ("regular/16/6", 16, 48, 16),
        "campaign-2-clos-16-4": ("clos(16,4)", 20, 64, 16),
        "campaign-2-clos-16-6": ("clos(16,6)", 22, 96, 16),
        "campaign-2-fattree-k6": ("fat-tree k=6", 45, 108, 18),
        "campaign-2-clos-32-6": ("clos(32,6)", 38, 192, 32),
        "campaign-3-scale-32": ("regular/32/6", 32, 96, 32),
    }
    c2_present = [k for k in c2_meta if k in data]
    if c2_present:
        lines += [
            "## Campaign 2 — Hardware-Budget Topology Showdown (Goodput per Switch & per Cable)",
            "",
            "| Fabric | Switches | Links | Hosts | CC | Strategy | Pattern | Treatment | Goodput (Mbps) | Mbps/Switch | Mbps/Link | Peak Util | RTT (ms) |",
            "| --- | ---: | ---: | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for cname in c2_present:
            fname, sw, lnk, hosts = c2_meta[cname]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                tm, _ = mean_std(
                    [r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows]
                )
                cc, strat, pat, tr = key
                lines.append(
                    f"| {fname} | {sw} | {lnk} | {hosts} | {cc} | {strat} | {pat} | {tr} | "
                    f"{gm:.1f} | {gm / sw:.2f} | {gm / lnk:.2f} | {um:.3f} | {tm:.1f} |"
                )
        lines.append("")

    # Campaign 3 & 7: Scale (32 / 64 / 128) & Degree Sweep (d=4 / 6 / 8)
    scale_names = [
        k
        for k in [
            "campaign-3-scale-32",
            "campaign-3-scale-64",
            "campaign-3-scale-128",
            "campaign-7-deg4",
            "campaign-7-deg8",
        ]
        if k in data
    ]
    if scale_names:
        lines += [
            "## Campaign 3 & 7 — Scale (`32 / 64 / 128` Routers, `levels=2`) & Degree Sweep (`d=4/6/8`)",
            "",
            "| Campaign | Link Mbps | CC | Strategy | Pattern | Treatment | Goodput (Mbps) | Peak Util | Retrans | RTT (ms) |",
            "| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
        ]
        for cname in scale_names:
            rate = data[cname]["config"]["linkRateMbps"]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
                tm, _ = mean_std(
                    [r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows]
                )
                cc, strat, pat, tr = key
                lines.append(
                    f"| {cname} | {rate} | {cc} | {strat} | {pat} | {tr} | "
                    f"{gm:.1f} | {um:.3f} | {rm:.0f} | {tm:.1f} |"
                )
        lines.append("")

    # Campaign 4: Mixed Mice + Elephants Tail FCT & Ring-AllReduce
    c4_names = [
        k for k in ["campaign-4-fct-expander", "campaign-4-fct-clos"] if k in data
    ]
    if c4_names:
        lines += [
            "## Campaign 4 — Mixed Mice + Elephants Tail FCT & Ring-AllReduce",
            "",
            "| Campaign | CC | Strategy | Workload | Treatment | Goodput (Mbps) | Mice p50 / p95 / p99 (ms) | Ring Barrier (ms) | Peak Util | Retrans |",
            "| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | ---: |",
        ]
        for cname in c4_names:
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (
                    row["tcp_cc"],
                    row["strategy"],
                    row["workload"],
                    row["treatment"],
                )
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
                cc, strat, wl, tr = key
                if wl == "tcp-mixed-fct":
                    p50, _ = mean_std(
                        [r["transport"].get("mice_fct_p50_ms", 0.0) for r in rows]
                    )
                    p95, _ = mean_std(
                        [r["transport"].get("mice_fct_p95_ms", 0.0) for r in rows]
                    )
                    p99, _ = mean_std(
                        [r["transport"].get("mice_fct_p99_ms", 0.0) for r in rows]
                    )
                    mice_col = f"{p50:.1f} / {p95:.1f} / {p99:.1f}"
                    ring_col = "-"
                else:
                    bm, _ = mean_std(
                        [r["transport"].get("ring_barrier_ms", 0.0) for r in rows]
                    )
                    mice_col = "-"
                    ring_col = f"{bm:.0f}"
                lines.append(
                    f"| {cname} | {cc} | {strat} | {wl} | {tr} | "
                    f"{gm:.1f} | {mice_col} | {ring_col} | {um:.3f} | {rm:.0f} |"
                )
        lines.append("")

    # Campaign 5: Mid-flow link failures
    c5_names = [
        k for k in ["campaign-5-failure-16", "campaign-5-failure-32"] if k in data
    ]
    if c5_names:
        lines += [
            "## Campaign 5 — Mid-Flow Link Failures & Resilience",
            "",
            "| Campaign | CC | Strategy | Pattern | Treatment | Mode | Goodput (Mbps) | 1s Timeline (Mbps) | Retrans |",
            "| --- | --- | --- | --- | --- | --- | ---: | --- | ---: |",
        ]
        for cname in c5_names:
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                t = row["transport"]
                mode = "reconv" if t.get("failure_reconverge") else "blackhole"
                tl = ",".join(f"{v:.0f}" for v in t.get("interval_mbps", []))
                lines.append(
                    f"| {cname} | {row['tcp_cc']} | {row['strategy']} | {row['pattern']} | "
                    f"{row['treatment']} | {mode} | {t['received_bps'] / 1e6:.1f} | `{tl}` | {t['tcp_total_retrans']} |"
                )
        lines.append("")

    # Campaign 6: AQM + High-BDP Sweeps
    c6_names = [k for k in sorted(data) if k.startswith("campaign-6-")]
    if c6_names:
        lines += [
            "## Campaign 6 — AQM (`ce_threshold` / Cooldown / Gap) & High-BDP (`100M` / `250M`) Sweeps",
            "",
            "| Campaign | Rate (Mbps) | CE (us) | CC | Strategy | Pattern | Treatment | Goodput (Mbps) | Peak Util | Retrans | RTT (ms) |",
            "| --- | ---: | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
        ]
        for cname in c6_names:
            cfg = data[cname]["config"]
            ce = str(cfg.get("ecnCeThresholdUs", "codel"))
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
                tm, _ = mean_std(
                    [r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows]
                )
                cc, strat, pat, tr = key
                lines.append(
                    f"| {cname} | {cfg['linkRateMbps']} | {ce} | {cc} | {strat} | {pat} | {tr} | "
                    f"{gm:.1f} | {um:.3f} | {rm:.0f} | {tm:.1f} |"
                )
        lines.append("")

    # Campaign 8: Weighted SprayPoint (NHA_GROUP WCMP)
    c8_throughput = [
        k for k in ["campaign-8-wcmp-16", "campaign-8-wcmp-scale-32"] if k in data
    ]
    if c8_throughput:
        lines += [
            "## Campaign 8A — Weighted SprayPoint (`NHA_GROUP` WCMP) Throughput & Hop-Tax Showdown",
            "",
            "| Campaign | Rate (Mbps) | CC | Strategy | Pattern | Treatment | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Retrans | RTT (ms) |",
            "| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for cname in c8_throughput:
            rate = data[cname]["config"]["linkRateMbps"]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                txm, _ = mean_std(
                    [r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows]
                )
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
                tm, _ = mean_std(
                    [r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows]
                )
                cc, strat, pat, tr = key
                lines.append(
                    f"| {cname} | {rate} | {cc} | {strat} | {pat} | {tr} | "
                    f"{gm:.1f} | {txm:.1f} | {um:.3f} | {rm:.0f} | {tm:.1f} |"
                )
        lines.append("")

    if "campaign-8-wcmp-fct-16" in data:
        lines += [
            "## Campaign 8B — Weighted SprayPoint (`NHA_GROUP` WCMP) Mixed Mice FCT & Ring-AllReduce",
            "",
            "| CC | Strategy | Workload | Treatment | Goodput (Mbps) | Mice p50 / p95 / p99 (ms) | Ring Barrier (ms) | Peak Util | Retrans |",
            "| --- | --- | --- | --- | ---: | --- | ---: | ---: | ---: |",
        ]
        groups = defaultdict(list)
        for row in data["campaign-8-wcmp-fct-16"]["measurements"]:
            if row["label"].startswith("overhead-"):
                continue
            key = (
                row["tcp_cc"],
                row["strategy"],
                row["workload"],
                row["treatment"],
            )
            groups[key].append(row)
        for key in sorted(groups):
            rows = groups[key]
            gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
            um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
            rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
            cc, strat, wl, tr = key
            if wl == "tcp-mixed-fct":
                p50, _ = mean_std(
                    [r["transport"].get("mice_fct_p50_ms", 0.0) for r in rows]
                )
                p95, _ = mean_std(
                    [r["transport"].get("mice_fct_p95_ms", 0.0) for r in rows]
                )
                p99, _ = mean_std(
                    [r["transport"].get("mice_fct_p99_ms", 0.0) for r in rows]
                )
                mice_col = f"{p50:.1f} / {p95:.1f} / {p99:.1f}"
                ring_col = "-"
            else:
                bm, _ = mean_std(
                    [r["transport"].get("ring_barrier_ms", 0.0) for r in rows]
                )
                mice_col = "-"
                ring_col = f"{bm:.0f}"
            lines.append(
                f"| {cc} | {strat} | {wl} | {tr} | "
                f"{gm:.1f} | {mice_col} | {ring_col} | {um:.3f} | {rm:.0f} |"
            )
        lines.append("")

    # Campaign 9A: Decay (2..16) & Hop-Class Normalization Sweep across Topologies/Radices
    c9_sweeps = [
        k
        for k in [
            "campaign-9-sweep-16-d6",
            "campaign-9-sweep-32-d4",
            "campaign-9-sweep-32-d6",
            "campaign-9-sweep-32-d8",
        ]
        if k in data
    ]
    if c9_sweeps:
        lines += [
            "## Campaign 9A — Class-Normalized `NHA_GROUP` Decay Sweep (`2, 3, 4, 6, 8, 16`) Across Radices (`d=4/6/8`)",
            "",
            "| Campaign | Rate (Mbps) | CC | Strategy | Pattern | Treatment | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Retrans | RTT (ms) |",
            "| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for cname in c9_sweeps:
            rate = data[cname]["config"]["linkRateMbps"]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                txm, _ = mean_std(
                    [r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows]
                )
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
                tm, _ = mean_std(
                    [r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows]
                )
                cc, strat, pat, tr = key
                lines.append(
                    f"| {cname} | {rate} | {cc} | {strat} | {pat} | {tr} | "
                    f"{gm:.1f} | {txm:.1f} | {um:.3f} | {rm:.0f} | {tm:.1f} |"
                )
        lines.append("")

    # Campaign 9B: 5-Seed Statistical Confidence for Weighted SprayPoint
    c9_seeds = [k for k in sorted(data) if k.startswith("campaign-9-seed")]
    if c9_seeds:
        lines += [
            f"## Campaign 9B — Multi-Seed WCMP Validation ({len(c9_seeds)} independent graph seeds; mean ± between-seed SD)",
            "",
            "| CC | Strategy | Pattern | Treatment | Seeds (Runs) | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Retrans | RTT (ms) |",
            "| --- | --- | --- | --- | :---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        groups = defaultdict(lambda: defaultdict(list))
        for cname in c9_seeds:
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key][cname].append(row)
        for key in sorted(groups):
            by_seed = groups[key]
            rows = [r for srows in by_seed.values() for r in srows]
            seed_g = [
                mean_std([r["transport"]["received_bps"] / 1e6 for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            seed_u = [
                mean_std([r["links"]["peak_utilization"] for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            gm, gs = mean_std(seed_g)
            txm, _ = mean_std([r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows])
            um, us = mean_std(seed_u)
            rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
            tm, _ = mean_std([r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows])
            cc, strat, pat, tr = key
            lines.append(
                f"| {cc} | {strat} | {pat} | {tr} | {len(by_seed)} ({len(rows)}) | "
                f"{gm:.1f} ± {gs:.1f} | {txm:.1f} | {um:.3f} ± {us:.3f} | {rm:.0f} | {tm:.1f} |"
            )
        lines.append("")

    # Campaign 9C: Class-Normalized Decay Sweep on Mice FCT & Ring-AllReduce
    if "campaign-9-fct-norm-16" in data:
        lines += [
            "## Campaign 9C — Class-Normalized Decay Sweep on Mixed Mice FCT & Ring-AllReduce",
            "",
            "| CC | Strategy | Workload | Treatment | Goodput (Mbps) | Mice p50 / p95 / p99 (ms) | Ring Barrier (ms) | Peak Util | Retrans |",
            "| --- | --- | --- | --- | ---: | --- | ---: | ---: | ---: |",
        ]
        groups = defaultdict(list)
        for row in data["campaign-9-fct-norm-16"]["measurements"]:
            if row["label"].startswith("overhead-"):
                continue
            key = (
                row["tcp_cc"],
                row["strategy"],
                row["workload"],
                row["treatment"],
            )
            groups[key].append(row)
        for key in sorted(groups):
            rows = groups[key]
            gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
            um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
            rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
            cc, strat, wl, tr = key
            if wl == "tcp-mixed-fct":
                p50, _ = mean_std(
                    [r["transport"].get("mice_fct_p50_ms", 0.0) for r in rows]
                )
                p95, _ = mean_std(
                    [r["transport"].get("mice_fct_p95_ms", 0.0) for r in rows]
                )
                p99, _ = mean_std(
                    [r["transport"].get("mice_fct_p99_ms", 0.0) for r in rows]
                )
                mice_col = f"{p50:.1f} / {p95:.1f} / {p99:.1f}"
                ring_col = "-"
            else:
                bm, _ = mean_std(
                    [r["transport"].get("ring_barrier_ms", 0.0) for r in rows]
                )
                mice_col = "-"
                ring_col = f"{bm:.0f}"
            lines.append(
                f"| {cc} | {strat} | {wl} | {tr} | "
                f"{gm:.1f} | {mice_col} | {ring_col} | {um:.3f} | {rm:.0f} |"
            )
        lines.append("")

    def fmt_adaptive(rows):
        ads = [r["adaptive"] for r in rows if r.get("adaptive")]
        if not ads:
            return "-"
        lo = min(a["min_decay_seen"] for a in ads)
        hi = max(a["max_decay_seen"] for a in ads)
        c_lo = min(a.get("current_min_decay", lo) for a in ads)
        c_hi = max(a.get("current_max_decay", hi) for a in ads)
        upd = sum(a["updates_total"] for a in ads) / len(ads)
        return f"`[{lo}..{hi}]` end `{c_lo}..{c_hi}` ({upd:.1f} upd)"

    # Campaign 10A: 3-Phase Live Non-Stationary Adaptation (Hotspot -> Diffuse -> Hotspot)
    if "campaign-10-adaptive-phaseshift-16" in data:
        lines += [
            "## Campaign 10A — 3-Phase Non-Stationary Adaptation (`Hotspot 0-4s -> Diffuse 4-8s -> Hotspot 8-12s`)",
            "",
            "| CC | Strategy | Treatment | Total Goodput (Mbps) | P1 Hotspot (Mbps) | P2 Diffuse (Mbps) | P3 Hotspot (Mbps) | Phase Decay Trajectory (`P1 -> P2 -> P3`) |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
        ]
        groups = defaultdict(list)
        for row in data["campaign-10-adaptive-phaseshift-16"]["measurements"]:
            if row["label"].startswith("overhead-"):
                continue
            key = (row["tcp_cc"], row["strategy"], row["treatment"])
            groups[key].append(row)
        for key in sorted(groups):
            rows = groups[key]
            gm, gs = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
            p1, _ = mean_std(
                [r["transport"].get("phase1_hotspot_bps", 0.0) / 1e6 for r in rows]
            )
            p2, _ = mean_std(
                [r["transport"].get("phase2_diffuse_bps", 0.0) / 1e6 for r in rows]
            )
            p3, _ = mean_std(
                [r["transport"].get("phase3_hotspot_bps", 0.0) / 1e6 for r in rows]
            )
            ph_rows = [
                r["adaptive"]["phases"]
                for r in rows
                if r.get("adaptive") and len(r["adaptive"].get("phases", [])) == 3
            ]
            if ph_rows:
                parts = []
                for idx in range(3):
                    lo = min(p[idx]["current_min_decay"] for p in ph_rows)
                    hi = max(p[idx]["current_max_decay"] for p in ph_rows)
                    parts.append(f"{lo}..{hi}")
                upd = sum(r["adaptive"]["updates_total"] for r in rows) / len(rows)
                traj = f"`{' -> '.join(parts)}` ({upd:.1f} upd)"
            else:
                traj = "-"
            cc, strat, tr = key
            lines.append(
                f"| {cc} | {strat} | {tr} | {gm:.1f} ± {gs:.1f} | "
                f"{p1:.1f} | {p2:.1f} | {p3:.1f} | {traj} |"
            )
        lines.append("")

    # Campaign 10B: Multi-Seed Router-Local Adaptive Decay Validation
    c10_seeds = [k for k in sorted(data) if k.startswith("campaign-10-adaptive-seed")]
    if c10_seeds:
        lines += [
            f"## Campaign 10B — Multi-Seed Router-Local Adaptive Decay ({len(c10_seeds)} independent graph seeds; mean ± between-seed SD)",
            "",
            "| CC | Strategy | Pattern | Treatment | Seeds (Runs) | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Retrans | RTT (ms) | Adaptive Decay |",
            "| --- | --- | --- | --- | :---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
        groups = defaultdict(lambda: defaultdict(list))
        for cname in c10_seeds:
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key][cname].append(row)
        for key in sorted(groups):
            by_seed = groups[key]
            rows = [r for srows in by_seed.values() for r in srows]
            seed_g = [
                mean_std([r["transport"]["received_bps"] / 1e6 for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            seed_u = [
                mean_std([r["links"]["peak_utilization"] for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            gm, gs = mean_std(seed_g)
            txm, _ = mean_std([r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows])
            um, us = mean_std(seed_u)
            rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
            tm, _ = mean_std([r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows])
            cc, strat, pat, tr = key
            lines.append(
                f"| {cc} | {strat} | {pat} | {tr} | {len(by_seed)} ({len(rows)}) | "
                f"{gm:.1f} ± {gs:.1f} | {txm:.1f} | {um:.3f} ± {us:.3f} | "
                f"{rm:.0f} | {tm:.1f} | {fmt_adaptive(rows)} |"
            )
        lines.append("")

    # Campaign 10C: 32-Switch Cross-Radix Adaptive Scale (d=4/6/8)
    c10_scale = [
        k
        for k in [
            "campaign-10-adaptive-32-d4",
            "campaign-10-adaptive-32-d6",
            "campaign-10-adaptive-32-d8",
        ]
        if k in data
    ]
    if c10_scale:
        lines += [
            "## Campaign 10C — 32-Switch Cross-Radix Adaptive Scale (`d=4/6/8`)",
            "",
            "| Campaign | Rate (Mbps) | CC | Strategy | Pattern | Treatment | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Retrans | RTT (ms) | Adaptive Decay |",
            "| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
        for cname in c10_scale:
            rate = data[cname]["config"]["linkRateMbps"]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["tcp_cc"], row["strategy"], row["pattern"], row["treatment"])
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                txm, _ = mean_std(
                    [r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows]
                )
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
                tm, _ = mean_std(
                    [r["transport"]["tcp_mean_rtt_us"] / 1000.0 for r in rows]
                )
                cc, strat, pat, tr = key
                lines.append(
                    f"| {cname} | {rate} | {cc} | {strat} | {pat} | {tr} | "
                    f"{gm:.1f} | {txm:.1f} | {um:.3f} | {rm:.0f} | {tm:.1f} | {fmt_adaptive(rows)} |"
                )
        lines.append("")

    # Campaign 10D: Adaptive Decay on Mixed Mice FCT & Ring-AllReduce
    if "campaign-10-adaptive-fct-16" in data:
        lines += [
            "## Campaign 10D — Router-Local Adaptive Decay on Mixed Mice FCT & Ring-AllReduce",
            "",
            "| CC | Strategy | Workload | Treatment | Goodput (Mbps) | Mice p50 / p95 / p99 (ms) | Ring Barrier (ms) | Peak Util | Retrans | Adaptive Decay |",
            "| --- | --- | --- | --- | ---: | --- | ---: | ---: | ---: | --- |",
        ]
        groups = defaultdict(list)
        for row in data["campaign-10-adaptive-fct-16"]["measurements"]:
            if row["label"].startswith("overhead-"):
                continue
            key = (
                row["tcp_cc"],
                row["strategy"],
                row["workload"],
                row["treatment"],
            )
            groups[key].append(row)
        for key in sorted(groups):
            rows = groups[key]
            gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
            um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
            rm, _ = mean_std([r["transport"]["tcp_total_retrans"] for r in rows])
            cc, strat, wl, tr = key
            if wl == "tcp-mixed-fct":
                p50, _ = mean_std(
                    [r["transport"].get("mice_fct_p50_ms", 0.0) for r in rows]
                )
                p95, _ = mean_std(
                    [r["transport"].get("mice_fct_p95_ms", 0.0) for r in rows]
                )
                p99, _ = mean_std(
                    [r["transport"].get("mice_fct_p99_ms", 0.0) for r in rows]
                )
                mice_col = f"{p50:.1f} / {p95:.1f} / {p99:.1f}"
                ring_col = "-"
            else:
                bm, _ = mean_std(
                    [r["transport"].get("ring_barrier_ms", 0.0) for r in rows]
                )
                mice_col = "-"
                ring_col = f"{bm:.0f}"
            lines.append(
                f"| {cc} | {strat} | {wl} | {tr} | "
                f"{gm:.1f} | {mice_col} | {ring_col} | {um:.3f} | {rm:.0f} | {fmt_adaptive(rows)} |"
            )
        lines.append("")

    # Campaign 11A: Multi-Seed RoCEv2 (`rdma_rxe` on Linux 7.x) Validation
    c11_seeds = [k for k in sorted(data) if k.startswith("campaign-11-roce-seed")]
    if c11_seeds:
        lines += [
            f"## Campaign 11A — Multi-Seed RoCEv2 BTH FlowCut & Collision-Escape ({len(c11_seeds)} independent graph seeds; mean ± between-seed SD)",
            "",
            "| Strategy | Pattern | Treatment | Seeds (Runs) | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Seq NAKs | OOS Pkts | Gap / Cuts / ECN | Adaptive Decay |",
            "| --- | --- | --- | :---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        groups = defaultdict(lambda: defaultdict(list))
        for cname in c11_seeds:
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (row["strategy"], row["pattern"], row["treatment"])
                groups[key][cname].append(row)
        for key in sorted(groups):
            by_seed = groups[key]
            rows = [r for srows in by_seed.values() for r in srows]
            seed_g = [
                mean_std([r["transport"]["received_bps"] / 1e6 for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            seed_u = [
                mean_std([r["links"]["peak_utilization"] for r in srows])[0]
                for _, srows in sorted(by_seed.items())
            ]
            gm, gs = mean_std(seed_g)
            txm, _ = mean_std([r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows])
            um, us = mean_std(seed_u)
            nak_m, _ = mean_std(
                [
                    (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                    for r in rows
                ]
            )
            oos_m, _ = mean_std(
                [
                    (r["transport"].get("roce_hw") or {}).get(
                        "out_of_seq_request",
                        (r["transport"].get("roce_hw") or {}).get("out_of_sequence", 0),
                    )
                    for r in rows
                ]
            )
            gap_m, _ = mean_std([r["bpf"]["gap_switches"] for r in rows])
            cut_m, _ = mean_std([r["bpf"]["cut_armed"] for r in rows])
            ecn_m, _ = mean_std([r["bpf"]["ecn_ce_rx"] for r in rows])
            strat, pat, tr = key
            lines.append(
                f"| {strat} | {pat} | {tr} | {len(by_seed)} ({len(rows)}) | "
                f"{gm:.1f} ± {gs:.1f} | {txm:.1f} | {um:.3f} ± {us:.3f} | "
                f"{nak_m:.0f} | {oos_m:.0f} | "
                f"{gap_m:.0f} / {cut_m:.0f} / {ecn_m:.0f} | {fmt_adaptive(rows)} |"
            )
        lines.append("")

    # Campaign 11B: 32-Switch RoCEv2 Scale (`regular/32/6`)
    if "campaign-11-roce-32-d6" in data:
        lines += [
            "## Campaign 11B — 32-Switch RoCEv2 Scale (`regular/32/6`, 15 Mbit/s)",
            "",
            "| Strategy | Pattern | Treatment | Runs | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Seq NAKs | OOS Pkts | Gap / Cuts / ECN | Adaptive Decay |",
            "| --- | --- | --- | :---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        groups = defaultdict(list)
        for row in data["campaign-11-roce-32-d6"]["measurements"]:
            if row["label"].startswith("overhead-"):
                continue
            key = (row["strategy"], row["pattern"], row["treatment"])
            groups[key].append(row)
        for key in sorted(groups):
            rows = groups[key]
            gm, gs = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
            txm, _ = mean_std([r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows])
            um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
            nak_m, _ = mean_std(
                [
                    (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                    for r in rows
                ]
            )
            oos_m, _ = mean_std(
                [
                    (r["transport"].get("roce_hw") or {}).get(
                        "out_of_seq_request",
                        (r["transport"].get("roce_hw") or {}).get("out_of_sequence", 0),
                    )
                    for r in rows
                ]
            )
            gap_m, _ = mean_std([r["bpf"]["gap_switches"] for r in rows])
            cut_m, _ = mean_std([r["bpf"]["cut_armed"] for r in rows])
            ecn_m, _ = mean_std([r["bpf"]["ecn_ce_rx"] for r in rows])
            strat, pat, tr = key
            lines.append(
                f"| {strat} | {pat} | {tr} | {len(rows)} | "
                f"{gm:.1f} ± {gs:.1f} | {txm:.1f} | {um:.3f} | "
                f"{nak_m:.0f} | {oos_m:.0f} | "
                f"{gap_m:.0f} / {cut_m:.0f} / {ecn_m:.0f} | {fmt_adaptive(rows)} |"
            )
        lines.append("")

    # Campaign 11C: RoCEv2 Mixed Mice FCT, Ring-AllReduce & 3-Phase Adaptation
    if "campaign-11-roce-fct-16" in data:
        lines += [
            "## Campaign 11C — RoCEv2 Mixed Mice FCT, Ring-AllReduce & 3-Phase Adaptation (`regular/16/6`)",
            "",
            "| Strategy | Workload | Treatment | Goodput (Mbps) | Mice p50 / p95 / p99 (ms) | Ring Barrier (ms) | P1 / P2 / P3 (Mbps) | Seq NAKs | Gap / Cuts | Adaptive Decay |",
            "| --- | --- | --- | ---: | --- | ---: | --- | ---: | --- | --- |",
        ]
        groups = defaultdict(list)
        for row in data["campaign-11-roce-fct-16"]["measurements"]:
            if row["label"].startswith("overhead-"):
                continue
            key = (row["strategy"], row["workload"], row["treatment"])
            groups[key].append(row)
        for key in sorted(groups):
            rows = groups[key]
            gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
            nak_m, _ = mean_std(
                [
                    (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                    for r in rows
                ]
            )
            gap_m, _ = mean_std([r["bpf"]["gap_switches"] for r in rows])
            cut_m, _ = mean_std([r["bpf"]["cut_armed"] for r in rows])
            strat, wl, tr = key
            mice_col = "-"
            ring_col = "-"
            phase_col = "-"
            if wl == "roce-mixed-fct":
                p50, _ = mean_std(
                    [r["transport"].get("mice_fct_p50_ms", 0.0) for r in rows]
                )
                p95, _ = mean_std(
                    [r["transport"].get("mice_fct_p95_ms", 0.0) for r in rows]
                )
                p99, _ = mean_std(
                    [r["transport"].get("mice_fct_p99_ms", 0.0) for r in rows]
                )
                mice_col = f"{p50:.1f} / {p95:.1f} / {p99:.1f}"
            elif wl == "roce-allreduce-ring":
                bm, _ = mean_std(
                    [r["transport"].get("ring_barrier_ms", 0.0) for r in rows]
                )
                ring_col = f"{bm:.0f}"
            elif wl == "roce-phase-shift":
                p1, _ = mean_std(
                    [r["transport"].get("phase1_hotspot_bps", 0.0) / 1e6 for r in rows]
                )
                p2, _ = mean_std(
                    [r["transport"].get("phase2_diffuse_bps", 0.0) / 1e6 for r in rows]
                )
                p3, _ = mean_std(
                    [r["transport"].get("phase3_hotspot_bps", 0.0) / 1e6 for r in rows]
                )
                phase_col = f"{p1:.1f} / {p2:.1f} / {p3:.1f}"
            lines.append(
                f"| {strat} | {wl} | {tr} | {gm:.1f} | {mice_col} | {ring_col} | "
                f"{phase_col} | {nak_m:.0f} | {gap_m:.0f} / {cut_m:.0f} | {fmt_adaptive(rows)} |"
            )
        lines.append("")

    # Campaign 12A: Tomahawk-Radix (d=16, 32) & Sub-Quantum Detour Pruning
    c12_radix = [
        k
        for k in [
            "campaign-12-smoke-radix-moe",
            "campaign-12-radix-64-d16",
            "campaign-12-radix-128-d16",
            "campaign-12-radix-128-d32",
        ]
        if k in data
    ]
    if c12_radix:
        lines += [
            "## Campaign 12A — High-Radix (`d=12/16/32`) & Sub-Quantum Detour Pruning (`prune_subquantum`)",
            "",
            "| Campaign | Rate (Mbps) | Strategy | Pattern | Workload | Treatment | Goodput (Mbps) | Fabric TX (MB) | Peak Util | MoE Barrier (ms) | Seq NAKs | Cuts / ECN | Adaptive Decay |",
            "| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        for cname in c12_radix:
            rate = data[cname]["config"]["linkRateMbps"]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (
                    row["strategy"],
                    row["pattern"],
                    row["workload"],
                    row["treatment"],
                )
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                txm, _ = mean_std(
                    [r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows]
                )
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                nak_m, _ = mean_std(
                    [
                        (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                        for r in rows
                    ]
                )
                cut_m, _ = mean_std([r["bpf"]["cut_armed"] for r in rows])
                ecn_m, _ = mean_std([r["bpf"]["ecn_ce_rx"] for r in rows])
                strat, pat, wl, tr = key
                moe_col = "-"
                if wl == "roce-moe-alltoall":
                    mm, _ = mean_std(
                        [r["transport"].get("moe_barrier_ms", 0.0) for r in rows]
                    )
                    moe_col = f"{mm:.0f}"
                lines.append(
                    f"| {cname} | {rate} | {strat} | {pat} | {wl} | {tr} | "
                    f"{gm:.1f} | {txm:.1f} | {um:.3f} | {moe_col} | {nak_m:.0f} | "
                    f"{cut_m:.0f} / {ecn_m:.0f} | {fmt_adaptive(rows)} |"
                )
        lines.append("")

    # Campaign 12B: Multi-Level Scale Sweep (64 -> 128 -> 256 Routers)
    c12_scale = [
        k
        for k in [
            "campaign-12-smoke-levels2",
            "campaign-12-smoke-scale-64",
            "campaign-12-scale-64-d8",
            "campaign-12-scale-128-d6",
            "campaign-12-scale-128-d8",
            "campaign-12-scale-256-d8",
        ]
        if k in data
    ]
    if c12_scale:
        lines += [
            "## Campaign 12B — Multi-Level RoCEv2 Scale Sweep (`32 / 64 / 128 / 256` Routers, `levels=1..2`)",
            "",
            "| Campaign | Rate (Mbps) | Strategy | Pattern | Workload | Treatment | Goodput (Mbps) | Fabric TX (MB) | Peak Util | Seq NAKs | OOS Pkts | Cuts / ECN | Adaptive Decay |",
            "| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |",
        ]
        for cname in c12_scale:
            rate = data[cname]["config"]["linkRateMbps"]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (
                    row["strategy"],
                    row["pattern"],
                    row["workload"],
                    row["treatment"],
                )
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                txm, _ = mean_std(
                    [r["links"]["total_fabric_tx_bytes"] / 1e6 for r in rows]
                )
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                nak_m, _ = mean_std(
                    [
                        (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                        for r in rows
                    ]
                )
                oos_m, _ = mean_std(
                    [
                        (r["transport"].get("roce_hw") or {}).get(
                            "out_of_seq_request",
                            (r["transport"].get("roce_hw") or {}).get(
                                "out_of_sequence", 0
                            ),
                        )
                        for r in rows
                    ]
                )
                cut_m, _ = mean_std([r["bpf"]["cut_armed"] for r in rows])
                ecn_m, _ = mean_std([r["bpf"]["ecn_ce_rx"] for r in rows])
                strat, pat, wl, tr = key
                lines.append(
                    f"| {cname} | {rate} | {strat} | {pat} | {wl} | {tr} | "
                    f"{gm:.1f} | {txm:.1f} | {um:.3f} | {nak_m:.0f} | {oos_m:.0f} | "
                    f"{cut_m:.0f} / {ecn_m:.0f} | {fmt_adaptive(rows)} |"
                )
        lines.append("")

    # Campaign 12C: Large-Rank AI Collectives (64/128-Rank Ring-AllReduce & Sharded MoE All-to-All)
    c12_coll = [
        k
        for k in [
            "campaign-12-collectives-64",
            "campaign-12-collectives-128",
            "campaign-12-clos-collectives-64",
        ]
        if k in data
    ]
    if c12_coll:
        lines += [
            "## Campaign 12C — Large-Rank AI Collectives (`64/128`-Rank `Ring-AllReduce`, Sharded `MoE All-to-All`, & Mice FCT)",
            "",
            "| Campaign | Strategy | Pattern | Workload | Treatment | Goodput (Mbps) | Ring Barrier (ms) | MoE Barrier / p95 (ms) | Mice p50 / p95 / p99 (ms) | Seq NAKs | Cuts / ECN | Adaptive Decay |",
            "| --- | --- | --- | --- | --- | ---: | ---: | --- | --- | ---: | --- | --- |",
        ]
        for cname in c12_coll:
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (
                    row["strategy"],
                    row["pattern"],
                    row["workload"],
                    row["treatment"],
                )
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                nak_m, _ = mean_std(
                    [
                        (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                        for r in rows
                    ]
                )
                cut_m, _ = mean_std([r["bpf"]["cut_armed"] for r in rows])
                ecn_m, _ = mean_std([r["bpf"]["ecn_ce_rx"] for r in rows])
                strat, pat, wl, tr = key
                ring_col = "-"
                moe_col = "-"
                mice_col = "-"
                if wl == "roce-allreduce-ring":
                    bm, _ = mean_std(
                        [r["transport"].get("ring_barrier_ms", 0.0) for r in rows]
                    )
                    ring_col = f"{bm:.0f}"
                elif wl == "roce-moe-alltoall":
                    mm, _ = mean_std(
                        [r["transport"].get("moe_barrier_ms", 0.0) for r in rows]
                    )
                    mp95, _ = mean_std(
                        [r["transport"].get("moe_step_p95_ms", 0.0) for r in rows]
                    )
                    moe_col = f"{mm:.0f} / {mp95:.1f}"
                elif wl == "roce-mixed-fct":
                    p50, _ = mean_std(
                        [r["transport"].get("mice_fct_p50_ms", 0.0) for r in rows]
                    )
                    p95, _ = mean_std(
                        [r["transport"].get("mice_fct_p95_ms", 0.0) for r in rows]
                    )
                    p99, _ = mean_std(
                        [r["transport"].get("mice_fct_p99_ms", 0.0) for r in rows]
                    )
                    mice_col = f"{p50:.1f} / {p95:.1f} / {p99:.1f}"
                lines.append(
                    f"| {cname} | {strat} | {pat} | {wl} | {tr} | {gm:.1f} | "
                    f"{ring_col} | {moe_col} | {mice_col} | {nak_m:.0f} | "
                    f"{cut_m:.0f} / {ecn_m:.0f} | {fmt_adaptive(rows)} |"
                )
        lines.append("")

    # Campaign 12D: RoCEv2 Hardware-Budget Showdown vs. Folded Clos & 3-Tier Fat-Tree
    c12_topo_meta = {
        "campaign-12-smoke-clos": ("clos(16,4)", 20, 64, 16),
        "campaign-12-scale-64-d8": ("regular/64/8", 64, 256, 64),
        "campaign-12-clos-64-8": ("clos(64,8)", 72, 512, 64),
        "campaign-12-fattree-k8": ("fat-tree k=8", 80, 256, 32),
        "campaign-12-radix-128-d16": ("regular/128/16", 128, 1024, 128),
        "campaign-12-clos-128-16": ("clos(128,16)", 144, 2048, 128),
    }
    c12_topo_present = [k for k in c12_topo_meta if k in data]
    if c12_topo_present:
        lines += [
            "## Campaign 12D — RoCEv2 Hardware-Budget Topology Showdown (`Goodput/Switch`, `Goodput/Link`, `Goodput/Host`)",
            "",
            "| Fabric | Switches | Links | Hosts | Strategy | Pattern | Workload | Treatment | Goodput (Mbps) | Mbps/Switch | Mbps/Link | Mbps/Host | Peak Util | Seq NAKs |",
            "| --- | ---: | ---: | ---: | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for cname in c12_topo_present:
            fname, sw, lnk, hosts = c12_topo_meta[cname]
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (
                    row["strategy"],
                    row["pattern"],
                    row["workload"],
                    row["treatment"],
                )
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                nak_m, _ = mean_std(
                    [
                        (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                        for r in rows
                    ]
                )
                strat, pat, wl, tr = key
                lines.append(
                    f"| {fname} | {sw} | {lnk} | {hosts} | {strat} | {pat} | {wl} | {tr} | "
                    f"{gm:.1f} | {gm / sw:.2f} | {gm / lnk:.2f} | {gm / hosts:.2f} | {um:.3f} | {nak_m:.0f} |"
                )
        lines.append("")

    # Campaign 13: Equivalent-Cost (Iso-Optics / Iso-Port / CapEx) RoCEv2 Showdown (8 -> 16 Nodes)
    # Reference 400G RoCEv2 BoM:
    #   Modular CapEx ($k) = 2.0 * switches + 0.4 * active_ports + 1.6 * fabric_links + 0.4 * hosts
    #   Uniform-SKU CapEx ($k, 16-port commodity box @ $8k) = 8.0 * switches + 1.6 * fabric_links + 0.4 * hosts
    c13_meta = {
        "campaign-13-isocost-sp-8-d4": (
            "8h / 16L",
            "regular(8,4)",
            8,
            16,
            8,
            "5p (1 host + 4 fab)",
        ),
        "campaign-13-isocost-clos-8-2": (
            "8h / 16L",
            "clos(8,2)",
            10,
            16,
            8,
            "3p leaf / 8p spine",
        ),
        "campaign-13-isocost-sp-8-d6": (
            "8h / 24L",
            "regular(8,6)",
            8,
            24,
            8,
            "7p (1 host + 6 fab)",
        ),
        "campaign-13-isocost-clos-8-3": (
            "8h / 24L",
            "clos(8,3)",
            11,
            24,
            8,
            "4p leaf / 8p spine",
        ),
        "campaign-13-isocost-fattree-k4": (
            "8h / 32L (3-tier)",
            "fat-tree k=4",
            20,
            32,
            8,
            "4p (edge 3, agg/core 4)",
        ),
        "campaign-13-isocost-sp-16-d4": (
            "16h / 32L",
            "regular(16,4)",
            16,
            32,
            16,
            "5p (1 host + 4 fab)",
        ),
        "campaign-13-isocost-clos-16-2": (
            "16h / 32L",
            "clos(16,2)",
            18,
            32,
            16,
            "3p leaf / 16p spine",
        ),
        "campaign-13-isocost-sp-16-d6": (
            "16h / 48L",
            "regular(16,6)",
            16,
            48,
            16,
            "7p (1 host + 6 fab)",
        ),
        "campaign-13-isocost-clos-16-3": (
            "16h / 48L",
            "clos(16,3)",
            19,
            48,
            16,
            "4p leaf / 16p spine",
        ),
        "campaign-13-isocost-sp-16-d8": (
            "16h / 64L",
            "regular(16,8)",
            16,
            64,
            16,
            "9p (1 host + 8 fab)",
        ),
        "campaign-13-isocost-clos-16-4": (
            "16h / 64L",
            "clos(16,4)",
            20,
            64,
            16,
            "5p leaf / 16p spine",
        ),
    }

    def c13_capex_k(sw, lnk, hosts):
        ports = hosts + 2 * lnk
        mod_k = 2.0 * sw + 0.4 * ports + 1.6 * lnk + 0.4 * hosts
        box_k = 8.0 * sw + 1.6 * lnk + 0.4 * hosts
        return ports, mod_k, box_k

    c13_present = [k for k in c13_meta if k in data]
    if c13_present:
        lines += [
            "## Campaign 13A — Same-Cable & Illustrative CapEx Bill of Materials (`8` & `16` Hosts, Linux `rdma_rxe` KVM)",
            "",
            "Same-cable physical identity: at every matched `(H, L)` tier, `regular(H, 2k)` uses **identical fabric cables (`Hk`), transceivers (`2Hk`), and total active switch ports (`H + 2Hk`)** as `clos(H, k)` while eliminating **`k` spine switches**. "
            "Illustrative 400G reference CapEx (cheaper DACs/optics vs. pricier long-reach optics shift the box-vs-cable mix): Modular = `$2.0k/switch + $0.4k/port + $1.6k/fabric-cable(2×optics) + $0.4k/host-DAC`; "
            "Uniform-Box = `$8.0k/switch + $1.6k/fabric-cable + $0.4k/host-DAC`.",
            "",
            "| Budget Tier | Fabric | Switches (Spines) | Ports / Switch | Cables (`2×` Optics) | Active Ports | Modular CapEx (`$k`) | Uniform-Box CapEx (`$k`) |",
            "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |",
        ]
        for cname in c13_present:
            tier, fname, sw, lnk, hosts, p_desc = c13_meta[cname]
            ports, mod_k, box_k = c13_capex_k(sw, lnk, hosts)
            spines = sw - hosts
            lines.append(
                f"| {tier} | {fname} | {sw} ({spines}) | {p_desc} | {lnk} ({2 * lnk}) | {ports} | "
                f"${mod_k:.1f}k | ${box_k:.1f}k |"
            )
        lines.append("")

        # Paired head-to-head table across the 5 exact iso-cable tiers
        c13_pairs = [
            ("8h / 16L", "campaign-13-isocost-clos-8-2", "campaign-13-isocost-sp-8-d4"),
            ("8h / 24L", "campaign-13-isocost-clos-8-3", "campaign-13-isocost-sp-8-d6"),
            (
                "16h / 32L",
                "campaign-13-isocost-clos-16-2",
                "campaign-13-isocost-sp-16-d4",
            ),
            (
                "16h / 48L",
                "campaign-13-isocost-clos-16-3",
                "campaign-13-isocost-sp-16-d6",
            ),
            (
                "16h / 64L",
                "campaign-13-isocost-clos-16-4",
                "campaign-13-isocost-sp-16-d8",
            ),
        ]
        active_pairs = [
            (tier, ck, sk) for tier, ck, sk in c13_pairs if ck in data and sk in data
        ]
        if active_pairs:
            lines += [
                "## Campaign 13B — Paired Same-Cable Head-to-Head (`SprayPoint` vs. `Clos` in Linux `rdma_rxe` KVM)",
                "",
                "Performance-per-dollar (`Mbps/$10k Box`) is computed strictly from **measured wall-clock goodput (`Mbps`) divided by Uniform-Box CapEx (`$10k` units)**: `(SprayPoint Mbps / SprayPoint Box $) / (Clos Mbps / Clos Box $)`.",
                "",
                "| Tier | Pattern / Workload | Treatment | `Clos` Goodput / Metric | `Expander + ECMP` | `SprayPoint (adp)` | `SprayPoint / Clos` | `SprayPoint` vs `Clos` (`Mbps/$10k` Box) |",
                "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
            ]
            for tier, ck, sk in active_pairs:
                _, c_name, c_sw, c_lnk, c_h, _ = c13_meta[ck]
                _, s_name, s_sw, s_lnk, s_h, _ = c13_meta[sk]
                _, _, c_box_k = c13_capex_k(c_sw, c_lnk, c_h)
                _, _, s_box_k = c13_capex_k(s_sw, s_lnk, s_h)

                def _index_rows(cname):
                    by_k = defaultdict(list)
                    for row in data[cname]["measurements"]:
                        if row["label"].startswith("overhead-"):
                            continue
                        by_k[
                            (
                                row["strategy"],
                                row["pattern"],
                                row["workload"],
                                row["treatment"],
                            )
                        ].append(row)
                    return by_k

                c_map = _index_rows(ck)
                s_map = _index_rows(sk)
                cell_keys = sorted(
                    {(pat, wl, tr) for (_, pat, wl, tr) in c_map}
                    & {(pat, wl, tr) for (_, pat, wl, tr) in s_map}
                )
                for pat, wl, tr in cell_keys:
                    c_rows = c_map.get(("spf_ecmp", pat, wl, tr), [])
                    e_rows = s_map.get(("spf_ecmp", pat, wl, tr), [])
                    sp_rows = s_map.get(("spraypoint_adp", pat, wl, tr), [])
                    if not c_rows or not sp_rows:
                        continue
                    cg, _ = mean_std(
                        [r["transport"]["received_bps"] / 1e6 for r in c_rows]
                    )
                    eg, _ = mean_std(
                        [r["transport"]["received_bps"] / 1e6 for r in e_rows]
                    )
                    sg, _ = mean_std(
                        [r["transport"]["received_bps"] / 1e6 for r in sp_rows]
                    )
                    c_eff = cg / (c_box_k / 10.0)
                    s_eff = sg / (s_box_k / 10.0)
                    if wl == "roce-allreduce-ring":
                        cb, _ = mean_std(
                            [r["transport"].get("ring_barrier_ms", 0.0) for r in c_rows]
                        )
                        eb, _ = mean_std(
                            [r["transport"].get("ring_barrier_ms", 0.0) for r in e_rows]
                        )
                        sb, _ = mean_std(
                            [
                                r["transport"].get("ring_barrier_ms", 0.0)
                                for r in sp_rows
                            ]
                        )
                        c_str = f"{cg:.1f}M ({cb:.0f}ms)"
                        e_str = f"{eg:.1f}M ({eb:.0f}ms)"
                        s_str = f"{sg:.1f}M ({sb:.0f}ms)"
                        ratio = (cb / sb) if sb > 0 else 0.0
                        r_str = f"{ratio:.2f}× faster"
                    elif wl == "roce-moe-alltoall":
                        cb, _ = mean_std(
                            [r["transport"].get("moe_barrier_ms", 0.0) for r in c_rows]
                        )
                        eb, _ = mean_std(
                            [r["transport"].get("moe_barrier_ms", 0.0) for r in e_rows]
                        )
                        sb, _ = mean_std(
                            [r["transport"].get("moe_barrier_ms", 0.0) for r in sp_rows]
                        )
                        c_str = f"{cg:.1f}M ({cb:.0f}ms)"
                        e_str = f"{eg:.1f}M ({eb:.0f}ms)"
                        s_str = f"{sg:.1f}M ({sb:.0f}ms)"
                        ratio = (cb / sb) if sb > 0 else 0.0
                        r_str = f"{ratio:.2f}× faster"
                    elif wl == "roce-mixed-fct":
                        cp99, _ = mean_std(
                            [r["transport"].get("mice_fct_p99_ms", 0.0) for r in c_rows]
                        )
                        ep99, _ = mean_std(
                            [r["transport"].get("mice_fct_p99_ms", 0.0) for r in e_rows]
                        )
                        sp99, _ = mean_std(
                            [
                                r["transport"].get("mice_fct_p99_ms", 0.0)
                                for r in sp_rows
                            ]
                        )
                        c_str = f"{cg:.1f}M (p99 {cp99:.1f}ms)"
                        e_str = f"{eg:.1f}M (p99 {ep99:.1f}ms)"
                        s_str = f"{sg:.1f}M (p99 {sp99:.1f}ms)"
                        ratio = (sg / cg) if cg > 0 else 0.0
                        r_str = f"{ratio:.2f}× goodput"
                    else:
                        c_str = f"{cg:.1f} Mbps"
                        e_str = f"{eg:.1f} Mbps"
                        s_str = f"{sg:.1f} Mbps"
                        ratio = (sg / cg) if cg > 0 else 0.0
                        r_str = f"{ratio:.2f}×"
                    lines.append(
                        f"| {tier} | `{pat}` / `{wl}` | `{tr}` | {c_str} | {e_str} | "
                        f"**{s_str}** | **{r_str}** | {s_eff:.1f} vs {c_eff:.1f} ({(s_eff / c_eff if c_eff > 0 else 0.0):.2f}×/$) |"
                    )
            lines.append("")

        lines += [
            "## Campaign 13C — Full Equivalent-Cost RoCEv2 Measurements (`8` & `16` Hosts, incl. `fat-tree k=4`)",
            "",
            "| Tier | Fabric | Strategy | Pattern | Workload | Treatment | Goodput (Mbps) | Mbps/Switch | Mbps/Cable | Mbps/`$10k` (Mod / Box) | Barrier / Mice p99 | Peak Util | Seq NAKs | Adaptive Decay |",
            "| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | --- | --- | ---: | ---: | --- |",
        ]
        for cname in c13_present:
            tier, fname, sw, lnk, hosts, _ = c13_meta[cname]
            _, mod_k, box_k = c13_capex_k(sw, lnk, hosts)
            groups = defaultdict(list)
            for row in data[cname]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                key = (
                    row["strategy"],
                    row["pattern"],
                    row["workload"],
                    row["treatment"],
                )
                groups[key].append(row)
            for key in sorted(groups):
                rows = groups[key]
                gm, _ = mean_std([r["transport"]["received_bps"] / 1e6 for r in rows])
                um, _ = mean_std([r["links"]["peak_utilization"] for r in rows])
                nak_m, _ = mean_std(
                    [
                        (r["transport"].get("roce_hw") or {}).get("rcvd_seq_err", 0)
                        for r in rows
                    ]
                )
                strat, pat, wl, tr = key
                lat_col = "-"
                if wl == "roce-allreduce-ring":
                    bm, _ = mean_std(
                        [r["transport"].get("ring_barrier_ms", 0.0) for r in rows]
                    )
                    lat_col = f"ring {bm:.0f}ms"
                elif wl == "roce-moe-alltoall":
                    mm, _ = mean_std(
                        [r["transport"].get("moe_barrier_ms", 0.0) for r in rows]
                    )
                    lat_col = f"moe {mm:.0f}ms"
                elif wl == "roce-mixed-fct":
                    p99, _ = mean_std(
                        [r["transport"].get("mice_fct_p99_ms", 0.0) for r in rows]
                    )
                    lat_col = f"p99 {p99:.1f}ms"
                mod_eff = gm / (mod_k / 10.0)
                box_eff = gm / (box_k / 10.0)
                lines.append(
                    f"| {tier} | {fname} | {strat} | {pat} | {wl} | {tr} | "
                    f"{gm:.1f} | {gm / sw:.2f} | {gm / lnk:.2f} | "
                    f"{mod_eff:.1f} / {box_eff:.1f} | {lat_col} | {um:.3f} | "
                    f"{nak_m:.0f} | {fmt_adaptive(rows)} |"
                )
        lines.append("")

    # Campaign 13D: Physical 1-hop Hamiltonian ring vs. wiring-blind sequential ring vs. Clos
    c13_pring_map = [
        (
            "8h / 16L",
            "regular(8,4)",
            "campaign-13-physring-sp-8-d4",
            "campaign-13-isocost-clos-8-2",
        ),
        (
            "8h / 24L",
            "regular(8,6)",
            "campaign-13-physring-sp-8-d6",
            "campaign-13-isocost-clos-8-3",
        ),
        (
            "16h / 32L",
            "regular(16,4)",
            "campaign-13-physring-sp-16-d4",
            "campaign-13-isocost-clos-16-2",
        ),
        (
            "16h / 48L",
            "regular(16,6)",
            "campaign-13-physring-sp-16-d6",
            "campaign-13-isocost-clos-16-3",
        ),
        (
            "16h / 64L",
            "regular(16,8)",
            "campaign-13-physring-sp-16-d8",
            "campaign-13-isocost-clos-16-4",
        ),
    ]
    c13_pring_present = [x for x in c13_pring_map if x[2] in data]
    if c13_pring_present:
        lines += [
            "## Campaign 13D — Physical 1-Hop Hamiltonian Ring vs. Wiring-Blind Ring (`roce-allreduce-ring`, Linux `rdma_rxe` KVM)",
            "",
            "| Tier | Fabric | Selected 1-Hop Physical Cycle | Strategy | Treatment | Wiring-Blind `ring` | `physical-ring` (1-Hop Cables) | Same-Cable `Clos` (`ring`) | `physical-ring` vs `Clos` |",
            "| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |",
        ]
        for tier, fname, pk, ck in c13_pring_present:
            cyc = (data[pk].get("verification") or {}).get("physical_ring") or []
            cyc_str = (
                "→".join(str(x) for x in (cyc + [cyc[0]])) if cyc else "-"
            )
            p_groups = defaultdict(list)
            for row in data[pk]["measurements"]:
                if row["label"].startswith("overhead-"):
                    continue
                p_groups[(row["strategy"], row["pattern"], row["treatment"])].append(
                    row
                )
            c_groups = defaultdict(list)
            if ck in data:
                for row in data[ck]["measurements"]:
                    if row["label"].startswith("overhead-"):
                        continue
                    c_groups[
                        (row["strategy"], row["pattern"], row["treatment"])
                    ].append(row)
            treatments = sorted({tr for (_, _, tr) in p_groups})
            for strat in ["spf_ecmp", "spraypoint_adp"]:
                for tr in treatments:
                    b_rows = p_groups.get((strat, "ring", tr), [])
                    h_rows = p_groups.get((strat, "physical-ring", tr), [])
                    c_rows = c_groups.get(("spf_ecmp", "ring", tr), [])
                    if not b_rows or not h_rows:
                        continue
                    bg, _ = mean_std(
                        [r["transport"]["received_bps"] / 1e6 for r in b_rows]
                    )
                    bb, _ = mean_std(
                        [r["transport"].get("ring_barrier_ms", 0.0) for r in b_rows]
                    )
                    hg, _ = mean_std(
                        [r["transport"]["received_bps"] / 1e6 for r in h_rows]
                    )
                    hb, _ = mean_std(
                        [r["transport"].get("ring_barrier_ms", 0.0) for r in h_rows]
                    )
                    if c_rows:
                        cg, _ = mean_std(
                            [r["transport"]["received_bps"] / 1e6 for r in c_rows]
                        )
                        cb, _ = mean_std(
                            [
                                r["transport"].get("ring_barrier_ms", 0.0)
                                for r in c_rows
                            ]
                        )
                        c_str = f"{cg:.1f}M ({cb:.0f}ms)"
                        vs_str = f"{(cb / hb if hb > 0 else 0.0):.2f}× barrier ({(hg / cg if cg > 0 else 0.0):.2f}× goodput)"
                    else:
                        c_str = "-"
                        vs_str = "-"
                    lines.append(
                        f"| {tier} | {fname} | `{cyc_str}` | `{strat}` | `{tr}` | "
                        f"{bg:.1f}M ({bb:.0f}ms) | **{hg:.1f}M ({hb:.0f}ms)** | {c_str} | **{vs_str}** |"
                    )
        lines.append("")

    report_path.write_text("\n".join(lines) + "\n")
    print(f"wrote {report_path} ({len(data)} campaigns)")


if __name__ == "__main__":
    out_dir = Path(sys.argv[1])
    report_path = (
        Path(sys.argv[2]) if len(sys.argv) > 2 else out_dir / "CAMPAIGN_REPORT.md"
    )
    write_report(out_dir, report_path)

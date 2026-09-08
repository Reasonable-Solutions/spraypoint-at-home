"""Standalone exact selection accelerator. Never writes into the campaign.

The original comparison and selection routines are used unchanged. A persistent
content-addressed cache stores only fully validated measurement summaries.
"""

import argparse
import gzip
import hashlib
import json
import multiprocessing
import sqlite3
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "analysis"))
import regime_campaign as original


def digest_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def identity():
    files = sorted((ROOT / "experiments/selection").glob("*.py"))
    files += [
        ROOT / "analysis" / f"{name}.py"
        for name in [
            "regime_campaign",
            "regime_protocol",
            "regime_statistics",
            "allocation_replication",
            "joint_maximum_campaign",
        ]
    ]
    return {str(p.relative_to(ROOT)): original.base.sha(p) for p in files}


def stamp(path):
    s = path.stat()
    return s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


class Store:
    def __init__(self, out, database):
        self.out = Path(out)
        self.db = sqlite3.connect(database, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS summaries (key TEXT PRIMARY KEY, value BLOB NOT NULL, digest TEXT NOT NULL)"
        )
        self.local = {}
        self.jobs = {}
        self.hashes = {}
        self.counts = defaultdict(int)

    def close(self):
        self.db.close()

    def job(self, job):
        path = original.job_path(self.out, job)
        if path not in self.jobs:
            before = stamp(path)
            raw = path.read_bytes()
            if stamp(path) != before:
                raise ValueError("job changed while reading")
            result = json.loads(gzip.decompress(raw))
            if original.encoded(result["job"]) != original.encoded(job):
                raise ValueError("job metadata changed")
            self.hashes[str(path.relative_to(self.out))] = digest_bytes(raw)
            self.jobs[path] = (before, result)
        before, result = self.jobs[path]
        if stamp(path) != before:
            raise ValueError("job changed during selection")
        return result

    def summary(self, relative):
        path = self.out / relative
        if path in self.local:
            before, value = self.local[path]
            if stamp(path) != before:
                raise ValueError("measurement changed during selection")
            self.counts["memory_hits"] += 1
            return value
        before = stamp(path)
        raw = path.read_bytes()
        if stamp(path) != before:
            raise ValueError("measurement changed while reading")
        key = digest_bytes(raw)
        cached = self.db.execute(
            "SELECT value, digest FROM summaries WHERE key=?", (key,)
        ).fetchone()
        if cached:
            payload, digest = cached
            if digest_bytes(payload) != digest:
                raise ValueError("summary cache integrity failure")
            value = json.loads(gzip.decompress(payload))
            self.counts["disk_hits"] += 1
        else:
            saved = json.loads(gzip.decompress(raw))
            requests = [
                {"case": w, "sampling": saved["sampling"]} for w in saved["workloads"]
            ]
            # Full original validation on every new content hash, not a shortcut.
            summaries = original.compact_summary(saved["records"], requests)
            value = {
                "workload_digests": list(
                    map(original.protocol.digest, saved["workloads"])
                ),
                "workloads": [
                    {
                        "header": {
                            "forwarding_digest": s["header"]["forwarding_digest"]
                        },
                        "expected_peak": s["expected_peak"],
                        "capacity_cost": s["capacity_cost"],
                        **{
                            mode: {k: s[mode][k] for k in ["seeds", "peaks"]}
                            for mode in ["hash", "independent"]
                        },
                    }
                    for s in summaries
                ],
            }
            payload = gzip.compress(original.encoded(value), mtime=0)
            with self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO summaries VALUES (?, ?, ?)",
                    (key, payload, digest_bytes(payload)),
                )
            self.counts["built"] += 1
        self.local[path] = (before, value)
        return value

    def expanded(self, job):
        result = self.job(job)
        if result["status"] != "supported":
            return result
        value = self.summary(result["measurement"])
        if value["workload_digests"] != result["workload_digests"]:
            raise ValueError("archived measurement alias changed demands")
        if any(
            w["header"]["forwarding_digest"] != result["forwarding_digest"]
            for w in value["workloads"]
        ):
            raise ValueError("archived measurement alias changed FIB")
        return result | {"workloads": value["workloads"]}

    def rows(self, jobs):
        rows = []
        for job in jobs:
            # Preserve original baseline validation even for unsupported cases.
            a = self.expanded(job)
            b = self.expanded(original.baseline_job(job))
            rows.append(
                {
                    "cohort": "discovery",
                    "parameter": job["parameter"],
                    "state": job["state"],
                    "ratios": original.stats.comparison(a, b),
                }
            )
        return rows


def graph_task(args):
    out, database, config, key, row = args
    start = time.monotonic()
    store = Store(out, database)
    try:
        jobs = list(original.jobs(config, {key: row}, "discovery"))
        rows = store.rows(j for j in jobs if j["routing"] == "spraypoint")
        # Original selection hashes ALL discovery jobs, including SPF-single.
        for job in jobs:
            path = original.job_path(Path(out), job)
            relative = str(path.relative_to(out))
            if relative not in store.hashes:
                store.hashes[relative] = original.base.sha(path)
        return {
            "graph": key,
            "stratum": row["stratum"],
            "rows": rows,
            "hashes": store.hashes,
            "counts": dict(store.counts),
            "seconds": time.monotonic() - start,
        }
    finally:
        store.close()


def finish(config, catalog, groups, hashes):
    strata = {}
    for key, rows in sorted(groups.items()):
        members = [
            r
            for r in catalog.values()
            if r["stratum"] == key
            and r["cohort"] == "discovery"
            and r["status"] == "generated"
        ]
        complete = len(members) == config["discovery_lineages"] and len(
            {r["shape"] for r in members}
        ) == len(members)
        strata[key] = (
            original.stats.select(
                rows, config["discovery_lineages"] * config["routing_seeds"] * 4
            )
            if complete
            else {
                "selected": None,
                "reason": "insufficient distinct discovery shapes",
                "candidates": [],
            }
        )
    for r in catalog.values():
        strata.setdefault(
            r["stratum"],
            {"selected": None, "reason": "infeasible graph cell", "candidates": []},
        )
    return {
        "version": 1,
        "strata": strata,
        "discovery_jobs_digest": original.protocol.digest(hashes),
    }


def select(out, config, catalog, database, workers):
    # Initialize schema before concurrent workers start.
    Store(out, database).close()
    tasks = [
        (out, database, config, key, row)
        for key, row in sorted(catalog.items())
        if row["status"] == "generated" and row["cohort"] == "discovery"
    ]
    groups, hashes, counts = defaultdict(list), {}, defaultdict(int)
    timings = []
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        for i, result in enumerate(
            pool.map(graph_task, tasks, buffersize=2 * workers), 1
        ):
            groups[result["stratum"]].extend(result["rows"])
            hashes.update(result["hashes"])
            for k, v in result["counts"].items():
                counts[k] += v
            timings.append({k: result[k] for k in ["graph", "seconds", "counts"]})
            print(
                json.dumps(
                    {
                        "graphs_done": i,
                        "graphs_total": len(tasks),
                        "last": result["graph"],
                        "counts": dict(counts),
                    }
                ),
                flush=True,
            )
    return finish(config, catalog, groups, hashes), {
        "counts": dict(counts),
        "graphs": timings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=2, choices=range(1, 5))
    parser.add_argument(
        "--cache", type=Path, default=ROOT / "target/selection-cache-v1"
    )
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    out = args.campaign.resolve()
    config, catalog = original.frozen(out, out / "bin/spraypoint-experiments")
    source = identity()
    namespace = original.protocol.digest(
        {"sources": source, "python": sys.version, "numpy": original.np.__version__}
    )
    args.cache.mkdir(parents=True, exist_ok=True)
    args.output.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    result, evidence = select(
        out, config, catalog, args.cache / f"{namespace}.sqlite", args.workers
    )
    original.frozen(out, out / "bin/spraypoint-experiments")
    if source != identity():
        raise ValueError("selector source changed during execution")
    original.write(args.output / "selection.json", result)
    report = evidence | {
        "version": 1,
        "sources": source,
        "namespace": namespace,
        "seconds": time.monotonic() - start,
        "workers": args.workers,
        "selection_digest": original.protocol.digest(result),
        "plan_sha256": original.base.sha(out / "plan.json"),
        "reference_equal": None,
    }
    if args.reference is not None:
        report["reference_equal"] = original.read(args.reference) == result
        if not report["reference_equal"]:
            raise ValueError("selection differs from reference")
    original.write(args.output / "report.json", report)
    print(
        json.dumps({k: v for k, v in report.items() if k not in ["sources", "graphs"]}),
        flush=True,
    )


if __name__ == "__main__":
    main()

"""Immutable, checkpointed structural/size campaign; routing remains in Rust.

Large artifacts belong beneath target/. Small protocol and verification evidence
can be published separately. No database, VM or live dataplane mutations.
"""

import argparse
import contextlib
import fcntl
import functools
import gzip
import json
import math
import os
import platform
import shutil
import subprocess
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"

import numpy as np

import allocation_replication as base
import regime_protocol as protocol
import regime_statistics as stats
from joint_maximum_campaign import encoded, read

ROOT = base.ROOT
DEFAULT = Path(__file__).with_name("regime-v1.json")


def write(path, value):
    """Atomic immutable checkpoint. Callers hold a content-key lock if shared."""
    raw = encoded(value)
    raw = gzip.compress(raw, mtime=0) if path.suffix == ".gz" else raw
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError(f"immutable artifact differs: {path}")
        return
    fd, name = tempfile.mkstemp(prefix=".partial-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextlib.contextmanager
def lock(out, key):
    folder = out / "locks"
    folder.mkdir(exist_ok=True)
    with (folder / key).open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def invoke(binary, command, value=None, *args, lines=False):
    call = [
        str(binary),
        command,
        *([] if value is None else ["/dev/stdin"]),
        *map(str, args),
    ]
    output = subprocess.check_output(
        call, input=None if value is None else encoded(value)
    )
    return (
        [json.loads(line) for line in output.splitlines()]
        if lines
        else json.loads(output)
    )


def identity(binary):
    sources = base.source_identity() | {
        str(p.relative_to(ROOT)): base.sha(p)
        for p in sorted((ROOT / "analysis").glob("*regime*.py"))
    }
    nauty = subprocess.run(
        ["labelg", "-help"], capture_output=True, text=True, check=True
    )
    return {
        "sources": sources,
        "binary_sha256": base.sha(binary),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "scipy": __import__("scipy").__version__,
        "nauty": (nauty.stdout + nauty.stderr).splitlines()[:5],
    }


def frozen(out, binary=None):
    plan = read(out / "plan.json")
    config = read(out / "protocol.json")
    protocol.validate(config)
    if protocol.digest(config) != plan["protocol_digest"]:
        raise ValueError("protocol changed")
    for path, sha in plan["inputs"].items():
        if base.sha(out / path) != sha:
            raise ValueError(f"frozen input changed: {path}")
    for path, sha in plan["origins"].items():
        if base.sha(ROOT / path) != sha:
            raise ValueError(f"origin changed: {path}")
    if binary is not None and identity(binary) != plan["implementation"]:
        raise ValueError("implementation changed after freeze")
    return config, read(out / "catalog.json.gz")


def plan(args):
    config = read(args.config)
    if args.smoke:
        config = protocol.smoke(config)
    protocol.validate(config)
    out = args.directory
    out.mkdir(parents=True, exist_ok=False)
    (out / "bin").mkdir()
    shutil.copy2(args.binary, out / "bin/spraypoint-experiments")
    write(out / "protocol.json", config)  # Before any generated topology/outcome.
    origins, historical = {}, []
    for path in sorted((ROOT / "docs/sweeps").glob("*/graphs/*.json*")):
        if path.suffix not in [".json", ".gz"]:
            continue
        value = read(path)
        graph = value.get("graph", value)
        if isinstance(graph, dict) and "nodes" in graph and "edges" in graph:
            historical.append(graph)
            origins[str(path.relative_to(ROOT))] = base.sha(path)
    historical_shapes = (
        set(invoke(args.binary, "canonical-shapes", historical))
        if historical
        else set()
    )
    catalog, successful, ids = {}, [], []
    for n in config["sizes"]:
        for d in config["degrees"]:
            if d >= n or n * d % 2:
                continue
            for cohort in ["discovery", "validation"]:
                for i in range(config[f"{cohort}_lineages"]):
                    lineage = f"n{n}-d{d}-{cohort}-{i}"
                    generated = invoke(
                        args.binary,
                        "controlled-graphs",
                        None,
                        "--n",
                        n,
                        "--degree",
                        d,
                        "--seed",
                        protocol.seed(config, "graph", lineage),
                    )
                    if [v["family"] for v in generated] != protocol.FAMILIES:
                        raise ValueError("generator treatment order changed")
                    for row in generated:
                        key = f"{lineage}-{row['family']}"
                        spec = {
                            k: row[k]
                            for k in [
                                "family",
                                "seed",
                                "n",
                                "degree",
                                "proposals",
                                "accepted",
                                "generator_version",
                            ]
                        } | {
                            "cohort": cohort,
                            "lineage": lineage,
                            "stratum": f"n{n}-d{d}-{row['family']}",
                        }
                        if "Err" in row["graph"]:
                            catalog[key] = spec | {
                                "status": "infeasible",
                                "reason": row["graph"]["Err"],
                            }
                            continue
                        graph = row["graph"]["Ok"]
                        g = protocol.network(graph)
                        if len(g) != n or any(v != d for _, v in g.degree()):
                            raise ValueError("generator changed n/degree")
                        path = f"graphs/{protocol.digest(graph)}.json.gz"
                        write(out / path, graph)
                        catalog[key] = spec | {
                            "status": "generated",
                            "graph": path,
                            "failures": protocol.failures(
                                graph, protocol.seed(config, "failure", key)
                            ),
                        }
                        successful.append(graph)
                        ids.append(key)
            print(f"generated n={n} d={d}", flush=True)
    shapes = invoke(args.binary, "canonical-shapes", successful)
    seen, discovery_shapes = {}, set()
    for key, shape in zip(ids, shapes):
        row = catalog[key]
        row["shape"] = shape
        row["shape_engine"] = "nauty-dense"
        row["alias_of"] = seen.get(shape)
        seen.setdefault(shape, key)
        row["historical_shape"] = shape in historical_shapes
        if row["cohort"] == "discovery":
            discovery_shapes.add(shape)
    leaking = {
        r["lineage"]
        for r in catalog.values()
        if r["status"] == "generated"
        and r["cohort"] == "validation"
        and (r["shape"] in discovery_shapes or r["historical_shape"])
    }
    for row in catalog.values():
        if row["status"] == "generated":
            row["heldout_eligible"] = (
                row["cohort"] == "validation" and row["lineage"] not in leaking
            )
    write(out / "catalog.json.gz", catalog)
    references = {}
    for name, family, n, degree in [
        ("two-router", "two-router", 2, 1),
        ("diamond", "routing-diamond", 4, 2),
        ("ring8", "ring", 8, 2),
        ("complete4", "complete", 4, 3),
        ("complete8", "complete", 8, 7),
        ("clos6", "clos", 4, 2),
    ]:
        fixture = invoke(
            args.binary,
            "generate",
            None,
            "--family",
            family,
            "--n",
            n,
            "--degree",
            degree,
            "--seed",
            protocol.seed(config, "reference", name),
        )
        graph = fixture["graph"]
        path = f"graphs/{protocol.digest(graph)}.json.gz"
        write(out / path, graph)
        references[name] = {
            "status": "generated",
            "graph": path,
            "family": name,
            "degree": max(v for _, v in protocol.network(graph).degree()),
            "n": len(graph["nodes"]),
            "cohort": "reference",
            "lineage": f"reference-{name}",
            "stratum": f"reference-{name}",
            "heldout_eligible": False,
            "shape": invoke(args.binary, "canonical-shapes", [graph])[0],
            "failures": protocol.failures(
                graph, protocol.seed(config, "reference-failure", name)
            ),
        }
    write(out / "references.json.gz", references)
    census = ROOT / "docs/sweeps/small-v1/manifest.json"
    if census.exists():
        origins[str(census.relative_to(ROOT))] = base.sha(census)
    total = sum(
        len(protocol.parameters(config, r["degree"]))
        * config["routing_seeds"]
        * 4
        * config["workloads"]
        * config["draws_per_mode"]
        * 2
        for r in catalog.values()
        if r["status"] == "generated"
    )
    write(
        out / "plan.json",
        {
            "version": 1,
            "protocol_digest": protocol.digest(config),
            "implementation": identity(args.binary),
            "revision": subprocess.check_output(
                [
                    "jj",
                    "--ignore-working-copy",
                    "log",
                    "--no-graph",
                    "-r",
                    "@",
                    "-T",
                    'change_id ++ " " ++ commit_id',
                ],
                text=True,
            ),
            "origins": origins,
            "inputs": {
                str(p.relative_to(out)): base.sha(p)
                for p in sorted(out.rglob("*"))
                if p.is_file()
            },
            "maximum_primary_spraypoint_realizations": total,
            "invalid_parameters": "automatic depth with p=1 is invalid and unscheduled; strict depth zero remains explicit Invalid",
            "historical_scope": "all docs/sweeps/*/graphs/*.json[.gz] fixtures; not a claim of novelty against every historical case",
            "replication": "one frozen graph-generation attempt per lineage, internal generator budgets fixed; aliases/shortfalls retained, never replaced from routing outcomes",
            "reference_policy": "Six named tiny cases at (1,1,0)/(2,2,1), both baselines, separate seeds; descriptive only. Prior tiny census is provenance/context, not new validation data.",
        },
    )
    print(
        json.dumps(
            {
                "slots": len(catalog),
                "generated": len(ids),
                "unique_shapes": len(set(shapes)),
                "maximum_primary_spraypoint_realizations": total,
            }
        ),
        flush=True,
    )


def traffic(out, binary, config, row, profile):
    graph = read(out / row["graph"])
    cases = []
    for i in range(config["workloads"]):
        request = protocol.traffic_request(config, graph, row["cohort"], i, profile)
        key = protocol.digest(request)
        path = out / "traffic" / f"{key}.json.gz"
        with lock(out, key):
            if not path.exists():
                case = invoke(binary, "regime-traffic", request)
                protocol.validate_traffic(case, request)
                write(path, {"request": request, "case": case})
            saved = read(path)
        if saved["request"] != request:
            raise ValueError("traffic request changed")
        protocol.validate_traffic(saved["case"], request)
        cases.append(saved["case"])
    return cases


def jobs(config, catalog, cohort, selections=None, controls=False):
    for key, row in sorted(catalog.items()):
        if row["status"] != "generated" or row["cohort"] != cohort:
            continue
        params = protocol.parameters(config, row["degree"])
        if controls:
            chosen = selections["strata"][row["stratum"]]["selected"]
            params = [
                p for p in params if protocol.param_key(p) in [chosen, "p2-h2-l1"]
            ]
        for profile in protocol.CONTROLS if controls else ["primary"]:
            for routing, tuples in [
                ("spf_ecmp", [(1, 1, 0)]),
                ("spf_single", [(1, 1, 0)]),
                ("spraypoint", params),
            ]:
                for p in tuples:
                    for i in range(
                        config["routing_seeds"] if routing == "spraypoint" else 1
                    ):
                        for state in protocol.STATES:
                            yield {
                                "graph": key,
                                "cohort": cohort,
                                "stratum": row["stratum"],
                                "state": state,
                                "routing": routing,
                                "params": p,
                                "parameter": protocol.param_key(p),
                                "routing_seed": protocol.seed(
                                    config, cohort, "routing", i
                                )
                                if routing == "spraypoint"
                                else 0,
                                "profile": profile,
                            }


def job_path(out, job):
    return out / "jobs" / f"{protocol.digest(job)}.json.gz"


def get_job(out, job):
    result = read(job_path(out, job))
    if encoded(result["job"]) != encoded(job):
        raise ValueError("job metadata changed")
    return result


def compact_summary(rows, requests):
    groups = defaultdict(list)
    for row in rows:
        groups[row["request"]].append(row["record"])
    if set(groups) != set(range(len(requests))):
        raise ValueError("batch observation coverage")
    summaries = []
    for i, request in enumerate(requests):
        records = groups[i]
        header = records[0]
        case = request["case"]
        if header["kind"] != "header" or header["error"] is not None:
            raise ValueError("unexpected batch construction status")
        offered = sum(f["demand"] for f in case["flows"])
        if header["offered_raw"] != offered or header["flow_count"] != len(
            case["flows"]
        ):
            raise ValueError("offered demand mismatch")
        scale = Fraction(**case["demand_scale"])
        summary = {
            "header": header,
            "expected_peak": max(e["mean"] for e in header["edges"]),
            "capacity_cost": math.fsum(e["mean"] for e in header["edges"]),
            "choice_variance_sum": math.fsum(e["variance"] for e in header["edges"]),
        }
        expected = {
            (s["mode"], seed) for s in request["sampling"] for seed in s["seeds"]
        }
        seen = set()
        for s in records[1:]:
            pair = (s["mode"], s["seed"])
            if (
                s["kind"] != "compact_sample"
                or pair in seen
                or pair not in expected
                or s["delivered_raw"] != offered
                or s["hop_work_raw"] < offered
            ):
                raise ValueError("invalid compact sample/delivery")
            seen.add(pair)
            raw = Fraction(**s["peak_raw_utilization"])
            peak = float(raw * scale)
            if not math.isfinite(peak) or peak <= 0 or len(s["loads_digest"]) != 64:
                raise ValueError("invalid compact peak/digest")
            mode = summary.setdefault(
                s["mode"],
                {"seeds": [], "peaks": [], "hop_work": [], "load_digests": []},
            )
            mode["seeds"].append(s["seed"])
            mode["peaks"].append(peak)
            mode["hop_work"].append(s["hop_work_raw"])
            mode["load_digests"].append(s["loads_digest"])
        if seen != expected:
            raise ValueError("missing draws")
        summaries.append(summary)
    return summaries


def run_job(out, binary, config, catalog, job):
    path = job_path(out, job)
    if path.exists():
        return get_job(out, job)
    row = catalog[job["graph"]]
    cases = [
        protocol.materialize(c, job["state"], row["failures"])
        for c in traffic(out, binary, config, row, job["profile"])
    ]
    result = {"job": job, "status": "ineligible_failure"}
    if cases[0] is None:
        write(path, result)
        return result
    for c in cases:
        c.update(
            routing=job["routing"],
            routing_seed=job["routing_seed"],
            policy="bounded-small-v1",
            params={
                "p": job["params"][0],
                "h": job["params"][1],
                "levels": job["params"][2],
                "design_degree": row["degree"],
            },
        )
    demands = [
        {
            "graph": c["graph"],
            "endpoints": c["endpoints"],
            "flows": c["flows"],
            "demand_scale": c["demand_scale"],
        }
        for c in cases
    ]
    result["workload_digests"] = list(map(protocol.digest, demands))
    zero = cases[0] | {
        "flows": [],
        "flow_seed": 0,
        "demand_scale": {"numerator": 0, "denominator": 1},
    }
    ck = protocol.digest(zero)
    cp = out / "constructions" / f"{ck}.json.gz"
    with lock(out, ck):
        if not cp.exists():
            write(
                cp,
                {"case": zero, "summary": invoke(binary, "construction-summary", zero)},
            )
        construction = read(cp)
    if construction["case"] != zero:
        raise ValueError("construction cache identity")
    result["construction"] = str(cp.relative_to(out))
    summary = construction["summary"]
    calc = summary["calculation"]
    if "Err" in calc:
        if job["routing"] != "spraypoint" or calc["Err"]["kind"] != "unsupported":
            raise ValueError(f"unexpected calculator error: {calc}")
        result["status"] = "unsupported"
        result["error"] = calc["Err"]
        write(path, result)
        return result
    fd = calc["Ok"]["forwarding_digest"]
    schedule = protocol.sampling(config, row["cohort"])
    requests = [{"version": 1, "case": c, "sampling": schedule} for c in cases]
    mk = protocol.digest(
        {"forwarding_digest": fd, "workloads": demands, "sampling": schedule}
    )
    mp = out / "measurements" / f"{mk}.json.gz"
    with lock(out, mk):
        if not mp.exists():
            batch = {"version": 1, "compact": True, "requests": requests}
            records = invoke(binary, "realization-batch", batch, lines=True)
            measured = compact_summary(records, requests)
            if any(r["header"]["forwarding_digest"] != fd for r in measured):
                raise ValueError("construction/batch FIB disagreement")
            write(mp, measurement_artifact(fd, demands, schedule, records))
        stored = read(mp)
    if stored["workloads"] != demands or stored["sampling"] != schedule:
        raise ValueError("measurement alias mismatch")
    measured = compact_summary(stored["records"], requests)
    if any(r["header"]["forwarding_digest"] != fd for r in measured):
        raise ValueError("measurement FIB mismatch")
    result |= {
        "status": "supported",
        "measurement": str(mp.relative_to(out)),
        "forwarding_digest": fd,
    }
    write(path, result)
    return result


@functools.lru_cache(maxsize=64)
def measurement_summary(path):
    saved = read(path)
    requests = [{"case": w, "sampling": saved["sampling"]} for w in saved["workloads"]]
    return list(map(protocol.digest, saved["workloads"])), compact_summary(
        saved["records"], requests
    )


def measurement_artifact(fd, demands, schedule, records):
    # Multiple parameter requests can produce one FIB. Never archive whichever
    # request happened to win the cache lock: its case digest is label-specific.
    normalized = []
    for row in records:
        record = dict(row["record"])
        if record["kind"] == "header":
            record.pop("case_digest")
            if "reweighted_from" in record:
                raise ValueError("regime does not install weight overrides")
        normalized.append(row | {"record": record})
    return {
        "version": 1,
        "forwarding_digest": fd,
        "workloads": demands,
        "sampling": schedule,
        "records": normalized,
    }


def expanded(out, result):
    if result["status"] == "supported":
        digests, workloads = measurement_summary(out / result["measurement"])
        if digests != result["workload_digests"]:
            raise ValueError("archived measurement alias changed demands")
        if any(
            w["header"]["forwarding_digest"] != result["forwarding_digest"]
            for w in workloads
        ):
            raise ValueError("archived measurement alias changed FIB")
        result = result | {"workloads": workloads}
    return result


def baseline_job(job):
    return job | {
        "routing": "spf_ecmp",
        "params": (1, 1, 0),
        "parameter": "p1-h1-l0",
        "routing_seed": 0,
    }


def selection(out, config, catalog):
    groups = defaultdict(list)
    for job in jobs(config, catalog, "discovery"):
        if job["routing"] != "spraypoint":
            continue
        result = expanded(out, get_job(out, job))
        baseline = expanded(out, get_job(out, baseline_job(job)))
        groups[job["stratum"]].append(
            {
                "cohort": "discovery",
                "parameter": job["parameter"],
                "state": job["state"],
                "ratios": stats.comparison(result, baseline),
            }
        )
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
            stats.select(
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
        "discovery_jobs_digest": protocol.digest(
            {
                str(job_path(out, j).relative_to(out)): base.sha(job_path(out, j))
                for j in jobs(config, catalog, "discovery")
            }
        ),
    }


def run(args):
    config, catalog = frozen(args.directory, args.binary)
    out = args.directory
    pinned_binary = out / "bin/spraypoint-experiments"
    chosen = None
    if args.command in ["validation", "controls"]:
        chosen = read(out / "selection.json")
        if selection(out, config, catalog) != chosen:
            raise ValueError("selection or discovery evidence changed")
    cohort = "discovery" if args.command in ["discovery", "estimate"] else "validation"
    if args.command == "references":
        catalog = read(out / "references.json.gz")
        config = config | {"profile": "smoke"}
        cohort = "reference"
    tasks = list(jobs(config, catalog, cohort, chosen, args.command == "controls"))
    if args.command == "estimate":
        # Predetermined discovery jobs, not outcome-picked graphs or tuples.
        wanted = {
            config["sizes"][0],
            config["sizes"][-1],
            min(config["sizes"], key=lambda n: abs(n - 64)),
        }
        representatives = {}
        for job in tasks:
            r = catalog[job["graph"]]
            if (
                r["n"] in wanted
                and job["state"] == "intact"
                and job["profile"] == "primary"
                and job["routing"] == "spraypoint"
                and job["parameter"]
                in [
                    "p2-h2-l1",
                    protocol.param_key(protocol.parameters(config, r["degree"])[-1]),
                ]
            ):
                representatives.setdefault(
                    (r["n"], r["degree"], r["family"], job["parameter"]), job
                )
        tasks = list(representatives.values())
    pending = [j for j in tasks if not job_path(out, j).exists()]
    if args.limit_jobs is not None:
        pending = pending[: args.limit_jobs]
    start = time.monotonic()
    observations_before = len(list((out / "measurements").glob("*.json.gz")))
    bytes_before = sum(
        p.stat().st_size for p in (out / "measurements").glob("*.json.gz")
    )
    print(
        json.dumps(
            {
                "phase": args.command,
                "requested_jobs": len(tasks),
                "new_jobs": len(pending),
            }
        ),
        flush=True,
    )
    with ThreadPoolExecutor(max_workers=args.workers or config["workers"]) as pool:
        for i, result in enumerate(
            pool.map(
                lambda j: run_job(out, pinned_binary, config, catalog, j),
                pending,
                buffersize=2 * (args.workers or config["workers"]),
            ),
            1,
        ):
            if i % 10 == 0 or i == len(pending):
                print(
                    f"{args.command}: {i}/{len(pending)} new checkpoints; last={result['status']}",
                    flush=True,
                )
    if args.command == "estimate":
        # Timing is operational evidence, excluded from canonical scientific records.
        evidence = {
            "jobs_completed_now": len(pending),
            "elapsed_seconds": time.monotonic() - start,
            "remaining_jobs": sum(not job_path(out, j).exists() for j in tasks),
            "scientific_grid_unchanged": True,
            "new_measurement_artifacts": len(
                list((out / "measurements").glob("*.json.gz"))
            )
            - observations_before,
            "new_measurement_bytes": sum(
                p.stat().st_size for p in (out / "measurements").glob("*.json.gz")
            )
            - bytes_before,
            "interpretation": "Calibration on predetermined intact discovery representatives, not a deadline prediction or an observed-support estimate for the full grid. Alias reuse and failed-state cost can differ.",
        }
        folder = out / "operations"
        folder.mkdir(exist_ok=True)
        path = folder / f"estimate-{len(list(folder.glob('estimate-*.json'))):04}.json"
        write(path, evidence)
        print(json.dumps(evidence), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "plan",
            "estimate",
            "discovery",
            "select",
            "validation",
            "controls",
            "analyze",
            "check",
            "export",
            "status",
            "references",
            "all",
            "replay-job",
        ],
    )
    parser.add_argument("directory", type=Path)
    parser.add_argument("--config", type=Path, default=DEFAULT)
    parser.add_argument(
        "--binary", type=Path, default=ROOT / "target/release/spraypoint-experiments"
    )
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--workers", type=int)
    parser.add_argument("--limit-jobs", type=int)
    parser.add_argument(
        "--job", help="content-addressed job digest for exact realization replay"
    )
    args = parser.parse_args()
    if args.workers is not None and not 1 <= args.workers <= 16:
        parser.error("workers must be 1..16")
    if args.limit_jobs is not None and args.limit_jobs < 0:
        parser.error("limit must be nonnegative")
    if args.command == "replay-job":
        if (
            args.job is None
            or len(args.job) != 64
            or any(c not in "0123456789abcdef" for c in args.job)
        ):
            parser.error("--job requires a lowercase SHA256 digest")
        config, catalog = frozen(args.directory, args.binary)
        result = read(args.directory / "jobs" / f"{args.job}.json.gz")
        if result["status"] == "ineligible_failure":
            source_catalog = (
                read(args.directory / "references.json.gz")
                if result["job"]["cohort"] == "reference"
                else catalog
            )
            kind = "edge" if result["job"]["state"] == "edge-after" else "node"
            if (
                source_catalog[result["job"]["graph"]]["failures"][kind]["selected"]
                is not None
            ):
                raise ValueError(
                    "ineligible failure record disagrees with physical catalog"
                )
            print("ineligible failure verified; no realization exists")
            return
        args.binary = args.directory / "bin/spraypoint-experiments"
        construction = read(args.directory / result["construction"])
        if result["status"] != "supported":
            if (
                invoke(args.binary, "construction-summary", construction["case"])
                != construction["summary"]
            ):
                raise ValueError("construction replay differs")
        else:
            saved = read(args.directory / result["measurement"])
            requests = [
                {
                    "version": 1,
                    "case": construction["case"] | w,
                    "sampling": saved["sampling"],
                }
                for w in saved["workloads"]
            ]
            records = invoke(
                args.binary,
                "realization-batch",
                {"version": 1, "compact": True, "requests": requests},
                lines=True,
            )
            if (
                measurement_artifact(
                    result["forwarding_digest"],
                    saved["workloads"],
                    saved["sampling"],
                    records,
                )
                != saved
            ):
                raise ValueError("realization replay differs")
        print("job replay identical")
    elif args.command == "all":
        import regime_analysis

        for phase in [
            "estimate",
            "discovery",
            "select",
            "validation",
            "controls",
            "references",
            "analyze",
            "check",
            "export",
        ]:
            print(f"pipeline phase: {phase}", flush=True)
            stage = argparse.Namespace(**(vars(args) | {"command": phase}))
            if phase == "select":
                config, catalog = frozen(args.directory, args.binary)
                write(
                    args.directory / "selection.json",
                    selection(args.directory, config, catalog),
                )
            elif phase in ["analyze", "check", "export"]:
                if (
                    phase == "export"
                    and (args.directory / "parquet/manifest.json").exists()
                ):
                    continue
                regime_analysis.execute(stage)
            else:
                run(stage)
    elif args.command == "plan":
        plan(args)
    elif args.command == "select":
        config, catalog = frozen(args.directory, args.binary)
        write(
            args.directory / "selection.json",
            selection(args.directory, config, catalog),
        )
    elif args.command in ["analyze", "check", "export", "status"]:
        import regime_analysis

        regime_analysis.execute(args)
    else:
        run(args)


if __name__ == "__main__":
    main()

"""Archive-only regime maps, graph features, verification and Parquet export."""

import json
import math
from collections import Counter, defaultdict

import networkx as nx
import numpy as np
import scipy.linalg

import regime_campaign as campaign
import regime_protocol as protocol
import regime_statistics as stats
from joint_maximum_campaign import encoded, read


def structural_features(graph):
    """Routing-independent metrics; spectral values carry an explicit residual."""
    g = protocol.network(graph)
    ids = sorted(g)
    n = len(ids)
    degrees = np.array([g.degree(i) for i in ids], dtype=float)
    adjacency = nx.to_numpy_array(g, nodelist=ids, dtype=float)
    laplacian = np.eye(n) - adjacency / np.sqrt(np.outer(degrees, degrees))
    values, vectors = scipy.linalg.eigh(laplacian, driver="evr")
    residual = float(np.max(np.abs(laplacian @ vectors - vectors * values)))
    if residual > 1e-9 or values[0] < -1e-9 or values[-1] > 2 + 1e-9:
        raise ValueError("spectral residual/range")
    distances = dict(nx.all_pairs_shortest_path_length(g))
    flat = [d for a, row in distances.items() for b, d in row.items() if a != b]
    between = nx.edge_betweenness_centrality(g, normalized=True)
    overlaps = []
    residual_components = []
    for a in ids:
        for b in sorted(g[a]):
            if a < b:
                aa, bb = set(g[a]) - {b}, set(g[b]) - {a}
                overlaps.append(len(aa & bb) / len(aa | bb) if aa | bb else 0.0)
        remaining = g.subgraph(set(ids) - {a} - set(g[a]))
        residual_components.append(nx.number_connected_components(remaining))
    # Deterministic spectral sweep gives explicit conductance upper-bound witnesses,
    # not an exact expansion value or a claim that the planted cut is minimum.
    order = sorted(range(n), key=lambda i: (float(vectors[i, 1]), ids[i]))
    cut_profiles = []
    for k in sorted({max(1, n // 4), n // 2}):
        chosen = {ids[i] for i in order[:k]}
        cut = sum((a in chosen) != (b in chosen) for a, b in g.edges())
        volume = sum(g.degree(a) for a in chosen)
        cut_profiles.append(
            {
                "nodes": sorted(chosen),
                "cut_edges": cut,
                "conductance_upper_bound": cut
                / min(volume, 2 * g.number_of_edges() - volume),
            }
        )
    return {
        "n": n,
        "mean_degree": float(degrees.mean()),
        "density": nx.density(g),
        "diameter": max(flat),
        "mean_distance": float(np.mean(flat)),
        "edge_connectivity": nx.edge_connectivity(g),
        "normalized_laplacian_lambda2": float(values[1]),
        "spectral_residual": residual,
        "max_edge_betweenness": max(between.values()),
        "mean_neighbor_jaccard": float(np.mean(overlaps)),
        "mean_residual_components": float(np.mean(residual_components)),
        "distance_histogram": dict(sorted(Counter(flat).items())),
        "cut_profiles": cut_profiles,
        "spectral_method": "scipy-eigh-evr; sign/tied eigenvectors may change witness, not its verified cut value",
    }


def scores(out, binary, graph, run):
    key = protocol.digest(graph)
    path = out / "scores" / f"{key}.json.gz"
    if run and not path.exists():
        # Existing exact library scores keep explicit unavailable budgets/overflow.
        exact = campaign.invoke(binary, "score", graph, "--subset-max-n", 16)
        campaign.write(
            path,
            {
                "graph_digest": key,
                "core": exact,
                "features": structural_features(graph),
            },
        )
    saved = read(path)
    if saved["graph_digest"] != key:
        raise ValueError("graph-score key mismatch")
    return saved["features"]


def data_row(out, job, catalog):
    result = campaign.expanded(out, campaign.get_job(out, job))
    baseline = campaign.expanded(out, campaign.get_job(out, campaign.baseline_job(job)))
    ratios = stats.comparison(result, baseline)
    spec = catalog[job["graph"]]
    return (
        {
            "job": job,
            "lineage": spec["lineage"],
            "shape": spec["shape"],
            "heldout_eligible": spec["heldout_eligible"],
            "status": result["status"],
            "ratios": ratios,
        },
        result,
        baseline,
    )


def finite_regime(entries, config, catalog, stratum, parameter):
    chosen = [(r, a, b) for r, a, b in entries if r["job"]["parameter"] == parameter]
    graphs = [
        (k, r)
        for k, r in catalog.items()
        if r["stratum"] == stratum
        and r["cohort"] == "validation"
        and r["status"] == "generated"
    ]
    expected = (
        config["validation_lineages"] * config["routing_seeds"] * len(protocol.STATES)
    )
    coverage = (
        len(graphs) == config["validation_lineages"]
        and all(r["heldout_eligible"] for _, r in graphs)
        and len({r["shape"] for _, r in graphs}) == len(graphs)
    )
    supported = len(chosen) == expected and all(
        r["status"] == "supported" for r, _, _ in chosen
    )
    result = {
        "parameter": parameter,
        "requested_jobs": expected,
        "observed_jobs": len(chosen),
        "supported_jobs": sum(r["status"] == "supported" for r, _, _ in chosen),
        "independent_graph_coverage": coverage,
        "robust": False,
    }
    if not coverage:
        return result | {"classification": "insufficient_independent_graphs"}
    if not supported:
        return result | {"classification": "unsupported_or_incomplete"}
    a, b = [], []
    for _, spray, spf in chosen:
        for sa, sb in zip(spray["workloads"], spf["workloads"]):
            if sa["hash"]["seeds"] != sb["hash"]["seeds"]:
                raise ValueError("unpaired hash schedule")
            a.append(sa["hash"]["peaks"])
            b.append(sb["hash"]["peaks"])
    bootstrap = stats.simultaneous_upper(
        a,
        b,
        config["bootstrap_replicates"],
        protocol.seed(config, "bootstrap", stratum, parameter),
    )
    robust = max(bootstrap["upper"]) <= config["practical_ratio"]
    observed = bootstrap["ratios"]
    classification = (
        "robust"
        if robust
        else "inconclusive_margin"
        if max(observed) <= 0.95
        else "mixed"
        if min(observed) < 1 < max(observed)
        else "not_practically_robust"
    )
    return result | {
        "classification": classification,
        "robust": robust,
        "bootstrap": bootstrap,
        "practical_wins": sum(x <= 0.95 for x in observed),
        "ordinary_wins": sum(x < 1 - 1e-9 for x in observed),
    }


def feature_vector(features, job, kind):
    # Degree/density/size are never simultaneously treated as independent inputs.
    base = [
        features["mean_degree"],
        job["params"][0],
        job["params"][1],
        float(job["params"][2] or 0),
        float(job["params"][2] is None),
    ]
    structural = [
        features[k]
        for k in [
            "diameter",
            "mean_distance",
            "edge_connectivity",
            "normalized_laplacian_lambda2",
            "max_edge_betweenness",
            "mean_neighbor_jaccard",
            "mean_residual_components",
        ]
    ]
    if kind in ["size-degree", "combined"]:
        base.append(math.log(features["n"]))
    if kind in ["structure-degree", "combined"]:
        base.extend(structural)
    return base


def analyze(args, check=False):
    out = args.directory
    config, catalog = campaign.frozen(out, None if check else args.binary)
    selection = read(out / "selection.json")
    if campaign.selection(out, config, catalog) != selection:
        raise ValueError("selection replay differs")
    grouped = defaultdict(list)
    counts = Counter()
    strict = Counter()
    features = {}
    regression = {"discovery": [], "validation": []}
    surface = []
    for cohort in ["discovery", "validation"]:
        for job in campaign.jobs(config, catalog, cohort):
            row, result, baseline = data_row(out, job, catalog)
            counts[f"{cohort}/{job['routing']}/{result['status']}"] += 1
            if job["routing"] != "spraypoint":
                continue
            construction = (
                read(out / result["construction"])["summary"]
                if "construction" in result
                else None
            )
            if construction:
                strict[
                    (
                        result["construction"],
                        "supported"
                        if "Ok" in construction["strict"]
                        else construction["strict"]["Err"]["kind"],
                    )
                ] += 1
            # Small scalar table retains every requested parameter cell, including nulls.
            surface.append(row)
            if cohort == "validation" and job["parameter"] in [
                selection["strata"][job["stratum"]]["selected"],
                "p2-h2-l1",
            ]:
                # Keep keys, not the entire campaign's edge profiles in memory.
                grouped[job["stratum"]].append(job)
            if row["ratios"] is not None:
                source = read(out / result["construction"])["case"]["graph"]
                fk = protocol.digest(source)
                if fk not in features:
                    features[fk] = scores(
                        out, out / "bin/spraypoint-experiments", source, not check
                    )
                if cohort == "discovery" or row["heldout_eligible"]:
                    regression[cohort].append(
                        (
                            job,
                            features[fk],
                            float(
                                np.mean(
                                    [
                                        math.log(r["ratios"]["hash"])
                                        for r in row["ratios"]
                                    ]
                                )
                            ),
                        )
                    )
    regimes = {}
    for stratum, chosen in selection["strata"].items():
        entries = [data_row(out, job, catalog) for job in grouped[stratum]]
        regimes[stratum] = {
            "selected": finite_regime(
                entries, config, catalog, stratum, chosen["selected"]
            )
            if chosen["selected"]
            else {"classification": "no_supported_selection", "robust": False},
            "anchor": finite_regime(entries, config, catalog, stratum, "p2-h2-l1"),
        }
    fits = {}
    for kind in ["size-degree", "structure-degree", "combined"]:
        train, test = regression["discovery"], regression["validation"]
        if not train or not test:
            fits[kind] = {"status": "insufficient_independent_support"}
            continue
        fit = stats.ridge_fit_predict(
            [feature_vector(f, j, kind) for j, f, _ in train],
            [y for _, _, y in train],
            [feature_vector(f, j, kind) for j, f, _ in test],
        )
        residual = np.array(fit.pop("prediction")) - np.array([y for _, _, y in test])
        # Average within lineages before the final graph-balanced error.
        errors = defaultdict(list)
        for (job, _, _), e in zip(test, residual):
            errors[catalog[job["graph"]]["lineage"]].append(float(e * e))
        fits[kind] = fit | {
            "heldout_lineage_rmse": math.sqrt(
                float(np.mean([np.mean(v) for v in errors.values()]))
            ),
            "train_rows": len(train),
            "validation_rows": len(test),
            "validation_lineages": len(errors),
        }
    controls = []
    for job in campaign.jobs(config, catalog, "validation", selection, True):
        row, _, _ = data_row(out, job, catalog)
        controls.append(row)
    references = []
    reference_catalog = read(out / "references.json.gz")
    for job in campaign.jobs(
        config | {"profile": "smoke"}, reference_catalog, "reference"
    ):
        row, _, _ = data_row(out, job, reference_catalog)
        references.append(row)
    report = {
        "version": 1,
        "profile": config["profile"],
        "counts": dict(sorted(counts.items())),
        "regimes": regimes,
        "feature_comparisons": fits,
        "unique_strict_constructions": dict(Counter(status for _, status in strict)),
        "semantics": "Finite held-out panel, paired hash uncertainty; supported-only predictive comparisons are association, not causal size effects or population guarantees.",
    }
    for name, value in [
        ("surface", surface),
        ("controls", controls),
        ("references-report", references),
        ("report", report),
    ]:
        path = out / f"{name}.json.gz"
        if check:
            if encoded(read(path)) != encoded(value):
                raise ValueError(f"{name} replay changed")
        else:
            campaign.write(path, value)
    return report


def verify(args):
    out = args.directory
    manifest_path = out / "verification.json.gz"
    if manifest_path.exists():
        for name, sha in read(manifest_path)["artifacts"].items():
            if campaign.base.sha(out / name) != sha:
                raise ValueError(f"archive artifact changed: {name}")
    campaign.measurement_summary.cache_clear()
    report = analyze(args, True)
    # Recompute supplementary graph features independently of stored reports.
    graph_by_digest = {}
    for path in sorted((out / "constructions").glob("*.json.gz")):
        saved = read(path)
        graph = saved["case"]["graph"]
        graph_by_digest[protocol.digest(graph)] = graph
        a, b = saved["summary"]["calculation"], saved["summary"]["strict"]
        if (
            "Ok" in a
            and "Ok" in b
            and (
                a["Ok"]["forwarding_digest"] != b["Ok"]["forwarding_digest"]
                or saved["summary"]["strict_matches"] is not True
            )
        ):
            raise ValueError("strict compatibility evidence mismatch")
    for path in sorted((out / "scores").glob("*.json.gz")):
        saved = read(path)
        if encoded(
            structural_features(graph_by_digest[saved["graph_digest"]])
        ) != encoded(saved["features"]):
            raise ValueError("feature replay differs")
    artifacts = {
        str(p.relative_to(out)): campaign.base.sha(p)
        for p in sorted(out.rglob("*"))
        if p.is_file()
        and not set(p.relative_to(out).parts) & {"locks", "operations", "parquet"}
        and p.name not in ["verification.json.gz", "README.md"]
        and not p.name.startswith(".partial-")
    }
    manifest = {
        "version": 1,
        "report_replay": "identical",
        "artifacts": artifacts,
        "counts": report["counts"],
    }
    campaign.write(manifest_path, manifest)
    print(
        json.dumps({"report_replay": "identical", "artifacts": len(artifacts)}),
        flush=True,
    )


def export(out):
    import pyarrow as pa
    import pyarrow.parquet as pq

    manifest = read(out / "verification.json.gz")
    for name in ["surface", "controls", "references-report"]:
        source = out / f"{name}.json.gz"
        if campaign.base.sha(source) != manifest["artifacts"][source.name]:
            raise ValueError("unverified analytical source")
    folder = out / "parquet"
    folder.mkdir(exist_ok=True)
    files = {}
    for name in ["surface", "controls", "references-report"]:
        records = []
        for row in read(out / f"{name}.json.gz"):
            common = {
                k: v
                for k, v in row["job"].items()
                if k not in ["params", "routing_seed"]
            }
            common |= {
                "routing_seed": str(row["job"]["routing_seed"]),
                "lineage": row["lineage"],
                "shape": row["shape"],
                "heldout_eligible": row["heldout_eligible"],
                "status": row["status"],
            }
            for i, ratio in enumerate(row["ratios"] or [None]):
                records.append(
                    common
                    | {
                        "workload": i,
                        "hash_ratio": None
                        if ratio is None
                        else ratio["ratios"]["hash"],
                        "reference_ratio": None
                        if ratio is None
                        else ratio["ratios"]["independent"],
                        "expected_ratio": None
                        if ratio is None
                        else ratio["expected_ratio"],
                    }
                )
        path = folder / f"{name}.parquet"
        partial = folder / f"{name}.partial"
        pq.write_table(
            pa.Table.from_pylist(records),
            partial,
            compression="zstd",
            row_group_size=100000,
        )
        if pq.read_table(partial).num_rows != len(records):
            raise ValueError("Parquet row count")
        if path.exists() and campaign.base.sha(path) != campaign.base.sha(partial):
            raise ValueError("immutable Parquet projection differs")
        partial.replace(path)
        files[path.name] = {"rows": len(records), "sha256": campaign.base.sha(path)}
    campaign.write(
        folder / "manifest.json",
        {
            "version": 1,
            "files": files,
            "source_manifest_sha256": campaign.base.sha(out / "verification.json.gz"),
            "pyarrow": pa.__version__,
            "semantics": "Analytical float projections; canonical compressed records preserve exact source data.",
        },
    )


def execute(args):
    if args.command == "analyze":
        analyze(args)
    elif args.command == "check":
        verify(args)
    elif args.command == "export":
        export(args.directory)
    else:
        config, catalog = campaign.frozen(args.directory)
        result = {}
        for cohort in ["discovery", "validation"]:
            counts = Counter(
                "complete"
                if campaign.job_path(args.directory, j).exists()
                else "pending"
                for j in campaign.jobs(config, catalog, cohort)
            )
            result[cohort] = dict(counts)
        print(json.dumps(result), flush=True)

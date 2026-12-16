"""Reproducible evaluation of `Concave-MM` and `Chernoff-MM` on Part 5's frozen 32-case SprayPoint panel (Part 16, Section 3).

Installs integer nexthop weights (`resolution = 65,536`, minimum weight `1`) into Part 5's frozen SprayPoint FIBs
via `allocation_weights.reweight()` and evaluates every policy through the exact Rust
`spraypoint-experiments realization` binary across all 512 frozen hash draws, comparing directly against:
  - `allocation-weights-v1` (LP min-max control: `1.5572`)
  - `allocation-variance-v1` (uniform coarsen best: `1.5241`, LOOCV: `1.5086`)
  - `allocation-iterated-v1` (iterated risk-set best: `1.5076`, LOOCV: `1.5007`, per-case oracle: `1.4880`)
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

import numpy as np
from scipy.optimize import linprog, minimize_scalar
from scipy.sparse import coo_matrix

ANALYSIS_DIR = Path(__file__).resolve().parent
ROOT = ANALYSIS_DIR.parent
if str(ANALYSIS_DIR) not in sys.path:
    sys.path.insert(0, str(ANALYSIS_DIR))

import allocation_bound as lp
import allocation_oracle as oracle
import allocation_weights as weights

BOUND = ROOT / "docs/sweeps/allocation-bound-v1"
GAP = ROOT / "docs/sweeps/realization-gap-v1"


def resolve_binary(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    rel = ROOT / "target/release/spraypoint-experiments"
    if rel.is_file():
        return rel
    on_path = shutil.which("spraypoint-experiments")
    if on_path:
        return Path(on_path)
    raise FileNotFoundError(
        "spraypoint-experiments binary not found; build it first with "
        "`nix develop -c cargo build --release -p spraypoint-experiments` or pass `--binary`."
    )


def extract_pair_flows(case):
    """Return list of pairs, compressed `(d_vals, counts)` per pair, and total/second-moment arrays."""
    scale = float(
        Fraction(case["demand_scale"]["numerator"], case["demand_scale"]["denominator"])
    )
    raw = defaultdict(list)
    for f in case["flows"]:
        if f["src"] != f["dst"] and f["demand"] > 0:
            raw[(f["src"], f["dst"])].append(f["demand"] * scale)
    pairs = sorted(raw.keys())
    pair_idx = {p: i for i, p in enumerate(pairs)}
    comp = []
    totals = np.zeros(len(pairs), dtype=float)
    sum_d2 = np.zeros(len(pairs), dtype=float)
    for i, p in enumerate(pairs):
        c = Counter(raw[p])
        dv = np.array(list(c.keys()), dtype=float)
        cv = np.array(list(c.values()), dtype=float)
        comp.append((dv, cv))
        totals[i] = float((dv * cv).sum())
        sum_d2[i] = float(((dv**2) * cv).sum())
    return pairs, pair_idx, comp, totals, sum_d2


def precompute_dag_fast(model, pairs, pair_idx, totals):
    """Precompute dense per-destination topological structures for vectorized forward walks."""
    del pair_idx
    arcs = model["transitions"]
    edges = model["edges"]
    n_arcs = len(arcs)
    n_edges = len(edges)
    caps = np.array([float(e[3]) for e in edges], dtype=float)
    total_demand = float(Fraction(*model["total_demand"]))

    by_dst_state = defaultdict(list)
    dst_states = defaultdict(set)
    for idx, (d, a, ac, b, bc, e) in enumerate(arcs):
        by_dst_state[(d, a, ac)].append((idx, b, bc, e))
        dst_states[d].add((a, ac))
        if b != d:
            dst_states[d].add((b, bc))

    pairs_by_dst = defaultdict(list)
    for pi, (s, d) in enumerate(pairs):
        pairs_by_dst[d].append((pi, s, totals[pi]))

    dst_plans = {}
    state_to_local = {}
    for d, src_entries in pairs_by_dst.items():
        states = dst_states[d]
        indeg = {st: 0 for st in states}
        adj = defaultdict(list)
        for st in states:
            for _, b, bc, _ in by_dst_state.get((d, st[0], st[1]), []):
                if b != d:
                    adj[st].append((b, bc))
                    indeg[(b, bc)] += 1
        q = [st for st, deg in indeg.items() if deg == 0]
        order = []
        while q:
            u = q.pop()
            order.append(u)
            for v in adj[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    q.append(v)

        st_id = {st: i for i, st in enumerate(order)}
        n_st = len(order)
        n_src = len(src_entries)
        p_ids = np.array([e[0] for e in src_entries], dtype=np.int32)
        src_dems = np.array([e[2] for e in src_entries], dtype=float)
        src_init_st = np.array(
            [st_id[(e[1], "spray")] for e in src_entries], dtype=np.int32
        )

        steps = []
        for u_id, (a, ac) in enumerate(order):
            state_to_local[(d, a, ac)] = (d, u_id)
            out_list = by_dst_state.get((d, a, ac), [])
            if not out_list:
                continue
            arc_ids = np.array([x[0] for x in out_list], dtype=np.int32)
            next_ids = np.array(
                [-1 if x[1] == d else st_id[(x[1], x[2])] for x in out_list],
                dtype=np.int32,
            )
            edge_ids = np.array([x[3] for x in out_list], dtype=np.int32)
            steps.append((u_id, arc_ids, next_ids, edge_ids))

        dst_plans[d] = (n_st, n_src, p_ids, src_dems, src_init_st, steps)

    return {
        "caps": caps,
        "inv_caps": 1.0 / caps,
        "total_demand": total_demand,
        "n_arcs": n_arcs,
        "n_edges": n_edges,
        "n_pairs": len(pairs),
        "dst_plans": dst_plans,
        "state_to_local": state_to_local,
        "arc_dst": [a[0] for a in arcs],
        "arc_st": [(a[0], a[1], a[2]) for a in arcs],
        "arc_edge": np.array([a[5] for a in arcs], dtype=np.int32),
    }


def forward_walk_vec(x, dag):
    n_pairs = dag["n_pairs"]
    n_edges = dag["n_edges"]
    Q = np.zeros((n_pairs, n_edges), dtype=float)
    reach_by_dst = {}

    for d, (n_st, n_src, p_ids, _src_dems, src_init_st, steps) in dag[
        "dst_plans"
    ].items():
        R = np.zeros((n_src, n_st), dtype=float)
        R[np.arange(n_src), src_init_st] = 1.0
        Q_sub = np.zeros((n_src, n_edges), dtype=float)
        for u_id, arc_ids, next_ids, edge_ids in steps:
            r_u = R[:, u_id]
            if not np.any(r_u > 1e-15):
                continue
            vals = np.maximum(x[arc_ids], 0.0)
            s = vals.sum()
            probs = (
                (vals / s) if s > 1e-12 else np.full(len(arc_ids), 1.0 / len(arc_ids))
            )
            tr = r_u[:, None] * probs[None, :]
            for k in range(len(arc_ids)):
                if probs[k] <= 1e-15:
                    continue
                Q_sub[:, edge_ids[k]] += tr[:, k]
                nxt = next_ids[k]
                if nxt >= 0:
                    R[:, nxt] += tr[:, k]
        Q[p_ids] = Q_sub
        reach_by_dst[d] = R
    return Q, reach_by_dst


def pack_active_Q(Q, comp, inv_caps):
    nz_p, nz_e = np.where(Q > 1e-12)
    if len(nz_p) == 0:
        return (
            np.empty(0, dtype=np.int32),
            np.empty(0, dtype=float),
            np.empty(0, dtype=float),
            np.empty(0, dtype=float),
        )
    lens = np.array([len(comp[p][0]) for p in range(len(comp))])
    if np.all(lens == lens[0]):
        u = int(lens[0])
        D_mat = np.array([comp[p][0] for p in range(len(comp))], dtype=float)
        C_mat = np.array([comp[p][1] for p in range(len(comp))], dtype=float)
        qs = np.repeat(Q[nz_p, nz_e], u)
        es = np.repeat(nz_e, u)
        ws = (D_mat[nz_p] * inv_caps[nz_e][:, None]).ravel()
        cnts = C_mat[nz_p].ravel()
        return es.astype(np.int32), qs, ws, cnts

    es, qs, ws, cnts = [], [], [], []
    for p, e in zip(nz_p, nz_e):
        dv, cv = comp[p]
        q = Q[p, e]
        ic = inv_caps[e]
        for k in range(len(dv)):
            es.append(e)
            qs.append(q)
            ws.append(dv[k] * ic)
            cnts.append(cv[k])
    return np.array(es, dtype=np.int32), np.array(qs), np.array(ws), np.array(cnts)


def edge_moments_vec(Q, totals, sum_d2, inv_caps):
    mu = (totals[:, None] * Q).sum(axis=0) * inv_caps
    var = (sum_d2[:, None] * Q * (1.0 - Q)).sum(axis=0) * (inv_caps**2)
    return mu, np.sqrt(np.maximum(var, 0.0))


def edge_cgf_packed(packed, n_edges, theta):
    es, qs, ws, cnts = packed
    a = theta * ws
    em = np.exp(-a)
    denom = np.maximum((1.0 - qs) * em + qs, 1e-300)
    return np.bincount(es, weights=cnts * (a + np.log(denom)), minlength=n_edges)


def exact_chernoff_network(packed, n_edges, z_scale):
    def obj(log_theta):
        theta = float(np.exp(log_theta))
        lam = edge_cgf_packed(packed, n_edges, theta)
        m = float(np.max(lam))
        return float((m + np.log(np.sum(np.exp(lam - m)))) / theta)

    center = -np.log(max(z_scale, 1e-6))
    res = minimize_scalar(
        obj,
        bounds=(center - 5.0, center + 6.0),
        method="bounded",
        options={"xatol": 1e-2},
    )
    return float(res.fun), float(np.exp(res.x))


def solve_weighted_mcf_lp(eq, rhs, arc_edge, n_edges, grad_arc, const_edge):
    n_arcs = len(arc_edge)
    c = np.zeros(n_arcs + 1)
    c[n_arcs] = 1.0
    ur = np.concatenate([arc_edge, np.arange(n_edges, dtype=np.int32)])
    uc = np.concatenate(
        [np.arange(n_arcs, dtype=np.int32), np.full(n_edges, n_arcs, dtype=np.int32)]
    )
    uv = np.concatenate([grad_arc, np.full(n_edges, -1.0)])
    A_ub = coo_matrix((uv, (ur, uc)), shape=(n_edges, n_arcs + 1)).tocsr()
    bounds = [(0.0, None)] * n_arcs + [(None, None)]
    res = linprog(
        c, A_ub=A_ub, b_ub=-const_edge, A_eq=eq, b_eq=rhs, bounds=bounds, method="highs"
    )
    if not res.success or res.x is None:
        return None
    return np.maximum(res.x, 0.0)


def perturb_flow_lp(eq, rhs, arc_edge, n_edges, rng, scale=0.06):
    n_arcs = len(arc_edge)
    c = np.zeros(n_arcs + 1)
    c[n_arcs] = 1.0
    w = 1.0 + rng.uniform(-scale, scale, size=n_arcs)
    ur = np.concatenate([arc_edge, np.arange(n_edges, dtype=np.int32)])
    uc = np.concatenate(
        [np.arange(n_arcs, dtype=np.int32), np.full(n_edges, n_arcs, dtype=np.int32)]
    )
    uv = np.concatenate([w, np.full(n_edges, -1.0)])
    A_ub = coo_matrix((uv, (ur, uc)), shape=(n_edges, n_arcs + 1)).tocsr()
    res = linprog(
        c,
        A_ub=A_ub,
        b_ub=np.zeros(n_edges),
        A_eq=eq,
        b_eq=rhs,
        bounds=[(0.0, None)] * n_arcs + [(None, None)],
        method="highs",
    )
    return np.maximum(res.x, 0.0) if (res.success and res.x is not None) else None


def compute_arc_grad_from_dobj_dq(d_obj_dq, reach_by_dst, dag, totals):
    total_demand = dag["total_demand"]
    n_arcs = dag["n_arcs"]
    grad_arc = np.zeros(n_arcs, dtype=float)
    scaled = (total_demand / totals)[:, None] * d_obj_dq

    for d, (_n_st, _n_src, p_ids, src_dems, _, steps) in dag["dst_plans"].items():
        R = reach_by_dst[d]
        F = R * src_dems[:, None]
        F_tot = F.sum(axis=0)
        sc_d = scaled[p_ids]
        for u_id, arc_ids, _, edge_ids in steps:
            ft = F_tot[u_id]
            if ft > 1e-12:
                pi = F[:, u_id] / ft
                grad_arc[arc_ids] = pi @ sc_d[:, edge_ids]
            else:
                grad_arc[arc_ids] = sc_d[:, edge_ids].mean(axis=0)
    return grad_arc


def run_concave_mm_network(
    model, x0, dag, totals, sum_d2, rng, k=1.5, iters=12, eps=1e-10, n_starts=3
):
    inv_caps = dag["inv_caps"]
    n_edges = dag["n_edges"]
    arc_edge = dag["arc_edge"]
    _, eq, rhs, _ = lp.matrices(model)

    def eval_proxy(x):
        Q, reach = forward_walk_vec(x, dag)
        mu, sd = edge_moments_vec(Q, totals, sum_d2, inv_caps)
        return float(np.max(mu + k * sd)), Q, reach, mu, sd

    def run_single(x_init):
        cur_x = np.array(x_init, dtype=float)
        best_val, Q, reach, mu, sd = eval_proxy(cur_x)
        best_x = cur_x.copy()
        for _ in range(iters):
            sd_eps = np.sqrt(sd * sd + eps)
            f_cur = mu + k * sd_eps
            d_obj_dq = totals[:, None] * inv_caps[None, :] + (
                k * (1.0 - 2.0 * Q) / (2.0 * sd_eps[None, :])
            ) * (sum_d2[:, None] * (inv_caps[None, :] ** 2))
            grad_arc = compute_arc_grad_from_dobj_dq(d_obj_dq, reach, dag, totals)
            lin_at_cur = np.bincount(
                arc_edge, weights=grad_arc * cur_x[:-1], minlength=n_edges
            )
            const_edge = f_cur - lin_at_cur
            nxt_x = solve_weighted_mcf_lp(
                eq, rhs, arc_edge, n_edges, grad_arc, const_edge
            )
            if nxt_x is None:
                break
            improved = False
            for alpha in (1.0, 0.5, 0.25, 0.125):
                try_x = (1.0 - alpha) * cur_x + alpha * nxt_x
                v, tQ, tR, tmu, tsd = eval_proxy(try_x)
                if v < best_val - 1e-7:
                    best_val = v
                    best_x = try_x.copy()
                    cur_x = try_x
                    Q, reach, mu, sd = tQ, tR, tmu, tsd
                    improved = True
                    break
            if not improved:
                break
        return best_x, best_val

    best_x, best_val = run_single(x0)
    for _ in range(n_starts - 1):
        xp = perturb_flow_lp(eq, rhs, arc_edge, n_edges, rng, scale=0.06)
        if xp is not None:
            cx, cv = run_single(xp)
            if cv < best_val:
                best_val = cv
                best_x = cx
    return best_x, best_val


def run_chernoff_mm_network(
    model, x0, dag, comp, totals, z_scale, rng, continuation=True, iters=12, n_starts=3
):
    inv_caps = dag["inv_caps"]
    n_edges = dag["n_edges"]
    n_pairs = dag["n_pairs"]
    arc_edge = dag["arc_edge"]
    _, eq, rhs, _ = lp.matrices(model)

    lens = np.array([len(comp[p][0]) for p in range(n_pairs)])
    uniform_u = bool(np.all(lens == lens[0]))
    if uniform_u:
        D_mat = np.array([comp[p][0] for p in range(n_pairs)], dtype=float)
        C_mat = np.array([comp[p][1] for p in range(n_pairs)], dtype=float)

    def eval_bound(x):
        Q, reach = forward_walk_vec(x, dag)
        packed = pack_active_Q(Q, comp, inv_caps)
        val, th = exact_chernoff_network(packed, n_edges, z_scale)
        return val, th, Q, reach, packed

    def mm_step(cur_x, theta, Q, reach, packed):
        g_cur = edge_cgf_packed(packed, n_edges, theta) / theta
        if uniform_u:
            d_g_dq = np.zeros((n_pairs, n_edges), dtype=float)
            for k in range(D_mat.shape[1]):
                w = D_mat[:, k : k + 1] * inv_caps[None, :]
                em = np.exp(-theta * w)
                denom = np.maximum((1.0 - Q) * em + Q, 1e-300)
                d_g_dq += (C_mat[:, k : k + 1] * (1.0 - em) / denom) / theta
        else:
            d_g_dq = np.zeros((n_pairs, n_edges), dtype=float)
            for p in range(n_pairs):
                dv, cv = comp[p]
                w = dv[:, None] * inv_caps[None, :]
                em = np.exp(-theta * w)
                denom = np.maximum(
                    (1.0 - Q[p : p + 1, :]) * em + Q[p : p + 1, :], 1e-300
                )
                d_g_dq[p] = ((cv[:, None] * (1.0 - em) / denom).sum(axis=0)) / theta

        grad_arc = compute_arc_grad_from_dobj_dq(d_g_dq, reach, dag, totals)
        lin_at_cur = np.bincount(
            arc_edge, weights=grad_arc * cur_x[:-1], minlength=n_edges
        )
        const_edge = g_cur - lin_at_cur
        return solve_weighted_mcf_lp(eq, rhs, arc_edge, n_edges, grad_arc, const_edge)

    def run_single(x_init):
        cur_x = np.array(x_init, dtype=float)
        best_val, theta_opt, Q, reach, packed = eval_bound(cur_x)
        best_x = cur_x.copy()

        if continuation:
            for sc in (0.15, 0.35, 0.70, 1.0):
                th = max(theta_opt * sc, 1e-9)
                for _ in range(2):
                    nxt_x = mm_step(cur_x, th, Q, reach, packed)
                    if nxt_x is None:
                        break
                    cur_x = nxt_x
                    val, new_th, Q, reach, packed = eval_bound(cur_x)
                    if val < best_val - 1e-7:
                        best_val = val
                        best_x = cur_x.copy()
                        theta_opt = new_th
            cur_x = best_x.copy()
            best_val, theta_opt, Q, reach, packed = eval_bound(cur_x)

        theta = theta_opt
        for _ in range(iters):
            nxt_x = mm_step(cur_x, theta, Q, reach, packed)
            if nxt_x is None:
                break
            improved = False
            for alpha in (1.0, 0.5, 0.25, 0.125):
                try_x = (1.0 - alpha) * cur_x + alpha * nxt_x
                v, new_th, tQ, tR, tpk = eval_bound(try_x)
                if v < best_val - 1e-7:
                    best_val = v
                    best_x = try_x.copy()
                    cur_x = try_x
                    theta = new_th
                    Q, reach, packed = tQ, tR, tpk
                    improved = True
                    break
            if not improved:
                break
        return best_x, best_val

    best_x, best_val = run_single(x0)
    for _ in range(n_starts - 1):
        xp = perturb_flow_lp(eq, rhs, arc_edge, n_edges, rng, scale=0.06)
        if xp is not None:
            cx, cv = run_single(xp)
            if cv < best_val:
                best_val = cv
                best_x = cx
    return best_x, best_val


def eval_rust_realization(binary: Path, req_template, fib, model, x):
    """Install `x` into FIB via `weights.reweight` and run the Rust `realization` binary."""
    override, _ = weights.reweight(fib, model, x)
    req = dict(req_template)
    req["forwarding"] = override
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=True) as tf:
        json.dump(req, tf)
        tf.flush()
        raw = subprocess.check_output([str(binary), "realization", tf.name])
    rows = [json.loads(line) for line in raw.splitlines()]
    header = rows[0]
    edges = header["edges"]
    caps = np.array([float(e["capacity"]) for e in edges], dtype=float)
    factor = header["demand_scale"]["numerator"] / header["demand_scale"]["denominator"]
    expected_peak = max(float(e["mean"]) for e in edges)

    hash_peaks = []
    ind_peaks = []
    for r in rows[1:]:
        pk = float(np.max(np.array(r["loads"], dtype=float) * factor / caps))
        if r["mode"] == "hash":
            hash_peaks.append(pk)
        else:
            ind_peaks.append(pk)
    return {
        "E": expected_peak,
        "R_hash": float(np.mean(hash_peaks)),
        "R_ind": float(np.mean(ind_peaks)),
        "p95_hash": float(np.percentile(hash_peaks, 95)),
    }


def gmean(vals):
    return float(np.exp(np.mean(np.log(vals))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary",
        default=None,
        help="Path to `spraypoint-experiments` binary (defaults to `target/release/spraypoint-experiments` or `PATH`).",
    )
    args = parser.parse_args()
    binary = resolve_binary(args.binary)

    rng = np.random.default_rng(2026)
    plan = oracle.read(BOUND / "plan.json")
    report = oracle.read(BOUND / "report.json")
    sp_cases = [
        (name, row)
        for name, row in sorted(plan["cases"].items())
        if row["metadata"]["routing"] == "spraypoint"
    ]
    sp_cases.sort(
        key=lambda item: (item[1]["metadata"]["family"] == "bridge32", item[0])
    )
    print(
        f"Loaded {len(sp_cases)} frozen SprayPoint cases (24 non-bridge first, 4 flow IDs/pair)\n",
        flush=True,
    )

    methods = [
        "LP-Control",
        "Concave-MM(k=1.5)",
        "Chernoff-MM-Cold",
        "Chernoff-MM-Cont",
    ]
    records = {m: [] for m in methods}
    meta_rows = []
    solve_ms = {m: [] for m in methods}

    for idx, (name, row) in enumerate(sp_cases, 1):
        fib, model, x0 = weights.bound_inputs(name, row)
        req_template = oracle.read(GAP / "requests" / f"{name}.json.gz")
        phys_opt = float(report["cases"][name]["physical_optimum"])
        perm_opt = float(report["cases"][name]["permitted_optimum"])
        pairs, pair_idx, comp, totals, sum_d2 = extract_pair_flows(req_template["case"])
        dag = precompute_dag_fast(model, pairs, pair_idx, totals)

        meta_rows.append((name, row["metadata"], phys_opt, perm_opt))

        sols = {"LP-Control": x0}
        solve_ms["LP-Control"].append(0.0)

        t0 = time.perf_counter()
        x_cmm, _ = run_concave_mm_network(
            model, x0, dag, totals, sum_d2, rng, k=1.5, n_starts=3
        )
        solve_ms["Concave-MM(k=1.5)"].append((time.perf_counter() - t0) * 1000.0)
        sols["Concave-MM(k=1.5)"] = x_cmm

        t0 = time.perf_counter()
        x_chc, _ = run_chernoff_mm_network(
            model, x0, dag, comp, totals, perm_opt, rng, continuation=False, n_starts=3
        )
        solve_ms["Chernoff-MM-Cold"].append((time.perf_counter() - t0) * 1000.0)
        sols["Chernoff-MM-Cold"] = x_chc

        t0 = time.perf_counter()
        x_cht, _ = run_chernoff_mm_network(
            model, x0, dag, comp, totals, perm_opt, rng, continuation=True, n_starts=3
        )
        solve_ms["Chernoff-MM-Cont"].append((time.perf_counter() - t0) * 1000.0)
        sols["Chernoff-MM-Cont"] = x_cht

        case_rp = {}
        for m in methods:
            ev = eval_rust_realization(binary, req_template, fib, model, sols[m])
            ev["R_over_P"] = ev["R_hash"] / phys_opt
            ev["E_over_A"] = ev["E"] / perm_opt
            ev["R_over_E"] = ev["R_hash"] / ev["E"]
            ev["p95_over_P"] = ev["p95_hash"] / phys_opt
            ev["excess_P"] = (ev["R_hash"] - ev["E"]) / phys_opt
            records[m].append(ev)
            case_rp[m] = ev["R_over_P"]
        print(
            f"[{idx:2d}/32] {name}: LP={case_rp['LP-Control']:.4f} "
            f"CMM={case_rp['Concave-MM(k=1.5)']:.4f} ChCold={case_rp['Chernoff-MM-Cold']:.4f} "
            f"ChCont={case_rp['Chernoff-MM-Cont']:.4f} ({solve_ms['Chernoff-MM-Cont'][-1]:.0f}ms)",
            flush=True,
        )

    nb_idx = [
        i for i, (nm, _, _, _) in enumerate(meta_rows) if not nm.startswith("bridge32")
    ]
    br_idx = [
        i for i, (nm, _, _, _) in enumerate(meta_rows) if nm.startswith("bridge32")
    ]
    nb_eq = [i for i in nb_idx if meta_rows[i][0].endswith("-equal")]
    nb_el = [i for i in nb_idx if meta_rows[i][0].endswith("-elephant80")]
    nb_ap = [i for i in nb_idx if "-all-pairs-" in meta_rows[i][0]]
    nb_pm = [i for i in nb_idx if "-permutation-" in meta_rows[i][0]]

    print(
        "\n### Part 5 Frozen Network Panel — 24 Non-Bridge Cases (4 Flow IDs, Exact 512-Hash Rust Runner)"
    )
    print(
        "| Method | E/A | R/E | **R/P (gmean)** | vs LP | p95/P | Wins vs LP | Solve ms |"
    )
    print("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    lp_rp = gmean([records["LP-Control"][i]["R_over_P"] for i in nb_idx])
    for m in methods:
        ea = gmean([records[m][i]["E_over_A"] for i in nb_idx])
        re = gmean([records[m][i]["R_over_E"] for i in nb_idx])
        rp = gmean([records[m][i]["R_over_P"] for i in nb_idx])
        p95 = gmean([records[m][i]["p95_over_P"] for i in nb_idx])
        wins = sum(
            records[m][i]["R_hash"] < records["LP-Control"][i]["R_hash"] - 1e-9
            for i in nb_idx
        )
        ms = float(np.mean([solve_ms[m][i] for i in nb_idx]))
        print(
            f"| `{m}` | {ea:.4f} | {re:.4f} | **{rp:.4f}** | {(rp / lp_rp - 1) * 100:+.2f}% | "
            f"{p95:.4f} | {wins:2d}/24 | {ms:7.1f} |"
        )

    print("\n### Breakdown by Stratum (R/P geometric mean)")
    print(
        "| Method | Equal (12) | Elephant 80% (12) | All-Pairs (12) | Permutation (12) | Bridge32 (8) |"
    )
    print("| :--- | ---: | ---: | ---: | ---: | ---: |")
    for m in methods:
        vals = [
            gmean([records[m][i]["R_over_P"] for i in sub])
            for sub in (nb_eq, nb_el, nb_ap, nb_pm, br_idx)
        ]
        print(
            f"| `{m}` | {vals[0]:.4f} | {vals[1]:.4f} | {vals[2]:.4f} | "
            f"{vals[3]:.4f} | {vals[4]:.4f} |"
        )


if __name__ == "__main__":
    main()

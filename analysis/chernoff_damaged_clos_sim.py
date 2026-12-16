"""Offline Monte Carlo simulation of `Chernoff-Sketch` on Campaign 16/17's 3 damaged Clos & Fat-Tree fabrics (Part 16, Section 5).

Topologies:
  1. `clos(16, 4)` with 8 disjoint leaf-spine links down (20 routers)
  2. `fat-tree k=4` with 4 Agg-Core links down (20 routers)
  3. `fat-tree k=6` with 6 Agg-Core links down (45 routers)

Compares `spf_ecmp`, `wcmp` (Zhou et al., EuroSys 2014), `spray_spf_cap_d2`,
`wcmp_chernoff`, `spray_spf_chernoff`, and `spray_spf_chernoff_noisy` (±25% lognormal sketch noise)
under quantized `1..=252` Linux `NHA_GROUP` integer weights.
"""

from __future__ import annotations

from collections import defaultdict, deque

import numpy as np
from scipy.optimize import linprog, minimize_scalar
from scipy.sparse import coo_matrix


def build_clos(n_leaves, n_spines, down_pairs):
    """Leaves `0..n_leaves-1`, Spines `n_leaves..n_leaves+n_spines-1`."""
    down = {tuple(sorted(p)) for p in down_pairs}
    adj = defaultdict(list)
    edges = []
    tiers = {i: 0 for i in range(n_leaves)}
    for s in range(n_leaves, n_leaves + n_spines):
        tiers[s] = 1
    for leaf in range(n_leaves):
        for s in range(n_leaves, n_leaves + n_spines):
            if (leaf, s) in down:
                continue
            e1 = len(edges)
            edges.append((leaf, s))
            e2 = len(edges)
            edges.append((s, leaf))
            adj[leaf].append((s, e1))
            adj[s].append((leaf, e2))
    hosts = list(range(n_leaves))
    return n_leaves + n_spines, hosts, adj, edges, tiers


def build_fattree(k, down_pairs):
    """Matches `spraypoint-topology` fat-tree router numbering."""
    half = k // 2
    n_cores = half * half
    down = {tuple(sorted(p)) for p in down_pairs}
    adj = defaultdict(list)
    edges = []
    tiers = {}
    hosts = []
    for c in range(n_cores):
        tiers[c] = 2
    for pod in range(k):
        pod_base = n_cores + pod * k
        aggs = [pod_base + i for i in range(half)]
        tors = [pod_base + half + i for i in range(half)]
        for a in aggs:
            tiers[a] = 1
        for t in tors:
            tiers[t] = 0
            hosts.append(t)
        for t in tors:
            for a in aggs:
                if tuple(sorted((t, a))) in down:
                    continue
                e1 = len(edges)
                edges.append((t, a))
                e2 = len(edges)
                edges.append((a, t))
                adj[t].append((a, e1))
                adj[a].append((t, e2))
        for i, a in enumerate(aggs):
            for j in range(half):
                c = i * half + j
                if tuple(sorted((a, c))) in down:
                    continue
                e1 = len(edges)
                edges.append((a, c))
                e2 = len(edges)
                edges.append((c, a))
                adj[a].append((c, e1))
                adj[c].append((a, e2))
    return n_cores + k * k, hosts, adj, edges, tiers


def build_permitted_fibs(n_routers, hosts, adj, tiers, mode):
    max_tier = max(tiers.values())
    fib = {}
    for t in hosts:
        dist = {t: 0}
        q = deque([t])
        bfs_order = []
        while q:
            u = q.popleft()
            bfs_order.append(u)
            for v, _ in adj[u]:
                if v not in dist:
                    dist[v] = dist[u] + 1
                    q.append(v)

        if mode == "spf_ecmp":
            for u in range(n_routers):
                if u == t or u not in dist:
                    continue
                hops = [
                    (v, "pointing", e, 1.0)
                    for v, e in adj[u]
                    if dist.get(v, 999) == dist[u] - 1
                ]
                fib[(t, u, "spray")] = hops
                fib[(t, u, "pointing")] = hops
        elif mode == "wcmp":
            down_cap = {t: 1e9}
            for tier in range(1, max_tier + 1):
                for u in range(n_routers):
                    if tiers[u] != tier:
                        continue
                    c = sum(
                        min(down_cap.get(v, 0.0), 1.0)
                        for v, _ in adj[u]
                        if tiers[v] < tier
                    )
                    if c > 0:
                        down_cap[u] = c
            updown_cap = {}
            for tier in range(max_tier, -1, -1):
                for u in range(n_routers):
                    if tiers[u] != tier:
                        continue
                    if u in down_cap:
                        updown_cap[u] = down_cap[u]
                    else:
                        c = sum(
                            min(updown_cap.get(v, 0.0), 1.0)
                            for v, _ in adj[u]
                            if tiers[v] > tier
                        )
                        if c > 0:
                            updown_cap[u] = c
            for u in range(n_routers):
                if u == t:
                    continue
                if u in down_cap:
                    hops = [
                        (v, "pointing", e, min(down_cap[v], 252.0))
                        for v, e in adj[u]
                        if tiers[v] < tiers[u] and v in down_cap
                    ]
                else:
                    hops = [
                        (v, "pointing", e, updown_cap[v])
                        for v, e in adj[u]
                        if tiers[v] > tiers[u] and v in updown_cap
                    ]
                if hops:
                    fib[(t, u, "spray")] = hops
                    fib[(t, u, "pointing")] = hops
        elif mode == "spray_spf_cap_d2":
            dag_cap = {t: 1e9}
            for u in bfs_order[1:]:
                du = dist[u]
                c = sum(
                    min(dag_cap[v], 1.0) for v, _ in adj[u] if dist.get(v) == du - 1
                )
                dag_cap[u] = max(c, 1e-6)
            for u in range(n_routers):
                if u == t or u not in dist:
                    continue
                pt_hops = [
                    (v, "pointing", e, min(dag_cap[v], 252.0))
                    for v, e in adj[u]
                    if dist.get(v) == dist[u] - 1
                ]
                fib[(t, u, "pointing")] = pt_hops
                d_min = min(dist[v] for v, _ in adj[u] if v in dist)
                sp_hops = []
                for v, e in adj[u]:
                    if v not in dist:
                        continue
                    delta = dist[v] - d_min
                    w = min(dag_cap[v], 252.0) * (2.0 ** (-delta))
                    sp_hops.append((v, "pointing", e, w))
                fib[(t, u, "spray")] = sp_hops
    return fib


def fib_to_mcf(fib, pairs_demands, n_edges):
    pairs_by_dst = defaultdict(list)
    for (s, d), dem in pairs_demands.items():
        pairs_by_dst[d].append((s, dem))

    arcs = []
    visited = set()
    for d, slist in sorted(pairs_by_dst.items()):
        stack = [(d, s, "spray") for s, _ in slist]
        while stack:
            st = stack.pop()
            if st in visited or st[1] == d:
                continue
            visited.add(st)
            for v, vc, e, _ in fib.get(st, []):
                arcs.append((d, st[1], st[2], v, vc, e))
                if v != d:
                    stack.append((d, v, vc))

    arcs.sort()
    states = sorted(
        {(a[0], a[1], a[2]) for a in arcs}
        | {(a[0], a[3], a[4]) for a in arcs if a[3] != a[0]}
    )
    st_idx = {st: i for i, st in enumerate(states)}
    n_arcs = len(arcs)
    n_st = len(states)

    er, ec, ev = [], [], []
    for i, (d, u, uc, v, vc, _e) in enumerate(arcs):
        er.append(st_idx[(d, u, uc)])
        ec.append(i)
        ev.append(1.0)
        if v != d:
            er.append(st_idx[(d, v, vc)])
            ec.append(i)
            ev.append(-1.0)
    eq = coo_matrix((ev, (er, ec)), shape=(n_st, n_arcs + 1)).tocsr()
    rhs = np.zeros(n_st)
    total_dem = sum(pairs_demands.values())
    for (s, d), dem in pairs_demands.items():
        if (d, s, "spray") in st_idx:
            rhs[st_idx[(d, s, "spray")]] += dem / total_dem

    by_st = defaultdict(list)
    dst_states = defaultdict(set)
    for i, (d, u, uc, v, vc, e) in enumerate(arcs):
        by_st[(d, u, uc)].append((i, v, vc, e))
        dst_states[d].add((u, uc))
        if v != d:
            dst_states[d].add((v, vc))

    pairs = sorted(pairs_demands.keys())
    pair_idx = {p: i for i, p in enumerate(pairs)}
    totals = np.array([pairs_demands[p] for p in pairs], dtype=float)

    dst_plans = {}
    for d, slist in pairs_by_dst.items():
        sts = dst_states[d]
        indeg = {st: 0 for st in sts}
        adj_st = defaultdict(list)
        for st in sts:
            for _, v, vc, _ in by_st.get((d, st[0], st[1]), []):
                if v != d:
                    adj_st[st].append((v, vc))
                    indeg[(v, vc)] += 1
        q = [st for st, deg in indeg.items() if deg == 0]
        order = []
        while q:
            u = q.pop()
            order.append(u)
            for v in adj_st[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    q.append(v)
        sid = {st: i for i, st in enumerate(order)}
        p_ids = np.array([pair_idx[(s, d)] for s, _ in slist], dtype=np.int32)
        s_dems = np.array([dem for _, dem in slist], dtype=float)
        s_init = np.array([sid[(s, "spray")] for s, _ in slist], dtype=np.int32)
        steps = []
        for uid, (u, uc) in enumerate(order):
            outs = by_st.get((d, u, uc), [])
            if not outs:
                continue
            steps.append(
                (
                    uid,
                    np.array([o[0] for o in outs], dtype=np.int32),
                    np.array(
                        [-1 if o[1] == d else sid[(o[1], o[2])] for o in outs],
                        dtype=np.int32,
                    ),
                    np.array([o[3] for o in outs], dtype=np.int32),
                )
            )
        dst_plans[d] = (len(order), len(slist), p_ids, s_dems, s_init, steps)

    return {
        "arcs": arcs,
        "eq": eq,
        "rhs": rhs,
        "T": total_dem,
        "n_arcs": n_arcs,
        "n_edges": n_edges,
        "pairs": pairs,
        "totals": totals,
        "dst_plans": dst_plans,
        "arc_edge": np.array([a[5] for a in arcs], dtype=np.int32),
    }


def forward_walk(x, mcf):
    Q = np.zeros((len(mcf["pairs"]), mcf["n_edges"]), dtype=float)
    reach = {}
    for d, (n_st, n_src, p_ids, _, s_init, steps) in mcf["dst_plans"].items():
        R = np.zeros((n_src, n_st), dtype=float)
        R[np.arange(n_src), s_init] = 1.0
        Q_sub = np.zeros((n_src, mcf["n_edges"]), dtype=float)
        for uid, a_ids, n_ids, e_ids in steps:
            ru = R[:, uid]
            if not np.any(ru > 1e-15):
                continue
            vals = np.maximum(x[a_ids], 0.0)
            s = vals.sum()
            pr = vals / s if s > 1e-12 else np.full(len(a_ids), 1.0 / len(a_ids))
            for k in range(len(a_ids)):
                if pr[k] <= 1e-15:
                    continue
                tr = ru * pr[k]
                Q_sub[:, e_ids[k]] += tr
                if n_ids[k] >= 0:
                    R[:, n_ids[k]] += tr
        Q[p_ids] = Q_sub
        reach[d] = R
    return Q, reach


def solve_chernoff_sketch_fib(
    fib,
    pair_sketches,
    n_edges,
    rng,
    n_starts=3,
    elastic_streams=1,
    elastic_slack_beta=1.5,
):
    """Optimize FIB weights using only 2-counter `(sum_d, sum_d2)` sketches (`1..=252` weights)."""
    pairs_demands = {p: sk[0] for p, sk in pair_sketches.items()}
    mcf = fib_to_mcf(fib, pairs_demands, n_edges)
    pairs = mcf["pairs"]
    n_arcs = mcf["n_arcs"]
    eq, rhs, arc_edge, total_dem = mcf["eq"], mcf["rhs"], mcf["arc_edge"], mcf["T"]
    totals = mcf["totals"]

    d_eff = np.array(
        [pair_sketches[p][1] / max(pair_sketches[p][0], 1e-12) for p in pairs],
        dtype=float,
    )
    n_eff = np.array(
        [(pair_sketches[p][0] ** 2) / max(pair_sketches[p][1], 1e-12) for p in pairs],
        dtype=float,
    )

    arc_bounds = [(0.0, None)] * n_arcs + [(None, None)]
    extra_r, extra_c, extra_v = [], [], []
    n_extra = 0
    if elastic_streams > 1 and elastic_slack_beta > 0.0:
        for d, (n_st, _n_src, _p_ids, _s_dems, s_init, steps) in mcf[
            "dst_plans"
        ].items():
            sink_edges = {
                int(e_ids[k])
                for _uid, _a_ids, n_ids, e_ids in steps
                for k in range(len(n_ids))
                if n_ids[k] < 0
            }
            c_sink = float(len(sink_edges))
            min_hops = np.full(n_st, 10**6, dtype=int)
            dag_cap = np.zeros(n_st, dtype=float)
            for uid, _a_ids, n_ids, _e_ids in reversed(steps):
                mh = min(
                    1 if n_ids[k] < 0 else 1 + int(min_hops[n_ids[k]])
                    for k in range(len(n_ids))
                )
                min_hops[uid] = mh
                sc = sum(
                    (1.0 if n_ids[k] < 0 else min(1.0, dag_cap[n_ids[k]]))
                    for k in range(len(n_ids))
                    if (1 if n_ids[k] < 0 else 1 + int(min_hops[n_ids[k]])) == mh
                )
                dag_cap[uid] = min(sc, c_sink) if c_sink > 0.0 else sc
            init_set = {int(u) for u in s_init}
            state_inflow = defaultdict(int)
            for _uid, _a_ids, n_ids, _e_ids in steps:
                for nxt in n_ids:
                    if nxt >= 0:
                        state_inflow[int(nxt)] += 1
            state_q = np.zeros(n_st, dtype=int)
            for u0 in init_set:
                state_q[u0] = elastic_streams
            for uid, a_ids, n_ids, _e_ids in steps:
                qu = int(state_q[uid])
                if qu > 1 and len(a_ids) >= 2:
                    mh = int(min_hops[uid])
                    max_ac = max(
                        (1.0 if n_ids[k] < 0 else min(1.0, dag_cap[n_ids[k]]))
                        for k in range(len(n_ids))
                        if (1 if n_ids[k] < 0 else 1 + int(min_hops[n_ids[k]])) == mh
                    )
                    k_eff = (
                        min(float(len(a_ids)), dag_cap[uid] / max_ac)
                        if max_ac > 1e-12
                        else float(len(a_ids))
                    )
                    denom = min(float(qu), k_eff)
                    if denom > 1.0 + 1e-9:
                        alpha = max(1.0, float(elastic_slack_beta)) / denom
                        if alpha < 1.0 - 1e-9:
                            if state_inflow[int(uid)] == 0:
                                # Source state: sum_{a in a_ids} x_a == s_dem / total_dem
                                src_matches = [
                                    _s_dems[idx]
                                    for idx, s_u in enumerate(s_init)
                                    if int(s_u) == int(uid)
                                ]
                                rhs_u = float(sum(src_matches)) / total_dem
                                for ai in a_ids:
                                    arc_bounds[int(ai)] = (0.0, alpha * rhs_u)
                            elif len(a_ids) <= 8:
                                for k in range(len(a_ids)):
                                    for j, aj in enumerate(a_ids):
                                        extra_r.append(n_extra)
                                        extra_c.append(int(aj))
                                        extra_v.append(
                                            (1.0 - alpha) if j == k else -alpha
                                        )
                                    n_extra += 1
                if qu > 1:
                    for nxt in n_ids:
                        if nxt >= 0:
                            state_q[int(nxt)] = max(state_q[int(nxt)], qu)

    def solve_lp(grad_arc, const_edge, w_edge=None):
        c = np.zeros(n_arcs + 1)
        if w_edge is not None:
            eps = 0.05
            c[:n_arcs] = eps * w_edge[arc_edge] * grad_arc
            c[n_arcs] = 1.0 - eps
        else:
            c[n_arcs] = 1.0
        ur = np.concatenate(
            [
                arc_edge,
                np.arange(n_edges, dtype=np.int32),
                np.array(extra_r, dtype=np.int32) + n_edges,
            ]
        )
        uc = np.concatenate(
            [
                np.arange(n_arcs, dtype=np.int32),
                np.full(n_edges, n_arcs, dtype=np.int32),
                np.array(extra_c, dtype=np.int32),
            ]
        )
        uv = np.concatenate(
            [grad_arc, np.full(n_edges, -1.0), np.array(extra_v, dtype=float)]
        )
        A_ub = coo_matrix((uv, (ur, uc)), shape=(n_edges + n_extra, n_arcs + 1)).tocsr()
        b_ub = np.concatenate([-const_edge, np.zeros(n_extra, dtype=float)])
        res = linprog(
            c,
            A_ub=A_ub,
            b_ub=b_ub,
            A_eq=eq,
            b_eq=rhs,
            bounds=arc_bounds,
            method="highs",
        )
        return np.maximum(res.x, 0.0) if (res.success and res.x is not None) else None

    x0 = solve_lp(np.full(n_arcs, total_dem), np.zeros(n_edges))
    if x0 is None:
        return fib
    z_scale = max(float(x0[-1]), 1e-6)

    def cgf_eval(Q, theta):
        a = theta * d_eff[:, None]
        em = np.exp(-a)
        denom = np.maximum((1.0 - Q) * em + Q, 1e-300)
        return (n_eff[:, None] * (a + np.log(denom))).sum(axis=0)

    def eval_bound(x):
        Q, reach = forward_walk(x, mcf)

        def obj(log_th):
            th = float(np.exp(log_th))
            lam = cgf_eval(Q, th)
            m = float(np.max(lam))
            return float((m + np.log(np.sum(np.exp(lam - m)))) / th)

        ctr = -np.log(z_scale)
        res = minimize_scalar(
            obj,
            bounds=(ctr - 5.0, ctr + 6.0),
            method="bounded",
            options={"xatol": 2e-2},
        )
        return float(res.fun), float(np.exp(res.x)), Q, reach

    def mm_step(cur_x, theta, Q, reach):
        lam = cgf_eval(Q, theta)
        g_cur = lam / theta
        w_e = np.exp(lam - np.max(lam))
        w_e /= max(float(w_e.sum()), 1e-300)
        a = theta * d_eff[:, None]
        em = np.exp(-a)
        denom = np.maximum((1.0 - Q) * em + Q, 1e-300)
        d_g_dq = (n_eff[:, None] * (1.0 - em) / denom) / theta
        scaled = (total_dem / totals)[:, None] * d_g_dq

        grad_arc = np.zeros(n_arcs)
        for d, (_n_st, _n_src, p_ids, s_dems, _, steps) in mcf["dst_plans"].items():
            R = reach[d]
            F = R * s_dems[:, None]
            F_tot = F.sum(axis=0)
            sc_d = scaled[p_ids]
            for uid, a_ids, _, e_ids in steps:
                ft = F_tot[uid]
                if ft > 1e-12:
                    pi = F[:, uid] / ft
                    grad_arc[a_ids] = pi @ sc_d[:, e_ids]
                else:
                    grad_arc[a_ids] = sc_d[:, e_ids].mean(axis=0)
        lin_cur = np.bincount(
            arc_edge, weights=grad_arc * cur_x[:-1], minlength=n_edges
        )
        const_edge = g_cur - lin_cur
        return solve_lp(grad_arc, const_edge, w_edge=w_e)

    def run_single(x_init):
        cur_x = x_init.copy()
        best_val, th_opt, Q, reach = eval_bound(cur_x)
        best_x = cur_x.copy()
        for sc in (0.15, 0.40, 0.75, 1.0):
            th = max(th_opt * sc, 1e-9)
            for _ in range(2):
                nxt = mm_step(cur_x, th, Q, reach)
                if nxt is None:
                    break
                cur_x = nxt
                val, new_th, Q, reach = eval_bound(cur_x)
                if val < best_val - 1e-7:
                    best_val = val
                    best_x = cur_x.copy()
                    th_opt = new_th
        cur_x = best_x.copy()
        best_val, th, Q, reach = eval_bound(cur_x)
        for _ in range(8):
            nxt = mm_step(cur_x, th, Q, reach)
            if nxt is None:
                break
            best_step = None
            for alpha in (1.0, 0.5, 0.25):
                try_x = (1.0 - alpha) * cur_x + alpha * nxt
                val, new_th, tQ, tR = eval_bound(try_x)
                target = best_val - 1e-7 if best_step is None else best_step[1] - 1e-9
                if val < target:
                    best_step = (try_x, val, new_th, tQ, tR)
            if best_step is not None:
                try_x, best_val, th, Q, reach = best_step
                best_x = try_x.copy()
                cur_x = try_x
            else:
                break
        return best_x, best_val

    best_x, best_val = run_single(x0)
    for _ in range(n_starts - 1):
        xp = solve_lp(
            total_dem * (1.0 + rng.uniform(-0.08, 0.08, size=n_arcs)), np.zeros(n_edges)
        )
        if xp is not None:
            cx, cv = run_single(xp)
            if cv < best_val:
                best_val = cv
                best_x = cx

    arc_flow = defaultdict(dict)
    for i, (d, u, uc, v, _vc, e) in enumerate(mcf["arcs"]):
        arc_flow[(d, u, uc)][(v, e)] = float(best_x[i])

    new_fib = {}
    for st, hops in fib.items():
        if st in arc_flow and sum(arc_flow[st].values()) > 1e-12:
            raw_w = [arc_flow[st].get((v, e), 0.0) for v, _, e, _ in hops]
            mx = max(raw_w)
            kept = [
                (v, vc, e, max(1, min(252, round(w / mx * 252.0))))
                for (v, vc, e, _), w in zip(hops, raw_w)
                if w >= 0.002 * mx
            ]
            new_fib[st] = kept if kept else [(hops[0][0], hops[0][1], hops[0][2], 1)]
        else:
            new_fib[st] = hops
    return new_fib


def eval_mc_fib(fib, flows, n_edges, trials=1000, rng=None):
    state_cdf = {}
    for st, hops in fib.items():
        ws = np.array([float(h[3]) for h in hops], dtype=float)
        ws /= ws.sum()
        state_cdf[st] = (hops, np.cumsum(ws))

    loads = np.zeros((trials, n_edges), dtype=float)
    for s, d, demand in flows:
        cur_nodes = np.full(trials, s, dtype=np.int32)
        cur_ctx = np.zeros(trials, dtype=np.int8)
        active = cur_nodes != d
        steps = 0
        while np.any(active) and steps < 16:
            steps += 1
            act_idx = np.where(active)[0]
            pairs_nc = np.unique(
                np.stack([cur_nodes[act_idx], cur_ctx[act_idx]], axis=1), axis=0
            )
            for node, c_int in pairs_nc:
                ctx = "spray" if c_int == 0 else "pointing"
                st = (d, int(node), ctx)
                sub = act_idx[
                    (cur_nodes[act_idx] == node) & (cur_ctx[act_idx] == c_int)
                ]
                if st not in state_cdf:
                    active[sub] = False
                    continue
                hops, cdf = state_cdf[st]
                if len(hops) == 1:
                    nxt_v, nxt_c, e, _ = hops[0]
                    loads[sub, e] += demand
                    cur_nodes[sub] = nxt_v
                    cur_ctx[sub] = 0 if nxt_c == "spray" else 1
                else:
                    u = rng.random(len(sub))
                    ch = np.minimum(np.searchsorted(cdf, u), len(hops) - 1)
                    for k, (nxt_v, nxt_c, e, _) in enumerate(hops):
                        m_idx = sub[ch == k]
                        if len(m_idx) == 0:
                            continue
                        loads[m_idx, e] += demand
                        cur_nodes[m_idx] = nxt_v
                        cur_ctx[m_idx] = 0 if nxt_c == "spray" else 1
            active = cur_nodes != d
    peaks = loads.max(axis=1)
    return float(peaks.mean()), float(np.percentile(peaks, 95))


def make_workloads(hosts, rng):
    n_hosts = len(hosts)
    workloads = []

    ring_1qp = [(hosts[i], hosts[(i + 1) % n_hosts], 100.0) for i in range(n_hosts)]
    workloads.append(("ring-1qp", ring_1qp))

    ring_4qp = [
        (hosts[i], hosts[(i + 1) % n_hosts], 25.0)
        for i in range(n_hosts)
        for _ in range(4)
    ]
    workloads.append(("ring-4qp", ring_4qp))

    perm = list(hosts)
    rng.shuffle(perm)
    for i in range(n_hosts):
        if perm[i] == hosts[i]:
            j = (i + 1) % n_hosts
            perm[i], perm[j] = perm[j], perm[i]
    sk_1qp = [
        (hosts[i], perm[i], 100.0 if i < n_hosts // 2 else 25.0) for i in range(n_hosts)
    ]
    workloads.append(("skewed-perm-1qp", sk_1qp))

    experts = hosts[: min(8, n_hosts)]
    moe_1qp = [(s, d, 50.0) for s in experts for d in experts if s != d]
    workloads.append(("moe-8-1qp", moe_1qp))

    mixed = list(ring_1qp)
    for i in range(n_hosts):
        for j in range(1, min(5, n_hosts)):
            s, d = hosts[i], hosts[(i + j) % n_hosts]
            for _ in range(20):
                mixed.append((s, d, 1.5))
    workloads.append(("neocloud-mixed", mixed))
    return workloads


def flows_to_sketch(flows, noise_sigma=0.0, rng=None):
    by_p = defaultdict(list)
    for s, d, w in flows:
        by_p[(s, d)].append(w)
    sk = {}
    for p, ws in by_p.items():
        f = float(np.exp(rng.normal(0.0, noise_sigma))) if noise_sigma > 0 else 1.0
        arr = np.array(ws, dtype=float) * f
        sk[p] = (float(arr.sum()), float((arr**2).sum()))
    return sk


def eval_elastic_maxmin_mbps(
    fib, pairs, qps_per_pair, link_mbps, n_edges, trials=300, rng=None
):
    """Evaluate closed-loop max-min fair aggregate goodput (Mbps) across `qps_per_pair` elastic QPs."""
    state_cdf = {}
    for st, hops in fib.items():
        ws = np.array([float(h[3]) for h in hops], dtype=float)
        ws /= ws.sum()
        state_cdf[st] = (hops, np.cumsum(ws))

    totals_mbps = np.zeros(trials, dtype=float)
    for _t in range(trials):
        paths = []
        edge_qps = defaultdict(list)
        for s, d in pairs:
            for _q in range(qps_per_pair):
                cur = s
                ctx = "spray"
                edges_used = []
                for _step in range(12):
                    if cur == d:
                        break
                    st = (d, cur, ctx)
                    if st not in state_cdf:
                        break
                    hops, cdf = state_cdf[st]
                    if len(hops) == 1:
                        nxt_v, nxt_c, e, _ = hops[0]
                    else:
                        idx = min(
                            int(np.searchsorted(cdf, rng.random())), len(hops) - 1
                        )
                        nxt_v, nxt_c, e, _ = hops[idx]
                    edges_used.append(e)
                    cur = nxt_v
                    ctx = nxt_c
                qid = len(paths)
                paths.append(edges_used)
                for e in edges_used:
                    edge_qps[e].append(qid)

        rem_cap = np.full(n_edges, float(link_mbps), dtype=float)
        cnt = np.zeros(n_edges, dtype=int)
        for e, qlist in edge_qps.items():
            cnt[e] = len(qlist)
        frozen = np.zeros(len(paths), dtype=bool)
        rates = np.zeros(len(paths), dtype=float)
        unfrozen_left = len(paths)
        while unfrozen_left > 0:
            active_e = np.where(cnt > 0)[0]
            if active_e.size == 0:
                break
            shares = rem_cap[active_e] / cnt[active_e]
            r_min = float(np.min(shares))
            tight_edges = active_e[shares <= r_min + 1e-9]
            to_freeze = set()
            for e in tight_edges:
                for qid in edge_qps[int(e)]:
                    if not frozen[qid]:
                        to_freeze.add(qid)
            if not to_freeze:
                break
            for qid in to_freeze:
                frozen[qid] = True
                rates[qid] = r_min
                unfrozen_left -= 1
                for e in paths[qid]:
                    rem_cap[e] = max(0.0, rem_cap[e] - r_min)
                    cnt[e] -= 1
        totals_mbps[_t] = float(rates.sum())
    return float(totals_mbps.mean()), float(np.percentile(totals_mbps, 5))


def main():
    rng = np.random.default_rng(202616)
    topos = [
        (
            "Damaged Clos(16, 4) — 8 disjoint leaf-spine down",
            build_clos(
                16,
                4,
                [
                    (0, 17),
                    (1, 16),
                    (2, 19),
                    (3, 18),
                    (4, 17),
                    (5, 16),
                    (6, 19),
                    (7, 18),
                ],
            ),
        ),
        (
            "Damaged Fat-Tree k=4 — 4 agg-core down",
            build_fattree(4, [(6, 0), (11, 2), (14, 1), (19, 3)]),
        ),
        (
            "Damaged Fat-Tree k=6 — 6 agg-core down",
            build_fattree(6, [(12, 0), (12, 1), (19, 3), (26, 6), (30, 2), (37, 4)]),
        ),
    ]

    for tname, (n_r, hosts, adj, edges, tiers) in topos:
        n_edges = len(edges)
        fib_spf = build_permitted_fibs(n_r, hosts, adj, tiers, "spf_ecmp")
        fib_wcmp = build_permitted_fibs(n_r, hosts, adj, tiers, "wcmp")
        fib_cap = build_permitted_fibs(n_r, hosts, adj, tiers, "spray_spf_cap_d2")
        workloads = make_workloads(hosts, rng)

        print(f"### {tname} ({n_r} routers, {len(hosts)} hosts, {n_edges} dir-edges)")
        print(
            "| Workload | `spf_ecmp` | `wcmp` | `spray_cap_d2` | `wcmp+Chernoff` | "
            "`spray+Chernoff` | `spray+Ch(±25%)` | Best vs WCMP |"
        )
        print("| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for wname, flows in workloads:
            sk_exact = flows_to_sketch(flows)
            sk_noisy = flows_to_sketch(flows, noise_sigma=0.25, rng=rng)

            fib_wcmp_ch = solve_chernoff_sketch_fib(
                fib_wcmp, sk_exact, n_edges, rng, n_starts=3
            )
            fib_sp_ch = solve_chernoff_sketch_fib(
                fib_cap, sk_exact, n_edges, rng, n_starts=3
            )
            fib_sp_chn = solve_chernoff_sketch_fib(
                fib_cap, sk_noisy, n_edges, rng, n_starts=3
            )

            seed = int(rng.integers(0, 1_000_000_000))
            vals = []
            for f in (fib_spf, fib_wcmp, fib_cap, fib_wcmp_ch, fib_sp_ch, fib_sp_chn):
                m, _p95 = eval_mc_fib(
                    f, flows, n_edges, trials=800, rng=np.random.default_rng(seed)
                )
                vals.append(m)
            gain = (vals[4] / vals[1] - 1.0) * 100.0
            print(
                f"| `{wname}` | {vals[0]:.1f} | {vals[1]:.1f} | {vals[2]:.1f} | "
                f"{vals[3]:.1f} | **{vals[4]:.1f}** | {vals[5]:.1f} | **{gain:+.1f}%** |"
            )
        print()

    print(
        "### Closed-Loop Elastic 4-QP Permutation Goodput Ablation (Max-Min Fair Mbps)"
    )
    print(
        "| Damaged Fabric (`linkRateMbps`) | `wcmp` | `spray_cap_d2` | "
        "C17 `Ch(n_eff=1)` | `Elastic Cap (β=1.5)` | **Per-QP `Ch(n_eff=4)`** | Per-QP vs WCMP |"
    )
    print("| :--- | ---: | ---: | ---: | ---: | ---: | ---: |")
    link_rates = [25.0, 25.0, 20.0]
    for (tname, (n_r, hosts, adj, edges, tiers)), link_mbps in zip(topos, link_rates):
        n_edges = len(edges)
        fib_wcmp = build_permitted_fibs(n_r, hosts, adj, tiers, "wcmp")
        fib_cap = build_permitted_fibs(n_r, hosts, adj, tiers, "spray_spf_cap_d2")
        n_h = len(hosts)
        heavy_idx = {0, n_h // 4, n_h // 2, (3 * n_h) // 4}
        perm_pairs = [(hosts[i], hosts[(i + 2) % n_h]) for i in range(n_h)]

        # 1. Campaign 17 buggy sketch: 1-QP aggregated + 400 vs 100 skew on write-bulk
        sk_c17_bug = {
            (hosts[i], hosts[(i + 2) % n_h]): (
                400.0 if i in heavy_idx else 100.0,
                (400.0 if i in heavy_idx else 100.0) ** 2,
            )
            for i in range(n_h)
        }
        # 2. Per-QP 4-QP equal-volume sketch (n_eff = 4): sum_d = 100, sum_d2 = 4 * 25^2 = 2500
        sk_4qp = {p: (100.0, 2500.0) for p in perm_pairs}

        fib_ch_bug = solve_chernoff_sketch_fib(
            fib_cap, sk_c17_bug, n_edges, rng, n_starts=2, elastic_streams=1
        )
        fib_ch_elastic4 = solve_chernoff_sketch_fib(
            fib_cap,
            sk_4qp,
            n_edges,
            rng,
            n_starts=2,
            elastic_streams=4,
            elastic_slack_beta=1.5,
        )
        fib_ch_per_qp4 = solve_chernoff_sketch_fib(
            fib_cap, sk_4qp, n_edges, rng, n_starts=2, elastic_streams=1
        )

        seed = 20261704
        mbps = []
        for f in (fib_wcmp, fib_cap, fib_ch_bug, fib_ch_elastic4, fib_ch_per_qp4):
            mean_m, _p5 = eval_elastic_maxmin_mbps(
                f,
                perm_pairs,
                qps_per_pair=4,
                link_mbps=link_mbps,
                n_edges=n_edges,
                trials=300,
                rng=np.random.default_rng(seed),
            )
            mbps.append(mean_m)
        delta_vs_wcmp = (mbps[4] / mbps[0] - 1.0) * 100.0
        short = tname.split(" — ")[0]
        print(
            f"| {short} (`{int(link_mbps)} Mbps`) | {mbps[0]:.1f} | {mbps[1]:.1f} | "
            f"{mbps[2]:.1f} | {mbps[3]:.1f} | **{mbps[4]:.1f}** | **{delta_vs_wcmp:+.1f}%** |"
        )
    print()


if __name__ == "__main__":
    main()

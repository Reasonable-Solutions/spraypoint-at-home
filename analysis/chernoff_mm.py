"""Self-tilting Chernoff CGF Majorization-Minimization (`Chernoff-MM`).

HiGHS-backed Python companion library to `crates/chernoff-mm` for:
  1. Single-stage bipartite oblivious dispatch (`solve_bipartite_chernoff`)
  2. Multi-hop loop-free forwarding DAG weight optimization (`solve_dag_chernoff`)
  3. Two-counter `(sum_d, sum_d2)` telemetry sketches (`FlowSketch`)

Mathematical core:
  For known item sizes `{d_{ir}}`,
    Lambda_j(x; theta) = sum_{i,r} log(1 - x_{ij} + x_{ij} * exp(theta * d_{ir} * c_{ij}))
  is strictly concave in x for every theta > 0 and yields the provable upper bound
    E[max_j L_j(x)] <= min_{theta > 0} (1/theta) * log(sum_j exp(Lambda_j(x; theta))).
  Substituting `FlowSketch(sum_d, sum_d2)` (`d_eff = sum_d2 / sum_d`, `n_eff = sum_d^2 / sum_d2`)
  defines the corresponding two-moment CGF surrogate matching 1st and 2nd cumulants.
  Each MM step linearizes `g_j = Lambda_j / theta` into `g_hat_j(x)` and solves the outer
  max-envelope LP (`min_x max_j g_hat_j(x)`), followed by damped line search on the exact
  LogSumExp objective `B(x)`.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
from scipy import sparse
from scipy.optimize import linprog, minimize_scalar


@dataclass(frozen=True)
class FlowSketch:
    """Two-counter telemetry sketch `(sum_d, sum_d2)` for a traffic/job class."""

    sum_d: float
    sum_d2: float

    @classmethod
    def from_items(cls, items) -> "FlowSketch":
        arr = np.asarray(items, dtype=float)
        arr = arr[arr > 0.0]
        if arr.size == 0:
            return cls(0.0, 0.0)
        return cls(float(arr.sum()), float((arr * arr).sum()))

    @property
    def effective_size(self) -> float:
        return self.sum_d2 / self.sum_d if self.sum_d > 1e-15 else 0.0

    @property
    def effective_count(self) -> float:
        return (self.sum_d * self.sum_d) / self.sum_d2 if self.sum_d2 > 1e-15 else 1.0


def _compress_workloads(workloads):
    """Accept either list[FlowSketch] or list[list[float]]; return compressed (d_vals, counts)."""
    comp = []
    totals = np.zeros(len(workloads), dtype=float)
    for i, item in enumerate(workloads):
        if isinstance(item, FlowSketch):
            d = np.array([[item.effective_size]], dtype=float)
            c = np.array([[item.effective_count]], dtype=float)
            comp.append((d, c))
            totals[i] = item.sum_d
        else:
            cnt = Counter(float(v) for v in item if float(v) > 0.0)
            if not cnt:
                comp.append((np.array([[0.0]]), np.array([[1.0]])))
                totals[i] = 0.0
            else:
                d = np.array(list(cnt.keys()), dtype=float)[:, None]
                c = np.array(list(cnt.values()), dtype=float)[:, None]
                comp.append((d, c))
                totals[i] = float((d * c).sum())
    return comp, totals


def _solve_bipartite_lp(edges, n, m, grad_edge, const_res):
    e_cnt = len(edges)
    c = np.zeros(e_cnt + 1)
    c[e_cnt] = 1.0
    a_eq = sparse.csr_matrix(
        (np.ones(e_cnt), (edges[:, 0], np.arange(e_cnt))), shape=(n, e_cnt + 1)
    )
    b_eq = np.ones(n)
    rows_ub = np.concatenate([edges[:, 1], np.arange(m)])
    cols_ub = np.concatenate([np.arange(e_cnt), np.full(m, e_cnt)])
    data_ub = np.concatenate([grad_edge, np.full(m, -1.0)])
    a_ub = sparse.csr_matrix((data_ub, (rows_ub, cols_ub)), shape=(m, e_cnt + 1))
    b_ub = -const_res
    res = linprog(
        c,
        A_ub=a_ub,
        b_ub=b_ub,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=[(0.0, 1.0)] * e_cnt + [(None, None)],
        method="highs",
    )
    if not res.success or res.x is None:
        return None
    x = np.zeros((n, m), dtype=float)
    x[edges[:, 0], edges[:, 1]] = np.clip(res.x[:e_cnt], 0.0, 1.0)
    x /= np.maximum(x.sum(axis=1, keepdims=True), 1e-12)
    return x


def exact_chernoff_bound_bipartite(x, cost, workloads, mask, z_scale=None):
    """Compute exact self-tilting Chernoff bound `min_{theta>0} (1/theta) log sum_j exp(Lambda_j)`."""
    comp, totals = _compress_workloads(workloads)
    n, m = cost.shape
    mask_rows = [np.where(mask[i])[0] for i in range(n)]
    if z_scale is None:
        mu = ((cost * totals[:, None]) * x).sum(axis=0)
        z_scale = max(float(np.max(mu)), 1e-6)

    def obj(log_theta):
        th = float(np.exp(log_theta))
        lam = np.zeros(m, dtype=float)
        for i in range(n):
            js = mask_rows[i]
            d, cnt = comp[i]
            a = th * (d * cost[i, js][None, :])
            em = np.exp(-a)
            xv = x[i, js][None, :]
            denom = np.maximum((1.0 - xv) * em + xv, 1e-300)
            lam[js] += (cnt * (a + np.log(denom))).sum(axis=0)
        mx = float(np.max(lam))
        return float((mx + np.log(np.sum(np.exp(lam - mx)))) / th)

    center = -np.log(max(z_scale, 1e-6))
    res = minimize_scalar(
        obj,
        bounds=(center - 5.0, center + 6.0),
        method="bounded",
        options={"xatol": 1e-2},
    )
    return float(res.fun), float(np.exp(res.x))


def blend_bipartite_weights(x_primary, x_fallback, lam: float) -> np.ndarray:
    """Row-stochastic convex blend `(1 - lam) * x_primary + lam * x_fallback` (`lam in [0, 1]`)."""
    xp = np.asarray(x_primary, dtype=float)
    xf = np.asarray(x_fallback, dtype=float)
    w = float(np.clip(lam, 0.0, 1.0))
    out = np.maximum((1.0 - w) * xp + w * xf, 0.0)
    rs = out.sum(axis=1, keepdims=True)
    return np.where(rs > 1e-15, out / np.maximum(rs, 1e-15), xf)


def calibrate_bipartite_blend(
    cost,
    mask,
    workloads_cur,
    x_prev_primary,
    x_fallback,
    x_cur_primary,
    *,
    grid_steps: int = 21,
) -> tuple[np.ndarray, float]:
    """Causal walk-forward operational convex-blend safeguard (`Chernoff-AutoBlend`).

    Scores `(1 - lam) * x_prev_primary + lam * x_fallback` on the just-completed window
    `workloads_cur` via the closed-form two-moment Chernoff CGF bound across `grid_steps`
    in `[0, 1]`, and returns `((1 - lam_star) * x_cur_primary + lam_star * x_fallback, lam_star)`.
    """
    cost_arr = np.asarray(cost, dtype=float)
    mask_arr = np.asarray(mask, dtype=bool)
    best_b = float("inf")
    lam_star = 0.0
    for lam in np.linspace(0.0, 1.0, max(2, int(grid_steps))):
        xc = blend_bipartite_weights(x_prev_primary, x_fallback, float(lam))
        b_val, _ = exact_chernoff_bound_bipartite(xc, cost_arr, workloads_cur, mask_arr)
        if b_val < best_b - 1e-9:
            best_b = b_val
            lam_star = float(lam)
    return blend_bipartite_weights(x_cur_primary, x_fallback, lam_star), lam_star


def solve_bipartite_chernoff(
    cost,
    mask,
    workloads,
    *,
    continuation_scales=(0.15, 0.40, 0.75, 1.0),
    stage_iters=2,
    polish_iters=8,
    multi_starts=6,
    seed=2026,
):
    """
    Solve single-stage bipartite oblivious dispatch via theta-continuation Chernoff-MM.

    Parameters
    ----------
    cost : (N, M) ndarray of positive per-unit costs c_{ij}.
    mask : (N, M) bool ndarray of eligible (class, resource) edges.
    workloads : list of N `FlowSketch` objects or list of N item-size lists.

    Returns
    -------
    dict with keys: `x` ((N, M) dispatch probabilities), `chernoff_bound`, `theta_star`, `expected_peak`.
    """
    cost = np.asarray(cost, dtype=float)
    mask = np.asarray(mask, dtype=bool)
    n, m = cost.shape
    edges = np.argwhere(mask)
    mask_rows = [np.where(mask[i])[0] for i in range(n)]
    comp, totals = _compress_workloads(workloads)
    m_cost = cost * totals[:, None]

    # Fast vectorized path when every class is a 1-point sketch (e.g., FlowSketch)
    single_point = all(d.shape[0] == 1 for d, _ in comp)
    if single_point:
        d_eff_e = np.array([comp[i][0][0, 0] for i in edges[:, 0]], dtype=float)
        n_eff_e = np.array([comp[i][1][0, 0] for i in edges[:, 0]], dtype=float)
        w_e = d_eff_e * cost[edges[:, 0], edges[:, 1]]
        ei, ej = edges[:, 0], edges[:, 1]

    x0 = _solve_bipartite_lp(edges, n, m, m_cost[edges[:, 0], edges[:, 1]], np.zeros(m))
    if x0 is None:
        raise ValueError("bipartite problem is infeasible")
    z_scale = max(float(np.max((m_cost * x0).sum(axis=0))), 1e-6)

    def cgf_and_grad(x, theta):
        if single_point:
            xv = x[ei, ej]
            a = theta * w_e
            em = np.exp(-a)
            denom = np.maximum((1.0 - xv) * em + xv, 1e-300)
            lam = np.bincount(ej, weights=n_eff_e * (a + np.log(denom)), minlength=m)
            grad_e = n_eff_e * (1.0 - em) / (denom * theta)
            return lam / theta, grad_e
        lam = np.zeros(m, dtype=float)
        grad = np.zeros((n, m), dtype=float)
        for i in range(n):
            js = mask_rows[i]
            d, cnt = comp[i]
            a = theta * (d * cost[i, js][None, :])
            em = np.exp(-a)
            xv = x[i, js][None, :]
            denom = np.maximum((1.0 - xv) * em + xv, 1e-300)
            lam[js] += (cnt * (a + np.log(denom))).sum(axis=0)
            grad[i, js] = (cnt * (1.0 - em) / denom).sum(axis=0) / theta
        return lam / theta, grad[edges[:, 0], edges[:, 1]]

    def eval_bound(x):
        def obj(log_th):
            th = float(np.exp(log_th))
            g, _ = cgf_and_grad(x, th)
            lam = th * g
            mx = float(np.max(lam))
            return float((mx + np.log(np.sum(np.exp(lam - mx)))) / th)

        center = -np.log(z_scale)
        res = minimize_scalar(
            obj,
            bounds=(center - 5.0, center + 6.0),
            method="bounded",
            options={"xatol": 1e-2},
        )
        return float(res.fun), float(np.exp(res.x))

    def run_single(x_init):
        cur_x = x_init.copy()
        best_val, th_opt = eval_bound(cur_x)
        best_x = cur_x.copy()
        for sc in continuation_scales:
            th = max(th_opt * sc, 1e-9)
            for _ in range(stage_iters):
                g_cur, grad_e = cgf_and_grad(cur_x, th)
                lin = np.bincount(
                    edges[:, 1],
                    weights=grad_e * cur_x[edges[:, 0], edges[:, 1]],
                    minlength=m,
                )
                nxt = _solve_bipartite_lp(edges, n, m, grad_e, g_cur - lin)
                if nxt is None:
                    break
                diff = float(np.max(np.abs(nxt - cur_x)))
                cur_x = nxt
                val, new_th = eval_bound(cur_x)
                if val < best_val - 1e-7:
                    best_val = val
                    best_x = cur_x.copy()
                    th_opt = new_th
                if diff < 1e-4:
                    break
        cur_x = best_x.copy()
        th = th_opt
        for _ in range(polish_iters):
            g_cur, grad_e = cgf_and_grad(cur_x, th)
            lin = np.bincount(
                edges[:, 1],
                weights=grad_e * cur_x[edges[:, 0], edges[:, 1]],
                minlength=m,
            )
            nxt = _solve_bipartite_lp(edges, n, m, grad_e, g_cur - lin)
            if nxt is None:
                break
            val, new_th = eval_bound(nxt)
            if val < best_val - 1e-7:
                best_val = val
                best_x = nxt.copy()
                cur_x = nxt
                th = new_th
            else:
                break
        return best_x, best_val, th

    best_x, best_val, best_th = run_single(x0)
    rng = np.random.default_rng(seed)
    starts = []
    if multi_starts >= 2:
        x_uni = mask.astype(float)
        x_uni /= x_uni.sum(axis=1, keepdims=True)
        starts.append(x_uni)
    if multi_starts >= 3:
        x_arg = np.zeros_like(x0)
        x_arg[np.arange(n), np.argmax(x0, axis=1)] = 1.0
        starts.append(0.75 * x_arg + 0.25 * x0)
    while len(starts) + 1 < multi_starts:
        noise = rng.uniform(-0.12, 0.12, size=x0.shape) * mask
        xp = np.clip(x0 + noise, 0.0, 1.0) * mask
        rs = xp.sum(axis=1, keepdims=True)
        xp = np.where(rs > 1e-12, xp / np.maximum(rs, 1e-12), x0)
        starts.append(xp)

    for xp in starts:
        cx, cv, ct = run_single(xp)
        if cv < best_val:
            best_val = cv
            best_x = cx
            best_th = ct

    expected_peak = float(np.max((m_cost * best_x).sum(axis=0)))
    return {
        "x": best_x,
        "chernoff_bound": best_val,
        "theta_star": best_th,
        "expected_peak": expected_peak,
    }


def solve_dag_chernoff(
    arcs,
    edge_capacities,
    demands,
    *,
    continuation_scales=(0.15, 0.40, 0.75, 1.0),
    stage_iters=2,
    polish_iters=8,
    multi_starts=3,
    seed=2026,
):
    """
    Solve multi-hop loop-free forwarding DAG weight optimization via Chernoff-MM.

    Parameters
    ----------
    arcs : list of `(dst, from_state, to_state_or_None, edge_idx)` tuples.
    edge_capacities : sequence of positive capacities `C_e`.
    demands : list of `(dst, src_state, FlowSketch)` tuples.

    Returns
    -------
    dict with keys: `arc_flows`, `chernoff_bound`, `theta_star`.
    """
    caps = np.asarray(edge_capacities, dtype=float)
    inv_caps = 1.0 / caps
    n_arcs = len(arcs)
    n_edges = len(caps)
    n_pairs = len(demands)
    if n_arcs == 0 or n_pairs == 0:
        raise ValueError("empty DAG problem")

    totals = np.array([d[2].sum_d for d in demands], dtype=float)
    d_eff = np.array([d[2].effective_size for d in demands], dtype=float)
    n_eff = np.array([d[2].effective_count for d in demands], dtype=float)
    total_demand = float(totals.sum())
    if total_demand <= 1e-15:
        raise ValueError("zero total demand")

    states = sorted(
        {(a[0], a[1]) for a in arcs}
        | {(a[0], a[2]) for a in arcs if a[2] is not None}
        | {(d[0], d[1]) for d in demands}
    )
    st_idx = {st: i for i, st in enumerate(states)}
    er, ec, ev = [], [], []
    for i, (dst, u, v, _) in enumerate(arcs):
        er.append(st_idx[(dst, u)])
        ec.append(i)
        ev.append(1.0)
        if v is not None:
            er.append(st_idx[(dst, v)])
            ec.append(i)
            ev.append(-1.0)
    eq = sparse.coo_matrix((ev, (er, ec)), shape=(len(states), n_arcs + 1)).tocsr()
    rhs = np.zeros(len(states), dtype=float)
    for dst, src_st, sk in demands:
        rhs[st_idx[(dst, src_st)]] += sk.sum_d / total_demand

    by_dst_state = defaultdict(list)
    dst_states = defaultdict(set)
    for i, (dst, u, v, e) in enumerate(arcs):
        by_dst_state[(dst, u)].append((i, v, e))
        dst_states[dst].add(u)
        if v is not None:
            dst_states[dst].add(v)
    pairs_by_dst = defaultdict(list)
    for pi, (dst, src_st, _) in enumerate(demands):
        pairs_by_dst[dst].append((pi, src_st))
        dst_states[dst].add(src_st)

    dst_plans = {}
    for dst, plist in pairs_by_dst.items():
        sts = dst_states[dst]
        indeg = {s: 0 for s in sts}
        adj = defaultdict(list)
        for s in sts:
            for _, v, _ in by_dst_state.get((dst, s), []):
                if v is not None:
                    adj[s].append(v)
                    indeg[v] += 1
        q = [s for s, deg in indeg.items() if deg == 0]
        order = []
        while q:
            u = q.pop()
            order.append(u)
            for v in adj[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    q.append(v)
        if len(order) != len(sts):
            raise ValueError(f"forwarding graph for dst={dst} contains a cycle")
        lid = {s: i for i, s in enumerate(order)}
        p_ids = np.array([pi for pi, _ in plist], dtype=np.int32)
        s_dems = totals[p_ids]
        s_init = np.array([lid[src_st] for _, src_st in plist], dtype=np.int32)
        steps = []
        for uid, s in enumerate(order):
            outs = by_dst_state.get((dst, s), [])
            if not outs:
                continue
            steps.append(
                (
                    uid,
                    np.array([o[0] for o in outs], dtype=np.int32),
                    np.array(
                        [-1 if o[1] is None else lid[o[1]] for o in outs],
                        dtype=np.int32,
                    ),
                    np.array([o[2] for o in outs], dtype=np.int32),
                )
            )
        dst_plans[dst] = (len(order), len(plist), p_ids, s_dems, s_init, steps)

    arc_edge = np.array([a[3] for a in arcs], dtype=np.int32)

    def solve_rows_lp(ur_list, uc_list, uv_list, const_edge):
        c = np.zeros(n_arcs + 1)
        c[n_arcs] = 1.0
        ur = np.concatenate(
            [np.asarray(ur_list, dtype=np.int32), np.arange(n_edges, dtype=np.int32)]
        )
        uc = np.concatenate(
            [
                np.asarray(uc_list, dtype=np.int32),
                np.full(n_edges, n_arcs, dtype=np.int32),
            ]
        )
        uv = np.concatenate([np.asarray(uv_list, dtype=float), np.full(n_edges, -1.0)])
        a_ub = sparse.coo_matrix((uv, (ur, uc)), shape=(n_edges, n_arcs + 1)).tocsr()
        res = linprog(
            c,
            A_ub=a_ub,
            b_ub=-const_edge,
            A_eq=eq,
            b_eq=rhs,
            bounds=[(0.0, None)] * n_arcs + [(None, None)],
            method="highs",
        )
        return np.maximum(res.x, 0.0) if (res.success and res.x is not None) else None

    def solve_lp(grad_arc, const_edge):
        return solve_rows_lp(
            arc_edge, np.arange(n_arcs, dtype=np.int32), grad_arc, const_edge
        )

    base_grad = total_demand * inv_caps[arc_edge]
    x0 = solve_lp(base_grad, np.zeros(n_edges))
    if x0 is None:
        raise ValueError("DAG flow problem is infeasible")
    z_scale = max(float(x0[-1]), 1e-6)

    def forward_walk(x):
        q_mat = np.zeros((n_pairs, n_edges), dtype=float)
        reach = {}
        for dst, (n_st, n_src, p_ids, _, s_init, steps) in dst_plans.items():
            r_mat = np.zeros((n_src, n_st), dtype=float)
            r_mat[np.arange(n_src), s_init] = 1.0
            q_sub = np.zeros((n_src, n_edges), dtype=float)
            for uid, a_ids, n_ids, e_ids in steps:
                ru = r_mat[:, uid]
                if not np.any(ru > 1e-15):
                    continue
                vals = np.maximum(x[a_ids], 0.0)
                s = float(vals.sum())
                pr = vals / s if s > 1e-12 else np.full(len(a_ids), 1.0 / len(a_ids))
                for k in range(len(a_ids)):
                    if pr[k] <= 1e-15:
                        continue
                    tr = ru * pr[k]
                    q_sub[:, e_ids[k]] += tr
                    if n_ids[k] >= 0:
                        r_mat[:, n_ids[k]] += tr
            q_mat[p_ids] = q_sub
            reach[dst] = r_mat
        return q_mat, reach

    def cgf_eval(q_mat, theta):
        a = theta * (d_eff[:, None] * inv_caps[None, :])
        em = np.exp(-a)
        denom = np.maximum((1.0 - q_mat) * em + q_mat, 1e-300)
        return (n_eff[:, None] * (a + np.log(denom))).sum(axis=0)

    def eval_bound(x):
        q_mat, reach = forward_walk(x)

        def obj(log_th):
            th = float(np.exp(log_th))
            lam = cgf_eval(q_mat, th)
            mx = float(np.max(lam))
            return float((mx + np.log(np.sum(np.exp(lam - mx)))) / th)

        center = -np.log(z_scale)
        res = minimize_scalar(
            obj,
            bounds=(center - 5.0, center + 6.0),
            method="bounded",
            options={"xatol": 2e-2},
        )
        return float(res.fun), float(np.exp(res.x)), q_mat, reach

    def mm_step(cur_x, theta, q_mat, reach):
        g_cur = cgf_eval(q_mat, theta) / theta
        a = theta * (d_eff[:, None] * inv_caps[None, :])
        em = np.exp(-a)
        denom = np.maximum((1.0 - q_mat) * em + q_mat, 1e-300)
        d_g_dq = (n_eff[:, None] * (1.0 - em) / denom) / theta
        scaled = (total_demand / totals)[:, None] * d_g_dq

        ur_list = []
        uc_list = []
        uv_list = []
        lin_cur = np.zeros(n_edges, dtype=float)
        for dst, (n_st, _, p_ids, s_dems, _, steps) in dst_plans.items():
            r_mat = reach[dst]
            f_mat = r_mat * s_dems[:, None]
            f_tot = f_mat.sum(axis=0)
            sc_d = scaled[p_ids]

            p_reach = [{} for _ in range(n_st)]
            for uid, a_ids, n_ids, e_ids in reversed(steps):
                vals = np.maximum(cur_x[a_ids], 0.0)
                s = float(vals.sum())
                pr = vals / s if s > 1e-12 else np.full(len(a_ids), 1.0 / len(a_ids))
                mp = {}
                for k in range(len(a_ids)):
                    pk = float(pr[k])
                    if pk <= 1e-15:
                        continue
                    ek = int(e_ids[k])
                    mp[ek] = mp.get(ek, 0.0) + pk
                    nk = int(n_ids[k])
                    if nk >= 0:
                        for le, pv in p_reach[nk].items():
                            mp[le] = mp.get(le, 0.0) + pk * pv
                p_reach[uid] = mp

            for uid, a_ids, n_ids, e_ids in steps:
                if len(a_ids) <= 1:
                    continue
                ft = f_tot[uid]
                if ft > 1e-12:
                    pi = f_mat[:, uid] / ft
                else:
                    pi = np.full(len(p_ids), 1.0 / len(p_ids))
                rel_edges = set(p_reach[uid].keys())
                for ek in e_ids:
                    rel_edges.add(int(ek))
                for nk in n_ids:
                    if nk >= 0:
                        rel_edges.update(p_reach[int(nk)].keys())
                if not rel_edges:
                    continue
                rel_sorted = sorted(rel_edges)
                w_bars = pi @ sc_d[:, rel_sorted]
                pu_map = p_reach[uid]
                for idx_e, le in enumerate(rel_sorted):
                    wb = float(w_bars[idx_e])
                    if abs(wb) <= 1e-15:
                        continue
                    pu = pu_map.get(le, 0.0)
                    for k in range(len(a_ids)):
                        ai = int(a_ids[k])
                        nk = int(n_ids[k])
                        hk = (1.0 if int(e_ids[k]) == le else 0.0) + (
                            p_reach[nk].get(le, 0.0) if nk >= 0 else 0.0
                        )
                        coeff = wb * (hk - pu)
                        if abs(coeff) > 1e-15:
                            ur_list.append(le)
                            uc_list.append(ai)
                            uv_list.append(coeff)
                            lin_cur[le] += coeff * float(cur_x[ai])
        return solve_rows_lp(ur_list, uc_list, uv_list, g_cur - lin_cur)

    def run_single(x_init):
        cur_x = x_init.copy()
        best_val, th_opt, q_mat, reach = eval_bound(cur_x)
        best_x = cur_x.copy()
        for sc in continuation_scales:
            th = max(th_opt * sc, 1e-9)
            for _ in range(stage_iters):
                nxt = mm_step(cur_x, th, q_mat, reach)
                if nxt is None:
                    break
                cur_x = nxt
                val, new_th, q_mat, reach = eval_bound(cur_x)
                if val < best_val - 1e-7:
                    best_val = val
                    best_x = cur_x.copy()
                    th_opt = new_th
        cur_x = best_x.copy()
        best_val, th, q_mat, reach = eval_bound(cur_x)
        for _ in range(polish_iters):
            nxt = mm_step(cur_x, th, q_mat, reach)
            if nxt is None:
                break
            improved = False
            for alpha in (1.0, 0.5, 0.25):
                try_x = (1.0 - alpha) * cur_x + alpha * nxt
                val, new_th, tq, tr = eval_bound(try_x)
                if val < best_val - 1e-7:
                    best_val = val
                    best_x = try_x.copy()
                    cur_x = try_x
                    th = new_th
                    q_mat, reach = tq, tr
                    improved = True
                    break
            if not improved:
                break
        return best_x, best_val, th

    best_x, best_val, best_th = run_single(x0)
    rng = np.random.default_rng(seed)
    for _ in range(multi_starts - 1):
        xp = solve_lp(
            base_grad * (1.0 + rng.uniform(-0.08, 0.08, size=n_arcs)), np.zeros(n_edges)
        )
        if xp is not None:
            cx, cv, ct = run_single(xp)
            if cv < best_val:
                best_val = cv
                best_x = cx
                best_th = ct

    return {
        "arc_flows": best_x[:-1],
        "chernoff_bound": best_val,
        "theta_star": best_th,
    }

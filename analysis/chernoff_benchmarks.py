"""Reproducible non-networking oblivious dispatch and out-of-sample sketch benchmarks (Part 16, Sections 2 & 4).

Subcommands / suites:
  - `--suite core`         : Section 2 core 6-regime comparison (`LP-MinMax`, `LST90-Round`, `MILP-Det`,
                             `MILP-Hybrid-Oracle`, `Uniform-Coarsen`, `Concave-MM-MS`, `Chernoff-MM-Cold`).
  - `--suite continuation` : Section 2 theta-continuation, Frank-Wolfe ablation, and `48x96` / `128x256` scale tests.
  - `--suite stress`       : Section 4 two-counter `(sum_d, sum_d2)` sketch (`Chernoff-Sketch`) and out-of-sample
                             noise/churn/Pareto stress suite (`A1`, `A2`, `B1`, `B2`, `C1`, `D1`).
  - `--suite all`          : Run all three suites in order (default).
"""

from __future__ import annotations

import argparse
import time
from collections import Counter

import numpy as np
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, linprog, milp, minimize_scalar
from scipy.sparse.csgraph import maximum_bipartite_matching


def solve_minmax_lp(M_cost, mask, extra_linear_cost=None, extra_const=None):
    """Minimize `z` over the row-simplex polytope `sum_{j in mask[i]} x[i, j] == 1, x >= 0`."""
    n_classes, n_machines = M_cost.shape
    edges = np.argwhere(mask)
    n_edges = len(edges)
    c = np.zeros(n_edges + 1)
    c[n_edges] = 1.0

    A_eq = sparse.csr_matrix(
        (np.ones(n_edges), (edges[:, 0], np.arange(n_edges))),
        shape=(n_classes, n_edges + 1),
    )
    b_eq = np.ones(n_classes)

    coeff = M_cost if extra_linear_cost is None else extra_linear_cost
    vals_ub = coeff[edges[:, 0], edges[:, 1]]
    rows_ub = np.concatenate([edges[:, 1], np.arange(n_machines)])
    cols_ub = np.concatenate([np.arange(n_edges), np.full(n_machines, n_edges)])
    data_ub = np.concatenate([vals_ub, np.full(n_machines, -1.0)])
    A_ub = sparse.csr_matrix(
        (data_ub, (rows_ub, cols_ub)), shape=(n_machines, n_edges + 1)
    )
    b_ub = np.zeros(n_machines) if extra_const is None else -extra_const

    bounds = [(0.0, 1.0)] * n_edges + [(None, None)]
    res = linprog(
        c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs"
    )
    if not res.success:
        return None
    X = np.zeros((n_classes, n_machines))
    X[edges[:, 0], edges[:, 1]] = np.clip(res.x[:n_edges], 0.0, 1.0)
    X /= X.sum(axis=1, keepdims=True)
    return X


def analytic_moments(X, M_cost, S_cost):
    mu = (M_cost * X).sum(axis=0)
    var = (S_cost * X * (1.0 - X)).sum(axis=0)
    sd = np.sqrt(np.maximum(var, 0.0))
    return mu, sd


def proxy_score(X, M_cost, S_cost, k=1.5):
    mu, sd = analytic_moments(X, M_cost, S_cost)
    return float(np.max(mu + k * sd))


def solve_uniform_coarsen(M_cost, S_cost, mask, X0, k=1.5):
    best_X = X0
    best_val = proxy_score(X0, M_cost, S_cost, k)
    for tau in (0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50):
        new_mask = mask & (X0 >= tau)
        argmax = np.argmax(X0, axis=1)
        new_mask[np.arange(len(argmax)), argmax] = True
        X = solve_minmax_lp(M_cost, new_mask)
        if X is not None:
            v = proxy_score(X, M_cost, S_cost, k)
            if v < best_val:
                best_val = v
                best_X = X
    return best_X


def solve_concave_mm(M_cost, S_cost, mask, X0, k=1.5, iters=12, eps=1e-9):
    """Majorization-Minimization (CCCP) on `max_j (mu_j(x) + k * sd_j(x))`."""
    cur_X = X0.copy()
    best_X = cur_X
    best_val = proxy_score(cur_X, M_cost, S_cost, k)
    for _ in range(iters):
        mu, _ = analytic_moments(cur_X, M_cost, S_cost)
        var = np.maximum((S_cost * cur_X * (1.0 - cur_X)).sum(axis=0), 0.0)
        sd_eps = np.sqrt(var + eps)
        f_cur = mu + k * sd_eps
        grad = M_cost + (k * S_cost * (1.0 - 2.0 * cur_X)) / (2.0 * sd_eps[None, :])
        const = f_cur - (grad * cur_X).sum(axis=0)
        nxt_X = solve_minmax_lp(M_cost, mask, extra_linear_cost=grad, extra_const=const)
        if nxt_X is None:
            break
        v = proxy_score(nxt_X, M_cost, S_cost, k)
        if v < best_val - 1e-9:
            best_val = v
            best_X = nxt_X
            cur_X = nxt_X
        else:
            break
    return best_X


def solve_concave_mm_ms(M_cost, S_cost, mask, X0, k=1.5, rng=None, n_starts=6):
    """Multi-start Concave-MM with symmetry breaking off `x = 0.5`."""
    best_X = solve_concave_mm(M_cost, S_cost, mask, X0, k=k, iters=20)
    best_val = proxy_score(best_X, M_cost, S_cost, k)

    starts = []
    X_arg = np.zeros_like(X0)
    X_arg[np.arange(X0.shape[0]), np.argmax(X0, axis=1)] = 1.0
    starts.append(0.75 * X_arg + 0.25 * X0)

    for _ in range(n_starts - 1):
        noise = rng.uniform(-0.12, 0.12, size=X0.shape) * mask
        Xp = np.clip(X0 + noise, 0.0, 1.0) * mask
        rs = Xp.sum(axis=1, keepdims=True)
        Xp = np.where(rs > 1e-12, Xp / np.maximum(rs, 1e-12), X0)
        starts.append(Xp)

    for Xp in starts:
        cand = solve_concave_mm(M_cost, S_cost, mask, Xp, k=k, iters=20)
        v = proxy_score(cand, M_cost, S_cost, k)
        if v < best_val:
            best_val = v
            best_X = cand
    return best_X


def solve_milp_assignment(M_cost, mask, integer_rows, time_limit=5.0):
    """Exact deterministic/hybrid MILP via HiGHS (`scipy.optimize.milp`)."""
    n_classes, n_machines = M_cost.shape
    edges = np.argwhere(mask)
    n_edges = len(edges)
    c = np.zeros(n_edges + 1)
    c[n_edges] = 1.0

    A_eq = sparse.csc_matrix(
        (np.ones(n_edges), (edges[:, 0], np.arange(n_edges))),
        shape=(n_classes, n_edges + 1),
    )
    vals_ub = M_cost[edges[:, 0], edges[:, 1]]
    rows_ub = np.concatenate([edges[:, 1], np.arange(n_machines)])
    cols_ub = np.concatenate([np.arange(n_edges), np.full(n_machines, n_edges)])
    data_ub = np.concatenate([vals_ub, np.full(n_machines, -1.0)])
    A_ub = sparse.csc_matrix(
        (data_ub, (rows_ub, cols_ub)), shape=(n_machines, n_edges + 1)
    )

    A = sparse.vstack([A_eq, A_ub], format="csc")
    lb = np.concatenate([np.ones(n_classes), np.full(n_machines, -np.inf)])
    ub = np.concatenate([np.ones(n_classes), np.zeros(n_machines)])

    integrality = np.zeros(n_edges + 1, dtype=int)
    int_set = set(integer_rows)
    for idx, i in enumerate(edges[:, 0]):
        if i in int_set:
            integrality[idx] = 1

    bounds = Bounds(
        lb=np.concatenate([np.zeros(n_edges), [0.0]]),
        ub=np.concatenate([np.ones(n_edges), [np.inf]]),
    )
    res = milp(
        c=c,
        integrality=integrality,
        bounds=bounds,
        constraints=LinearConstraint(A, lb, ub),
        options={"time_limit": time_limit},
    )
    if res.x is None:
        return None, False
    X = np.zeros((n_classes, n_machines))
    X[edges[:, 0], edges[:, 1]] = np.clip(res.x[:n_edges], 0.0, 1.0)
    X /= np.maximum(X.sum(axis=1, keepdims=True), 1e-12)
    return X, bool(res.success)


def solve_lst90_rounding(M_cost, mask):
    """Lenstra-Shmoys-Tardos (1990) parametric-LP + bipartite-matching 2-approximation."""
    n_classes, n_machines = M_cost.shape
    X_lp = solve_minmax_lp(M_cost, mask)
    if X_lp is None:
        return None
    z_lp = float(np.max((M_cost * X_lp).sum(axis=0)))

    def feasible(target):
        sub_mask = mask & (M_cost <= target + 1e-9)
        if not sub_mask.any(axis=1).all():
            return None
        edges = np.argwhere(sub_mask)
        n_edges = len(edges)
        c = np.zeros(n_edges)
        A_eq = sparse.csr_matrix(
            (np.ones(n_edges), (edges[:, 0], np.arange(n_edges))),
            shape=(n_classes, n_edges),
        )
        b_eq = np.ones(n_classes)
        A_ub = sparse.csr_matrix(
            (M_cost[edges[:, 0], edges[:, 1]], (edges[:, 1], np.arange(n_edges))),
            shape=(n_machines, n_edges),
        )
        b_ub = np.full(n_machines, target)
        res = linprog(
            c,
            A_ub=A_ub,
            b_ub=b_ub,
            A_eq=A_eq,
            b_eq=b_eq,
            bounds=(0.0, 1.0),
            method="highs-ds",
        )
        if not res.success:
            return None
        X = np.zeros((n_classes, n_machines))
        X[edges[:, 0], edges[:, 1]] = np.clip(res.x, 0.0, 1.0)
        return X

    lo = max(z_lp, float(np.max(np.where(mask, M_cost, np.inf).min(axis=1))))
    hi = lo
    X_feas = feasible(hi)
    while X_feas is None and hi < 1e9:
        hi *= 1.5
        X_feas = feasible(hi)
    if X_feas is None:
        return X_lp

    for _ in range(14):
        mid = 0.5 * (lo + hi)
        Xm = feasible(mid)
        if Xm is not None:
            hi = mid
            X_feas = Xm
        else:
            lo = mid

    X_out = np.zeros((n_classes, n_machines))
    loads = np.zeros(n_machines)
    frac_jobs = []
    for i in range(n_classes):
        j_max = int(np.argmax(X_feas[i]))
        if X_feas[i, j_max] > 1.0 - 1e-6:
            X_out[i, j_max] = 1.0
            loads[j_max] += M_cost[i, j_max]
        else:
            frac_jobs.append(i)

    if frac_jobs:
        sub = (X_feas[frac_jobs] > 1e-6).astype(int)
        match = maximum_bipartite_matching(sparse.csr_matrix(sub), perm_type="column")
        for idx, i in enumerate(frac_jobs):
            j = int(match[idx])
            if j >= 0:
                X_out[i, j] = 1.0
                loads[j] += M_cost[i, j]
            else:
                elig = np.where(mask[i])[0]
                best_j = elig[int(np.argmin(loads[elig] + M_cost[i, elig]))]
                X_out[i, best_j] = 1.0
                loads[best_j] += M_cost[i, best_j]
    return X_out


def chernoff_cgf_and_grad(X, cost, jobs, mask, theta):
    """Exact stabilized CGF `Lambda_j(X; theta) / theta` and gradient wrt `X_ij`."""
    n_classes, n_machines = X.shape
    lam = np.zeros(n_machines)
    grad = np.zeros((n_classes, n_machines))
    for i in range(n_classes):
        js = np.where(mask[i])[0]
        d = np.asarray(jobs[i], dtype=float)[:, None]
        w = d * cost[i, js][None, :]
        a = theta * w
        em = np.exp(-a)
        x = X[i, js][None, :]
        denom = np.maximum((1.0 - x) * em + x, 1e-300)
        lam[js] += (a + np.log(denom)).sum(axis=0)
        grad[i, js] = ((1.0 - em) / denom).sum(axis=0) / theta
    return lam / theta, grad


def exact_chernoff_bound(X, cost, jobs, mask, z_scale):
    def obj(log_theta):
        theta = float(np.exp(log_theta))
        g, _ = chernoff_cgf_and_grad(X, cost, jobs, mask, theta)
        lam = theta * g
        m = np.max(lam)
        return float((m + np.log(np.sum(np.exp(lam - m)))) / theta)

    center = -np.log(max(z_scale, 1e-6))
    res = minimize_scalar(
        obj,
        bounds=(center - 5.0, center + 6.0),
        method="bounded",
        options={"xatol": 1e-2},
    )
    return float(res.fun), float(np.exp(res.x))


def solve_chernoff_mm_single(M_cost, cost, jobs, mask, X0, z_scale, iters=12):
    cur_X = X0.copy()
    best_val, theta = exact_chernoff_bound(cur_X, cost, jobs, mask, z_scale)
    best_X = cur_X

    for _ in range(iters):
        g_cur, grad = chernoff_cgf_and_grad(cur_X, cost, jobs, mask, theta)
        const = g_cur - (grad * cur_X).sum(axis=0)
        nxt_X = solve_minmax_lp(M_cost, mask, extra_linear_cost=grad, extra_const=const)
        if nxt_X is None:
            break
        val, new_theta = exact_chernoff_bound(nxt_X, cost, jobs, mask, z_scale)
        if val < best_val - 1e-7:
            best_val = val
            best_X = nxt_X
            cur_X = nxt_X
            theta = new_theta
        else:
            break
    return best_X, best_val


def solve_chernoff_mm_ms(M_cost, cost, jobs, mask, X0, z_scale, rng, n_starts=6):
    """Cold-start multi-start Chernoff-MM."""
    best_X, best_val = solve_chernoff_mm_single(M_cost, cost, jobs, mask, X0, z_scale)
    starts = []
    X_arg = np.zeros_like(X0)
    X_arg[np.arange(X0.shape[0]), np.argmax(X0, axis=1)] = 1.0
    starts.append(0.75 * X_arg + 0.25 * X0)
    for _ in range(n_starts - 1):
        noise = rng.uniform(-0.12, 0.12, size=X0.shape) * mask
        Xp = np.clip(X0 + noise, 0.0, 1.0) * mask
        rs = Xp.sum(axis=1, keepdims=True)
        Xp = np.where(rs > 1e-12, Xp / np.maximum(rs, 1e-12), X0)
        starts.append(Xp)

    for Xp in starts:
        cand, val = solve_chernoff_mm_single(M_cost, cost, jobs, mask, Xp, z_scale)
        if val < best_val:
            best_val = val
            best_X = cand
    return best_X


def compress_jobs(jobs):
    compressed = []
    for js in jobs:
        c = Counter(js)
        d = np.array(list(c.keys()), dtype=float)[:, None]
        cnt = np.array(list(c.values()), dtype=float)[:, None]
        compressed.append((d, cnt))
    return compressed


def chernoff_cgf_and_grad_fast(X, cost, comp_jobs, mask_rows, theta):
    n_classes, n_machines = X.shape
    lam = np.zeros(n_machines)
    grad = np.zeros((n_classes, n_machines))
    for i in range(n_classes):
        js = mask_rows[i]
        d, cnt = comp_jobs[i]
        w = d * cost[i, js][None, :]
        a = theta * w
        em = np.exp(-a)
        x = X[i, js][None, :]
        denom = np.maximum((1.0 - x) * em + x, 1e-300)
        lam[js] += (cnt * (a + np.log(denom))).sum(axis=0)
        grad[i, js] = (cnt * (1.0 - em) / denom).sum(axis=0) / theta
    return lam / theta, grad


def exact_chernoff_bound_fast(X, cost, comp_jobs, mask_rows, z_scale):
    def obj(log_theta):
        theta = float(np.exp(log_theta))
        g, _ = chernoff_cgf_and_grad_fast(X, cost, comp_jobs, mask_rows, theta)
        lam = theta * g
        m = np.max(lam)
        return float((m + np.log(np.sum(np.exp(lam - m)))) / theta)

    center = -np.log(max(z_scale, 1e-6))
    res = minimize_scalar(
        obj,
        bounds=(center - 5.0, center + 6.0),
        method="bounded",
        options={"xatol": 1e-2},
    )
    return float(res.fun), float(np.exp(res.x))


def solve_chernoff_mm_cont_single(
    M_cost, cost, comp_jobs, mask, mask_rows, X0, z_scale
):
    """Theta-continuation (homotopy) Chernoff-MM."""
    cur_X = X0.copy()
    best_val, theta_opt = exact_chernoff_bound_fast(
        cur_X, cost, comp_jobs, mask_rows, z_scale
    )
    best_X = cur_X

    for sc in (0.12, 0.25, 0.50, 0.85, 1.0):
        theta = max(theta_opt * sc, 1e-9)
        for _ in range(3):
            g_cur, grad = chernoff_cgf_and_grad_fast(
                cur_X, cost, comp_jobs, mask_rows, theta
            )
            const = g_cur - (grad * cur_X).sum(axis=0)
            nxt_X = solve_minmax_lp(
                M_cost, mask, extra_linear_cost=grad, extra_const=const
            )
            if nxt_X is None:
                break
            diff = float(np.max(np.abs(nxt_X - cur_X)))
            cur_X = nxt_X
            val, new_th = exact_chernoff_bound_fast(
                cur_X, cost, comp_jobs, mask_rows, z_scale
            )
            if val < best_val - 1e-7:
                best_val = val
                best_X = cur_X
                theta_opt = new_th
            if diff < 1e-4:
                break

    cur_X = best_X.copy()
    theta = theta_opt
    for _ in range(8):
        g_cur, grad = chernoff_cgf_and_grad_fast(
            cur_X, cost, comp_jobs, mask_rows, theta
        )
        const = g_cur - (grad * cur_X).sum(axis=0)
        nxt_X = solve_minmax_lp(M_cost, mask, extra_linear_cost=grad, extra_const=const)
        if nxt_X is None:
            break
        val, new_th = exact_chernoff_bound_fast(
            nxt_X, cost, comp_jobs, mask_rows, z_scale
        )
        if val < best_val - 1e-7:
            best_val = val
            best_X = nxt_X
            cur_X = nxt_X
            theta = new_th
        else:
            break
    return best_X, best_val


def solve_chernoff_mm_cont_ms(M_cost, cost, jobs, mask, X0, z_scale, rng, n_starts=6):
    comp_jobs = compress_jobs(jobs)
    return solve_chernoff_from_comp(
        M_cost, cost, comp_jobs, mask, X0, z_scale, rng, n_starts
    )


def solve_chernoff_from_comp(
    M_cost, cost, comp_jobs, mask, X0, z_scale, rng, n_starts=4
):
    mask_rows = [np.where(mask[i])[0] for i in range(mask.shape[0])]
    best_X, best_val = solve_chernoff_mm_cont_single(
        M_cost, cost, comp_jobs, mask, mask_rows, X0, z_scale
    )

    starts = []
    X_arg = np.zeros_like(X0)
    X_arg[np.arange(X0.shape[0]), np.argmax(X0, axis=1)] = 1.0
    starts.append(0.75 * X_arg + 0.25 * X0)
    X_uni = mask.astype(float)
    X_uni /= X_uni.sum(axis=1, keepdims=True)
    starts.append(X_uni)
    for _ in range(max(n_starts - 2, 0)):
        noise = rng.uniform(-0.12, 0.12, size=X0.shape) * mask
        Xp = np.clip(X0 + noise, 0.0, 1.0) * mask
        rs = Xp.sum(axis=1, keepdims=True)
        Xp = np.where(rs > 1e-12, Xp / np.maximum(rs, 1e-12), X0)
        starts.append(Xp)

    for Xp in starts:
        cand, val = solve_chernoff_mm_cont_single(
            M_cost, cost, comp_jobs, mask, mask_rows, Xp, z_scale
        )
        if val < best_val:
            best_val = val
            best_X = cand
    return best_X


def solve_chernoff_fw_ms(
    M_cost, cost, jobs, mask, X0, z_scale, rng, n_starts=6, iters=60
):
    """Frank-Wolfe baseline directly on the smooth LogSumExp Chernoff bound."""
    del M_cost
    comp_jobs = compress_jobs(jobs)
    mask_rows = [np.where(mask[i])[0] for i in range(mask.shape[0])]
    n_classes = X0.shape[0]

    def eval_bound_grad(X, theta):
        g, grad = chernoff_cgf_and_grad_fast(X, cost, comp_jobs, mask_rows, theta)
        lam = theta * g
        m = np.max(lam)
        ex = np.exp(lam - m)
        s = np.sum(ex)
        bound = float((m + np.log(s)) / theta)
        p = ex / s
        return bound, grad * p[None, :]

    def run_single(X_init):
        cur_X = X_init.copy()
        best_val, theta = exact_chernoff_bound_fast(
            cur_X, cost, comp_jobs, mask_rows, z_scale
        )
        best_X = cur_X.copy()
        for t in range(iters):
            if t > 0 and t % 10 == 0:
                val, new_th = exact_chernoff_bound_fast(
                    cur_X, cost, comp_jobs, mask_rows, z_scale
                )
                theta = new_th
                if val < best_val:
                    best_val = val
                    best_X = cur_X.copy()
            cur_bound, dB = eval_bound_grad(cur_X, theta)
            S = np.zeros_like(cur_X)
            for i in range(n_classes):
                js = mask_rows[i]
                j_star = js[int(np.argmin(dB[i, js]))]
                S[i, j_star] = 1.0
            direction = S - cur_X
            best_step_bound = cur_bound
            best_alpha = 0.0
            for alpha in (1.0, 0.5, 0.25, 0.125, 0.06, 0.03, 0.015):
                X_try = cur_X + alpha * direction
                g_try, _ = chernoff_cgf_and_grad_fast(
                    X_try, cost, comp_jobs, mask_rows, theta
                )
                lam = theta * g_try
                m = np.max(lam)
                bound_try = float((m + np.log(np.sum(np.exp(lam - m)))) / theta)
                if bound_try < best_step_bound - 1e-8:
                    best_step_bound = bound_try
                    best_alpha = alpha
            if best_alpha == 0.0:
                break
            cur_X = cur_X + best_alpha * direction
        val, _ = exact_chernoff_bound_fast(cur_X, cost, comp_jobs, mask_rows, z_scale)
        if val < best_val:
            best_val = val
            best_X = cur_X
        return best_X, best_val

    best_X, best_val = run_single(X0)
    for _ in range(n_starts - 1):
        noise = rng.uniform(-0.12, 0.12, size=X0.shape) * mask
        Xp = np.clip(X0 + noise, 0.0, 1.0) * mask
        rs = Xp.sum(axis=1, keepdims=True)
        Xp = np.where(rs > 1e-12, Xp / np.maximum(rs, 1e-12), X0)
        cand, val = run_single(Xp)
        if val < best_val:
            best_val = val
            best_X = cand
    return best_X


def eval_mc_expected_max(X, jobs_per_class, cost_matrix, trials=2000, rng=None):
    """Exact Monte Carlo `E[max_j L_j]` and `p95` under independent oblivious dispatch."""
    n_classes, n_machines = X.shape
    loads = np.zeros((trials, n_machines))
    for i in range(n_classes):
        probs = X[i]
        nz = np.where(probs > 1e-12)[0]
        p = probs[nz]
        p = p / p.sum()
        cdf = np.cumsum(p)
        for d in jobs_per_class[i]:
            u = rng.random(trials)
            idx = np.minimum(np.searchsorted(cdf, u), len(nz) - 1)
            chosen_m = nz[idx]
            loads[np.arange(trials), chosen_m] += d * cost_matrix[i, chosen_m]
    peaks = loads.max(axis=1)
    return float(peaks.mean()), float(np.percentile(peaks, 95))


def generate_instance(regime, rng):
    if regime == "unrelated_elephants_16x24":
        n_machines, n_classes = 16, 24
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(4, 7), replace=False)] = (
                True
            )
        for j in range(n_machines):
            if not mask[:, j].any():
                mask[rng.integers(0, n_classes), j] = True
        cost = rng.uniform(1.0, 2.5, size=(n_classes, n_machines))
        jobs = [[80.0, 5.0, 5.0, 5.0, 5.0] for _ in range(n_classes)]
    elif regime == "gpu_pool_pareto_12x30":
        n_machines, n_classes = 12, 30
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(3, 6), replace=False)] = (
                True
            )
        cost = rng.uniform(0.8, 1.8, size=(n_classes, n_machines))
        jobs = [(rng.pareto(1.4, size=6) + 1.0).tolist() for _ in range(n_classes)]
    elif regime == "warehouse_coarse_16x32":
        n_machines, n_classes = 16, 32
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(3, 6), replace=False)] = (
                True
            )
        cost = rng.uniform(1.0, 1.5, size=(n_classes, n_machines))
        jobs = [[30.0, 30.0, 30.0] for _ in range(n_classes)]
    elif regime == "many_small_jobs_control":
        n_machines, n_classes = 16, 24
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(4, 7), replace=False)] = (
                True
            )
        cost = rng.uniform(1.0, 2.5, size=(n_classes, n_machines))
        jobs = [[1.0] * 100 for _ in range(n_classes)]
    else:
        raise ValueError(regime)

    sum_d = np.array([sum(js) for js in jobs])[:, None]
    sum_d2 = np.array([sum(d * d for d in js) for js in jobs])[:, None]
    return cost * sum_d, (cost**2) * sum_d2, cost, mask, jobs


def generate_all_regimes(regime, rng):
    if regime in (
        "unrelated_elephants_16x24",
        "gpu_pool_pareto_12x30",
        "warehouse_coarse_16x32",
        "many_small_jobs_control",
    ):
        M_cost, S_cost, cost, mask, jobs = generate_instance(regime, rng)
        return M_cost, S_cost, cost, mask, jobs, list(range(M_cost.shape[0]))
    if regime == "mixed_bulk_plus_elephants":
        n_machines, n_classes = 16, 22
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(6):
            mask[i, rng.choice(n_machines, size=rng.integers(6, 9), replace=False)] = (
                True
            )
        for i in range(6, n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(4, 7), replace=False)] = (
                True
            )
        for j in range(n_machines):
            if not mask[:, j].any():
                mask[rng.integers(0, n_classes), j] = True
        cost = rng.uniform(0.9, 1.8, size=(n_classes, n_machines))
        jobs = [[2.0] * 150 for _ in range(6)] + [[100.0] for _ in range(16)]
        elephant_rows = list(range(6, n_classes))
    elif regime == "fewer_classes_10_on_16":
        n_machines, n_classes = 16, 10
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(5, 9), replace=False)] = (
                True
            )
        for j in range(n_machines):
            if not mask[:, j].any():
                mask[rng.integers(0, n_classes), j] = True
        cost = rng.uniform(0.9, 1.5, size=(n_classes, n_machines))
        jobs = [[40.0, 40.0, 40.0] for _ in range(n_classes)]
        elephant_rows = list(range(n_classes))
    elif regime == "scale_mixed_48x96":
        n_machines, n_classes, n_bulk = 48, 96, 24
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(n_bulk):
            mask[i, rng.choice(n_machines, size=rng.integers(6, 10), replace=False)] = (
                True
            )
        for i in range(n_bulk, n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(4, 7), replace=False)] = (
                True
            )
        for j in range(n_machines):
            if not mask[:, j].any():
                mask[rng.integers(0, n_classes), j] = True
        cost = rng.uniform(0.9, 1.8, size=(n_classes, n_machines))
        jobs = [[2.0] * 100 for _ in range(n_bulk)] + [
            [100.0] for _ in range(n_classes - n_bulk)
        ]
        elephant_rows = list(range(n_bulk, n_classes))
    elif regime == "scale_mixed_128x256":
        n_machines, n_classes, n_bulk = 128, 256, 64
        mask = np.zeros((n_classes, n_machines), dtype=bool)
        for i in range(n_bulk):
            mask[i, rng.choice(n_machines, size=rng.integers(6, 10), replace=False)] = (
                True
            )
        for i in range(n_bulk, n_classes):
            mask[i, rng.choice(n_machines, size=rng.integers(4, 7), replace=False)] = (
                True
            )
        for j in range(n_machines):
            if not mask[:, j].any():
                mask[rng.integers(0, n_classes), j] = True
        cost = rng.uniform(0.9, 1.8, size=(n_classes, n_machines))
        jobs = [[2.0] * 100 for _ in range(n_bulk)] + [
            [100.0] for _ in range(n_classes - n_bulk)
        ]
        elephant_rows = list(range(n_bulk, n_classes))
    else:
        raise ValueError(regime)

    sum_d = np.array([sum(js) for js in jobs])[:, None]
    sum_d2 = np.array([sum(d * d for d in js) for js in jobs])[:, None]
    return cost * sum_d, (cost**2) * sum_d2, cost, mask, jobs, elephant_rows


def run_core_benchmark():
    """Part 16 Section 2 Table 1: Core 6-regime (+ `48x96`) comparison."""
    rng = np.random.default_rng(202604)
    regimes = [
        (
            "unrelated_elephants_16x24",
            "1. Unrelated 16x24 (80% elephant + 4 mice)",
            15,
            False,
        ),
        (
            "gpu_pool_pareto_12x30",
            "2. GPU Pool 12x30 (heavy-tailed Pareto 1.4)",
            15,
            False,
        ),
        (
            "warehouse_coarse_16x32",
            "3. Fulfillment 16x32 (3 coarse batches/class)",
            15,
            False,
        ),
        (
            "mixed_bulk_plus_elephants",
            "4. Mixed 16x22 (6 bulk streams + 16 elephants)",
            15,
            True,
        ),
        (
            "fewer_classes_10_on_16",
            "5. Undersubscribed 10 classes on 16 servers",
            15,
            False,
        ),
        (
            "many_small_jobs_control",
            "6. Control 16x24 (100 tiny jobs/class, LLN)",
            15,
            False,
        ),
        (
            "scale_mixed_48x96",
            "7. Scale test 48x96 (24 bulk + 72 elephants, MILP cap 3s)",
            5,
            True,
        ),
    ]

    for rkey, rlabel, n_inst, has_hybrid in regimes:
        methods = ["LP-MinMax", "LST90-Round", "MILP-Det"]
        if has_hybrid:
            methods.append("MILP-Hybrid-Oracle")
        methods += ["Uniform-Coarsen", "Concave-MM-MS", "Chernoff-MM-Cold"]

        res_m = {m: [] for m in methods}
        res_p = {m: [] for m in methods}
        times_ms = {m: [] for m in methods}
        wins = {m: 0 for m in methods}
        milp_opt = {"MILP-Det": 0, "MILP-Hybrid-Oracle": 0}

        for _ in range(n_inst):
            M_cost, S_cost, cost, mask, jobs, ele_rows = generate_all_regimes(rkey, rng)
            n_classes = M_cost.shape[0]
            milp_cap = 3.0 if rkey == "scale_mixed_48x96" else 5.0

            sols = {}
            t0 = time.perf_counter()
            X_lp = solve_minmax_lp(M_cost, mask)
            times_ms["LP-MinMax"].append((time.perf_counter() - t0) * 1000.0)
            sols["LP-MinMax"] = X_lp
            z_star = float(np.max((M_cost * X_lp).sum(axis=0)))

            t0 = time.perf_counter()
            sols["LST90-Round"] = solve_lst90_rounding(M_cost, mask)
            times_ms["LST90-Round"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            X_md, ok_md = solve_milp_assignment(
                M_cost, mask, list(range(n_classes)), time_limit=milp_cap
            )
            times_ms["MILP-Det"].append((time.perf_counter() - t0) * 1000.0)
            sols["MILP-Det"] = X_md if X_md is not None else X_lp
            if ok_md:
                milp_opt["MILP-Det"] += 1

            if has_hybrid:
                t0 = time.perf_counter()
                X_mh, ok_mh = solve_milp_assignment(
                    M_cost, mask, ele_rows, time_limit=milp_cap
                )
                times_ms["MILP-Hybrid-Oracle"].append(
                    (time.perf_counter() - t0) * 1000.0
                )
                sols["MILP-Hybrid-Oracle"] = X_mh if X_mh is not None else X_lp
                if ok_mh:
                    milp_opt["MILP-Hybrid-Oracle"] += 1

            t0 = time.perf_counter()
            sols["Uniform-Coarsen"] = solve_uniform_coarsen(
                M_cost, S_cost, mask, X_lp, k=1.5
            )
            times_ms["Uniform-Coarsen"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            sols["Concave-MM-MS"] = solve_concave_mm_ms(
                M_cost, S_cost, mask, X_lp, k=1.5, rng=rng, n_starts=6
            )
            times_ms["Concave-MM-MS"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            sols["Chernoff-MM-Cold"] = solve_chernoff_mm_ms(
                M_cost, cost, jobs, mask, X_lp, z_star, rng=rng, n_starts=6
            )
            times_ms["Chernoff-MM-Cold"].append((time.perf_counter() - t0) * 1000.0)

            seed_mc = int(rng.integers(0, 1_000_000_000))
            base = None
            trials = 1000 if rkey == "scale_mixed_48x96" else 2000
            for m in methods:
                em, p95 = eval_mc_expected_max(
                    sols[m],
                    jobs,
                    cost,
                    trials=trials,
                    rng=np.random.default_rng(seed_mc),
                )
                if m == "LP-MinMax":
                    base = em
                res_m[m].append(em / z_star)
                res_p[m].append(p95 / z_star)
                if em < base - 1e-6:
                    wins[m] += 1

        print(f"### {rlabel} ({n_inst} inst)")
        print(
            "| Method | E[max]/LP* | vs LP | p95/LP* | Wins vs LP | Solve ms | Notes |"
        )
        print("| :--- | ---: | ---: | ---: | ---: | ---: | :--- |")
        lp_m = np.mean(res_m["LP-MinMax"])
        for m in methods:
            mm, mp, ms = np.mean(res_m[m]), np.mean(res_p[m]), np.mean(times_ms[m])
            note = f"proved opt {milp_opt[m]}/{n_inst}" if m in milp_opt else ""
            print(
                f"| `{m}` | {mm:.4f} | {(mm / lp_m - 1) * 100:+.2f}% | {mp:.4f} | "
                f"{wins[m]:2d}/{n_inst} | {ms:7.1f} | {note} |"
            )
        print()


def run_continuation_benchmark():
    """Part 16 Section 2 Table 2: Theta-continuation, Frank-Wolfe ablation, and scale tests."""
    rng = np.random.default_rng(202604)
    regimes = [
        ("unrelated_elephants_16x24", "1. Unrelated 16x24 (80% elephant)", 10, False),
        (
            "mixed_bulk_plus_elephants",
            "4. Mixed 16x22 (6 bulk + 16 elephants)",
            10,
            True,
        ),
        ("fewer_classes_10_on_16", "5. Undersubscribed 10 on 16", 10, False),
        (
            "scale_mixed_48x96",
            "7. Scale 48x96 (24 bulk + 72 elephants, MILP 3s)",
            5,
            True,
        ),
        (
            "scale_mixed_128x256",
            "8. Scale 128x256 (64 bulk + 192 elephants, MILP 5s)",
            3,
            True,
        ),
    ]

    for rkey, rlabel, n_inst, has_hybrid in regimes:
        methods = ["LP-MinMax", "MILP-Hybrid-Oracle" if has_hybrid else "MILP-Det"]
        methods += [
            "Concave-MM-MS",
            "Chernoff-FW-MS",
            "Chernoff-MM-Cold",
            "Chernoff-MM-Cont",
        ]
        res_m = {m: [] for m in methods}
        res_p = {m: [] for m in methods}
        times_ms = {m: [] for m in methods}
        milp_opt = 0

        for _ in range(n_inst):
            M_cost, S_cost, cost, mask, jobs, ele_rows = generate_all_regimes(rkey, rng)
            n_classes = M_cost.shape[0]

            sols = {}
            t0 = time.perf_counter()
            X_lp = solve_minmax_lp(M_cost, mask)
            times_ms["LP-MinMax"].append((time.perf_counter() - t0) * 1000.0)
            sols["LP-MinMax"] = X_lp
            z_star = float(np.max((M_cost * X_lp).sum(axis=0)))

            if has_hybrid:
                cap = 5.0 if rkey == "scale_mixed_128x256" else 3.0
                t0 = time.perf_counter()
                Xm, ok = solve_milp_assignment(M_cost, mask, ele_rows, time_limit=cap)
                times_ms["MILP-Hybrid-Oracle"].append(
                    (time.perf_counter() - t0) * 1000.0
                )
                sols["MILP-Hybrid-Oracle"] = Xm if Xm is not None else X_lp
                if ok:
                    milp_opt += 1
            else:
                t0 = time.perf_counter()
                Xm, ok = solve_milp_assignment(
                    M_cost, mask, list(range(n_classes)), time_limit=3.0
                )
                times_ms["MILP-Det"].append((time.perf_counter() - t0) * 1000.0)
                sols["MILP-Det"] = Xm if Xm is not None else X_lp
                if ok:
                    milp_opt += 1

            t0 = time.perf_counter()
            sols["Concave-MM-MS"] = solve_concave_mm_ms(
                M_cost, S_cost, mask, X_lp, k=1.5, rng=rng, n_starts=6
            )
            times_ms["Concave-MM-MS"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            sols["Chernoff-FW-MS"] = solve_chernoff_fw_ms(
                M_cost, cost, jobs, mask, X_lp, z_star, rng=rng, n_starts=6
            )
            times_ms["Chernoff-FW-MS"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            sols["Chernoff-MM-Cold"] = solve_chernoff_mm_ms(
                M_cost, cost, jobs, mask, X_lp, z_star, rng=rng, n_starts=6
            )
            times_ms["Chernoff-MM-Cold"].append((time.perf_counter() - t0) * 1000.0)

            t0 = time.perf_counter()
            sols["Chernoff-MM-Cont"] = solve_chernoff_mm_cont_ms(
                M_cost, cost, jobs, mask, X_lp, z_star, rng=rng, n_starts=6
            )
            times_ms["Chernoff-MM-Cont"].append((time.perf_counter() - t0) * 1000.0)

            seed_mc = int(rng.integers(0, 1_000_000_000))
            trials = 800 if "scale" in rkey else 1500
            for m in methods:
                em, p95 = eval_mc_expected_max(
                    sols[m],
                    jobs,
                    cost,
                    trials=trials,
                    rng=np.random.default_rng(seed_mc),
                )
                res_m[m].append(em / z_star)
                res_p[m].append(p95 / z_star)

        print(f"### {rlabel} ({n_inst} inst)")
        print("| Method | E[max]/LP* | vs LP | p95/LP* | Solve ms | Notes |")
        print("| :--- | ---: | ---: | ---: | ---: | :--- |")
        lp_m = np.mean(res_m["LP-MinMax"])
        for m in methods:
            mm, mp, ms = np.mean(res_m[m]), np.mean(res_p[m]), np.mean(times_ms[m])
            note = f"proved opt {milp_opt}/{n_inst}" if "MILP" in m else ""
            print(
                f"| `{m}` | {mm:.4f} | {(mm / lp_m - 1) * 100:+.2f}% | "
                f"{mp:.4f} | {ms:7.1f} | {note} |"
            )
        print()


def jobs_from_sketch(jobs):
    """Two-counter `(sum_d, sum_d2)` telemetry sketch `(d_eff = V/M, n_eff = M^2/V)`."""
    comp = []
    for js in jobs:
        arr = np.asarray(js, dtype=float)
        m = float(arr.sum())
        v = float((arr**2).sum())
        if m <= 1e-12 or v <= 1e-12:
            comp.append((np.array([[0.0]]), np.array([[1.0]])))
        else:
            comp.append((np.array([[v / m]]), np.array([[(m * m) / v]])))
    return comp


def solve_robust_chernoff_mm(cost, scenario_comps, mask, X0, z_scale, rng, n_starts=3):
    """Multi-scenario Robust Chernoff-MM across `S` perturbed sketch windows."""
    n_classes, n_machines = cost.shape
    n_scen = len(scenario_comps)
    edges = np.argwhere(mask)
    n_edges = len(edges)
    mask_rows = [np.where(mask[i])[0] for i in range(n_classes)]

    A_eq = sparse.csr_matrix(
        (np.ones(n_edges), (edges[:, 0], np.arange(n_edges))),
        shape=(n_classes, n_edges + 1),
    )
    b_eq = np.ones(n_classes)
    c = np.zeros(n_edges + 1)
    c[n_edges] = 1.0
    bounds = [(0.0, 1.0)] * n_edges + [(None, None)]

    def exact_robust_bound(X):
        def obj(log_theta):
            theta = float(np.exp(log_theta))
            worst = -1e18
            for comp in scenario_comps:
                g, _ = chernoff_cgf_and_grad_fast(X, cost, comp, mask_rows, theta)
                lam = theta * g
                m = np.max(lam)
                b = float((m + np.log(np.sum(np.exp(lam - m)))) / theta)
                worst = max(worst, b)
            return worst

        center = -np.log(max(z_scale, 1e-6))
        res = minimize_scalar(
            obj,
            bounds=(center - 5.0, center + 6.0),
            method="bounded",
            options={"xatol": 2e-2},
        )
        return float(res.fun), float(np.exp(res.x))

    def step_lp(cur_X, theta):
        rows_ub, cols_ub, data_ub, b_ub = [], [], [], []
        for s_idx, comp in enumerate(scenario_comps):
            g_cur, grad = chernoff_cgf_and_grad_fast(
                cur_X, cost, comp, mask_rows, theta
            )
            const = g_cur - (grad * cur_X).sum(axis=0)
            off = s_idx * n_machines
            rows_ub.append(off + edges[:, 1])
            cols_ub.append(np.arange(n_edges))
            data_ub.append(grad[edges[:, 0], edges[:, 1]])
            rows_ub.append(off + np.arange(n_machines))
            cols_ub.append(np.full(n_machines, n_edges))
            data_ub.append(np.full(n_machines, -1.0))
            b_ub.append(-const)
        A_ub = sparse.csr_matrix(
            (
                np.concatenate(data_ub),
                (np.concatenate(rows_ub), np.concatenate(cols_ub)),
            ),
            shape=(n_scen * n_machines, n_edges + 1),
        )
        res = linprog(
            c,
            A_ub=A_ub,
            b_ub=np.concatenate(b_ub),
            A_eq=A_eq,
            b_eq=b_eq,
            bounds=bounds,
            method="highs",
        )
        if not res.success or res.x is None:
            return None
        X = np.zeros((n_classes, n_machines))
        X[edges[:, 0], edges[:, 1]] = np.clip(res.x[:n_edges], 0.0, 1.0)
        X /= np.maximum(X.sum(axis=1, keepdims=True), 1e-12)
        return X

    def run_single(X_init):
        cur_X = X_init.copy()
        best_val, theta_opt = exact_robust_bound(cur_X)
        best_X = cur_X.copy()
        for sc in (0.15, 0.40, 0.80, 1.0):
            th = max(theta_opt * sc, 1e-9)
            for _ in range(2):
                nxt = step_lp(cur_X, th)
                if nxt is None:
                    break
                cur_X = nxt
                val, new_th = exact_robust_bound(cur_X)
                if val < best_val - 1e-7:
                    best_val = val
                    best_X = cur_X.copy()
                    theta_opt = new_th
        cur_X = best_X.copy()
        th = theta_opt
        for _ in range(5):
            nxt = step_lp(cur_X, th)
            if nxt is None:
                break
            val, new_th = exact_robust_bound(nxt)
            if val < best_val - 1e-7:
                best_val = val
                best_X = nxt.copy()
                cur_X = nxt
                th = new_th
            else:
                break
        return best_X, best_val

    best_X, best_val = run_single(X0)
    X_uni = mask.astype(float)
    X_uni /= X_uni.sum(axis=1, keepdims=True)
    starts = [X_uni]
    for _ in range(n_starts - 1):
        pert = (
            np.clip(X0 + rng.uniform(-0.12, 0.12, size=X0.shape) * mask, 0.0, 1.0)
            * mask
        )
        rs = pert.sum(axis=1, keepdims=True)
        starts.append(np.where(rs > 1e-12, pert / np.maximum(rs, 1e-12), X0))
    for Xp in starts:
        cand, val = run_single(Xp)
        if val < best_val:
            best_val = val
            best_X = cand
    return best_X


def _make_mixed_base(rng):
    n_machines, n_classes = 16, 22
    mask = np.zeros((n_classes, n_machines), dtype=bool)
    for i in range(6):
        mask[i, rng.choice(n_machines, size=rng.integers(6, 9), replace=False)] = True
    for i in range(6, n_classes):
        mask[i, rng.choice(n_machines, size=rng.integers(4, 7), replace=False)] = True
    for j in range(n_machines):
        if not mask[:, j].any():
            mask[rng.integers(0, n_classes), j] = True
    cost = rng.uniform(0.9, 1.8, size=(n_classes, n_machines))
    jobs_true = [[2.0] * 150 for _ in range(6)] + [[100.0] for _ in range(16)]
    return cost, mask, jobs_true, list(range(6, n_classes))


def _make_pareto_base(rng):
    n_machines, n_classes = 12, 30
    mask = np.zeros((n_classes, n_machines), dtype=bool)
    for i in range(n_classes):
        mask[i, rng.choice(n_machines, size=rng.integers(3, 6), replace=False)] = True
    for j in range(n_machines):
        if not mask[:, j].any():
            mask[rng.integers(0, n_classes), j] = True
    cost = rng.uniform(0.8, 1.8, size=(n_classes, n_machines))
    jobs_true = [(rng.pareto(1.4, size=6) + 1.0).tolist() for _ in range(n_classes)]
    return cost, mask, jobs_true, list(range(n_classes))


def _scale_jobs(jobs, factors):
    return [[d * f for d in js] for js, f in zip(jobs, factors)]


def _churn_mixed_elephants(jobs_obs, rng, churn_frac):
    n_classes = len(jobs_obs)
    jobs_next = [list(js) for js in jobs_obs]
    ele_idx = list(range(6, n_classes))
    k = max(1, round(churn_frac * len(ele_idx)))
    chosen = rng.choice(ele_idx, size=k, replace=False)
    half = k // 2
    for idx in chosen[:half]:
        jobs_next[idx] = [100.0, 100.0]
    for idx in chosen[half:]:
        jobs_next[idx] = [5.0] * 4
    for i in range(6):
        f = float(np.exp(rng.normal(0.0, 0.20)))
        jobs_next[i] = [d * f for d in jobs_next[i]]
    return jobs_next


def run_stress_suite():
    """Part 16 Section 4: Out-of-sample noise, elephant churn, and two-counter sketch suite."""
    rng = np.random.default_rng(202609)
    n_inst = 15

    scenarios = [
        ("A1_noise25_mixed", "A1. Telemetry noise ±25% (Mixed 16x22)"),
        ("A2_noise50_mixed", "A2. Severe telemetry noise ±50% (Mixed 16x22)"),
        (
            "B1_churn25_mixed",
            "B1. Elephant churn 25% — stale pinning trap (Mixed 16x22)",
        ),
        ("B2_churn50_mixed", "B2. Extreme elephant churn 50% (Mixed 16x22)"),
        (
            "C1_pareto_resample",
            "C1. Heavy-tailed Pareto: new unseen draws at t+1 (12x30)",
        ),
        (
            "D1_sketch_only_pareto",
            "D1. Sketch-only (sum_d, sum_d2) + ±25% noise (Pareto 12x30)",
        ),
    ]

    methods = [
        "LP-Uniform",
        "LP-MinMax(obs)",
        "MILP-Hyb(obs)",
        "Chernoff-MM(obs)",
        "Chernoff-Sketch(obs)",
        "Chernoff-Damp15",
        "Chernoff-Robust(K=4)",
    ]

    for skey, slabel in scenarios:
        res_m = {m: [] for m in methods}
        res_p = {m: [] for m in methods}
        wins_vs_lp = {m: 0 for m in methods}

        for _ in range(n_inst):
            if "mixed" in skey:
                cost, mask, jobs_obs, ele_rows = _make_mixed_base(rng)
                if skey == "A1_noise25_mixed":
                    jobs_true = _scale_jobs(
                        jobs_obs, np.exp(rng.normal(0.0, 0.25, size=len(jobs_obs)))
                    )
                elif skey == "A2_noise50_mixed":
                    jobs_true = _scale_jobs(
                        jobs_obs, np.exp(rng.normal(0.0, 0.50, size=len(jobs_obs)))
                    )
                elif skey == "B1_churn25_mixed":
                    jobs_true = _churn_mixed_elephants(jobs_obs, rng, 0.25)
                elif skey == "B2_churn50_mixed":
                    jobs_true = _churn_mixed_elephants(jobs_obs, rng, 0.50)
                else:
                    raise ValueError(skey)
            else:
                cost, mask, jobs_obs, ele_rows = _make_pareto_base(rng)
                if skey == "C1_pareto_resample":
                    jobs_true = [
                        (rng.pareto(1.4, size=6) + 1.0).tolist()
                        for _ in range(len(jobs_obs))
                    ]
                elif skey == "D1_sketch_only_pareto":
                    jobs_true = _scale_jobs(
                        jobs_obs, np.exp(rng.normal(0.0, 0.25, size=len(jobs_obs)))
                    )
                else:
                    raise ValueError(skey)

            sum_d_obs = np.array([sum(js) for js in jobs_obs])[:, None]
            M_obs = cost * sum_d_obs

            sum_d_true = np.array([sum(js) for js in jobs_true])[:, None]
            M_true = cost * sum_d_true
            X_true_lp = solve_minmax_lp(M_true, mask)
            z_true_star = float(np.max((M_true * X_true_lp).sum(axis=0)))

            X_uni = mask.astype(float)
            X_uni /= X_uni.sum(axis=1, keepdims=True)

            X_lp_obs = solve_minmax_lp(M_obs, mask)
            z_obs_star = float(np.max((M_obs * X_lp_obs).sum(axis=0)))

            X_milp, _ = solve_milp_assignment(M_obs, mask, ele_rows, time_limit=2.0)
            if X_milp is None:
                X_milp = X_lp_obs

            X_ch = solve_chernoff_mm_cont_ms(
                M_obs, cost, jobs_obs, mask, X_lp_obs, z_obs_star, rng, n_starts=4
            )

            comp_sk = jobs_from_sketch(jobs_obs)
            X_sk = solve_chernoff_from_comp(
                M_obs, cost, comp_sk, mask, X_lp_obs, z_obs_star, rng, n_starts=4
            )

            X_damp = 0.85 * X_ch + 0.15 * X_lp_obs

            scen_comps = [comp_sk]
            for _ in range(3):
                f_pert = np.exp(rng.normal(0.0, 0.30, size=len(jobs_obs)))
                scen_comps.append(jobs_from_sketch(_scale_jobs(jobs_obs, f_pert)))
            X_rob = solve_robust_chernoff_mm(
                cost, scen_comps, mask, X_lp_obs, z_obs_star, rng, n_starts=3
            )

            sols = {
                "LP-Uniform": X_uni,
                "LP-MinMax(obs)": X_lp_obs,
                "MILP-Hyb(obs)": X_milp,
                "Chernoff-MM(obs)": X_ch,
                "Chernoff-Sketch(obs)": X_sk,
                "Chernoff-Damp15": X_damp,
                "Chernoff-Robust(K=4)": X_rob,
            }

            seed_mc = int(rng.integers(0, 1_000_000_000))
            base_lp = None
            for m in methods:
                em, p95 = eval_mc_expected_max(
                    sols[m],
                    jobs_true,
                    cost,
                    trials=1500,
                    rng=np.random.default_rng(seed_mc),
                )
                res_m[m].append(em / z_true_star)
                res_p[m].append(p95 / z_true_star)
                if m == "LP-MinMax(obs)":
                    base_lp = em
            for m in methods:
                if res_m[m][-1] * z_true_star < base_lp - 1e-6:
                    wins_vs_lp[m] += 1

        print(f"### {slabel} ({n_inst} inst, evaluated on UNSEEN true traffic)")
        print(
            "| Method | E[max]/LP*_true | vs LP(obs) | p95/LP*_true | vs LP p95 | Wins vs LP(obs) |"
        )
        print("| :--- | ---: | ---: | ---: | ---: | ---: |")
        lp_m = np.mean(res_m["LP-MinMax(obs)"])
        lp_p = np.mean(res_p["LP-MinMax(obs)"])
        for m in methods:
            mm, mp = np.mean(res_m[m]), np.mean(res_p[m])
            print(
                f"| `{m}` | {mm:.4f} | {(mm / lp_m - 1) * 100:+.2f}% | "
                f"{mp:.4f} | {(mp / lp_p - 1) * 100:+.2f}% | {wins_vs_lp[m]:2d}/{n_inst} |"
            )
        print()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite",
        choices=("all", "core", "continuation", "stress"),
        default="all",
        help="Benchmark suite to run (default: all).",
    )
    args = parser.parse_args()
    if args.suite in ("all", "core"):
        run_core_benchmark()
    if args.suite in ("all", "continuation"):
        run_continuation_benchmark()
    if args.suite in ("all", "stress"):
        run_stress_suite()


if __name__ == "__main__":
    main()

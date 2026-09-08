"""Fractional min-max allocation oracle, interpreting (never calculating) FIBs.

One commodity per destination is equivalent to per-pair path allocation here:
each source injects its fixed demand and all downstream constraints depend only
on destination/context. Flows can be decomposed back into source-to-sink paths.
This is not unsplittable routing, hash simulation, or deployable group weights.
"""

import hashlib
import json
import math
import warnings
from collections import defaultdict
from fractions import Fraction

import numpy as np
import scipy
from scipy.optimize import OptimizeWarning, linprog
from scipy.sparse import coo_matrix

OPTIONS = {
    "presolve": True,
    "primal_feasibility_tolerance": 1e-9,
    "dual_feasibility_tolerance": 1e-9,
    "simplex_dual_edge_weight_strategy": "dantzig",
    # Forwarded by SciPy to its bundled HiGHS. No parallel solver scheduling.
    "threads": 1,
    "parallel": False,
    "random_seed": 0,
}
CHECK_TOL = 1e-7


def encoded(value):
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


class ModelError(ValueError):
    """An explicit unsupported/unreachable/invalid input, not solver failure."""


def pair_demands(case):
    scale = Fraction(
        case["demand_scale"]["numerator"], case["demand_scale"]["denominator"]
    )
    if scale <= 0:
        raise ModelError("invalid_demand_scale")
    pairs = defaultdict(Fraction)
    for f in case["flows"]:
        if not isinstance(f["demand"], int) or f["demand"] < 0:
            raise ModelError("invalid_demand")
        if f["src"] != f["dst"] and f["demand"]:
            pairs[f["src"], f["dst"]] += f["demand"] * scale
    return [(s, d, n.numerator, n.denominator) for (s, d), n in sorted(pairs.items())]


def build_model(graph, demands, forwarding=None):
    """Build a canonical sparse-flow model; input graph is the surviving graph.

    Each transition records destination, origin/target state, directed-edge ID.
    Restricted states are (router, spray|pointing), not just physical routers.
    All positive-weight reachable FIB choices must terminate correctly.
    """
    if graph["version"] != 1:
        raise ModelError("unsupported_graph_version")
    nodes = {n["id"] for n in graph["nodes"] if n["up"]}
    if len({n["id"] for n in graph["nodes"]}) != len(graph["nodes"]):
        raise ModelError("duplicate_node")
    if len({e["id"] for e in graph["edges"]}) != len(graph["edges"]):
        raise ModelError("duplicate_edge")
    all_nodes = {n["id"] for n in graph["nodes"]}
    edges, neighbors = [], defaultdict(set)
    for e in graph["edges"]:
        a, b = e["a"], e["b"]
        if a == b or a not in all_nodes or b not in all_nodes or e["capacity"] <= 0:
            raise ModelError("invalid_edge")
        if e["up"] and a in nodes and b in nodes:
            edges.extend(
                [(e["id"], a, b, e["capacity"]), (e["id"], b, a, e["capacity"])]
            )
            neighbors[a].add(b)
            neighbors[b].add(a)
    edges.sort()
    edge_index = {e[:3]: i for i, e in enumerate(edges)}
    pairs = defaultdict(Fraction)
    for src, dst, num, den in demands:
        if den <= 0 or num <= 0 or src == dst:
            raise ModelError("invalid_pair_demand")
        if src not in nodes or dst not in nodes:
            raise ModelError("physical_unreachable")
        pairs[src, dst] += Fraction(num, den)
    if not pairs:
        raise ModelError("no_remote_demand")
    total = sum(pairs.values())
    components = {}
    for dst in sorted({d for _, d in pairs}):
        reached, todo = {dst}, [dst]
        while todo:
            for n in sorted(neighbors[todo.pop()] - reached):
                reached.add(n)
                todo.append(n)
        components[dst] = reached
    if any(s not in components[d] for s, d in pairs):
        raise ModelError("physical_unreachable")

    transitions, supplies = set(), defaultdict(Fraction)
    for (s, d), demand in sorted(pairs.items()):
        supplies[d, s, "spray" if forwarding is not None else "physical"] += (
            demand / total
        )

    if forwarding is None:
        for dst, component in sorted(components.items()):
            for i, (_, a, b, _) in enumerate(edges):
                if a in component and a != dst:
                    transitions.add((dst, a, "physical", b, "physical", i))
    else:
        visited, visiting = set(), set()

        def visit(dst, router, context):
            state = (dst, router, context)
            if state in visiting:
                raise ModelError("forwarding_loop")
            if state in visited:
                return
            visiting.add(state)
            try:
                fib = forwarding["routers"][str(router)]
                action = fib[context][str(dst)]["action"]
                if action["kind"] == "deliver":
                    if router != dst or action["host"] != dst:
                        raise ModelError("wrong_delivery")
                elif action["kind"] == "group":
                    hops = fib["groups"][str(action["id"])]
                    if not hops or router == dst:
                        raise ModelError("invalid_group")
                    for hop in hops:
                        if not isinstance(hop["weight"], int) or hop["weight"] <= 0:
                            raise ModelError("invalid_weight")
                        target = hop["neighbor"]
                        edge = edge_index.get((hop["link"], router, target))
                        if edge is None:
                            raise ModelError("invalid_or_failed_nexthop")
                        visit(dst, target, "pointing")
                        transitions.add(
                            (dst, router, context, target, "pointing", edge)
                        )
                else:
                    raise ModelError("routing_unreachable")
            except KeyError as error:
                raise ModelError("missing_forwarding_state") from error
            visiting.remove(state)
            visited.add(state)

        for src, dst in sorted(pairs):
            visit(dst, src, "spray")

    return {
        "version": 1,
        "scope": "permitted" if forwarding is not None else "physical",
        "edges": edges,
        "transitions": sorted(transitions),
        "supplies": [
            (*s, v.numerator, v.denominator) for s, v in sorted(supplies.items())
        ],
        "total_demand": [total.numerator, total.denominator],
        "capacity_scale": min(e[3] for e in edges),
    }


def matrices(model):
    """x is a fraction of total demand; z = utilization * min_capacity / total.

    Conservation RHS and relative capacities are order-one, avoiding tiny raw
    utilization coefficients. Sink conservation is redundant and omitted.
    """
    arcs, edges = model["transitions"], model["edges"]
    states = sorted(
        {(d, a, ac) for d, a, ac, _, _, _ in arcs}
        | {(d, b, bc) for d, _, _, b, bc, _ in arcs if b != d}
        | {tuple(s[:3]) for s in model["supplies"]}
    )
    rows = {s: i for i, s in enumerate(states)}
    er, ec, ev, ur, uc, uv = [], [], [], [], [], []
    for i, (d, a, ac, b, bc, edge) in enumerate(arcs):
        er.append(rows[d, a, ac])
        ec.append(i)
        ev.append(1.0)
        if b != d:
            er.append(rows[d, b, bc])
            ec.append(i)
            ev.append(-1.0)
        ur.append(edge)
        uc.append(i)
        uv.append(1.0)
    for i, edge in enumerate(edges):
        ur.append(i)
        uc.append(len(arcs))
        uv.append(-edge[3] / model["capacity_scale"])
    eq = coo_matrix((ev, (er, ec)), shape=(len(states), len(arcs) + 1)).tocsr()
    ub = coo_matrix((uv, (ur, uc)), shape=(len(edges), len(arcs) + 1)).tocsr()
    rhs = np.zeros(len(states))
    for d, r, ctx, num, den in model["supplies"]:
        rhs[rows[d, r, ctx]] = num / den
    objective = np.zeros(len(arcs) + 1)
    objective[-1] = 1
    return objective, eq, rhs, ub


def certificate_checks(model, certificate):
    """Independently recompute primal/dual residuals; never trust status alone."""
    c, eq, rhs, ub = matrices(model)
    x, y, z, lower = (
        np.array(certificate[k]) for k in ["x", "eq_dual", "edge_dual", "lower_dual"]
    )
    if [len(x), len(y), len(z), len(lower)] != [len(c), len(rhs), ub.shape[0], len(c)]:
        raise ValueError("certificate dimensions")
    if not all(np.isfinite(a).all() for a in [x, y, z, lower]):
        raise ValueError("non-finite certificate")
    primal, dual = float(c @ x), float(rhs @ y)
    checks = {
        "primal_conservation": float(np.max(np.abs(eq @ x - rhs))),
        "primal_capacity": max(0.0, float(np.max(ub @ x))),
        "primal_nonnegative": max(0.0, float(-np.min(x))),
        "dual_stationarity": float(np.max(np.abs(c - eq.T @ y - ub.T @ z - lower))),
        "dual_edge_sign": max(0.0, float(np.max(z))),
        "dual_lower_sign": max(0.0, float(-np.min(lower))),
        "complementarity": max(
            float(np.max(np.abs(x * lower))), float(np.max(np.abs((ub @ x) * z)))
        ),
        "duality_gap": abs(primal - dual),
    }
    if max(checks.values()) > CHECK_TOL:
        raise ValueError(f"numerical certificate rejected: {checks}")
    scale = float(Fraction(*model["total_demand"])) / model["capacity_scale"]
    return {
        "residuals": checks,
        "primal_utilization": primal * scale,
        "dual_utilization": dual * scale,
    }


def solve(model):
    c, eq, rhs, ub = matrices(model)
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message="Unrecognized options detected:.*",
            category=OptimizeWarning,
        )
        result = linprog(
            c,
            A_eq=eq,
            b_eq=rhs,
            A_ub=ub,
            b_ub=np.zeros(ub.shape[0]),
            method="highs-ds",
            options=OPTIONS,
        )
    if not result.success:
        raise ValueError(f"allocation solver failed: {result.status}: {result.message}")
    certificate = {
        "x": result.x.tolist(),
        "eq_dual": result.eqlin.marginals.tolist(),
        "edge_dual": result.ineqlin.marginals.tolist(),
        "lower_dual": result.lower.marginals.tolist(),
    }
    return {
        "model_sha256": digest(model),
        "solver": {
            "scipy": scipy.__version__,
            "method": "highs-ds",
            "options": OPTIONS,
            "certificate_tolerance": CHECK_TOL,
        },
        "certificate": certificate,
        "checks": certificate_checks(model, certificate),
    }


def regularized_matrices(model, z_cap):
    """Minimize total hop work subject to the state-flow model and peak z <= z_cap.

    Hop work is the sum of all transition flows in fractions of total demand,
    i.e. demand-weighted mean hops. z_cap is in the normalized units of `matrices`.
    """
    c, eq, rhs, ub = matrices(model)
    objective = np.ones(len(c))
    objective[-1] = 0.0
    cap_row = np.zeros((1, len(c)))
    cap_row[0, -1] = 1.0
    ub = scipy.sparse.vstack([ub, coo_matrix(cap_row)]).tocsr()
    b_ub = np.zeros(ub.shape[0])
    b_ub[-1] = z_cap
    return objective, eq, rhs, ub, b_ub


def regularized_certificate_checks(model, z_cap, certificate):
    """Independent primal/dual residuals for the hop-work stage."""
    c, eq, rhs, ub, b_ub = regularized_matrices(model, z_cap)
    x, y, z, lower = (
        np.array(certificate[k]) for k in ["x", "eq_dual", "edge_dual", "lower_dual"]
    )
    if [len(x), len(y), len(z), len(lower)] != [len(c), len(rhs), ub.shape[0], len(c)]:
        raise ValueError("certificate dimensions")
    if not all(np.isfinite(a).all() for a in [x, y, z, lower]):
        raise ValueError("non-finite certificate")
    slack = ub @ x - b_ub
    primal, dual = float(c @ x), float(rhs @ y + b_ub @ z)
    checks = {
        "primal_conservation": float(np.max(np.abs(eq @ x - rhs))),
        "primal_capacity": max(0.0, float(np.max(slack))),
        "primal_nonnegative": max(0.0, float(-np.min(x))),
        "dual_stationarity": float(np.max(np.abs(c - eq.T @ y - ub.T @ z - lower))),
        "dual_edge_sign": max(0.0, float(np.max(z))),
        "dual_lower_sign": max(0.0, float(-np.min(lower))),
        "complementarity": max(
            float(np.max(np.abs(x * lower))), float(np.max(np.abs(slack * z)))
        ),
        "duality_gap": abs(primal - dual),
    }
    if max(checks.values()) > CHECK_TOL:
        raise ValueError(f"numerical certificate rejected: {checks}")
    scale = float(Fraction(*model["total_demand"])) / model["capacity_scale"]
    return {
        "residuals": checks,
        "hop_work": primal,
        "peak_z": float(x[-1]),
        "peak_utilization": float(x[-1]) * scale,
        "z_cap": z_cap,
    }


def solve_regularized(model, z_cap):
    c, eq, rhs, ub, b_ub = regularized_matrices(model, z_cap)
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message="Unrecognized options detected:.*",
            category=OptimizeWarning,
        )
        result = linprog(
            c,
            A_eq=eq,
            b_eq=rhs,
            A_ub=ub,
            b_ub=b_ub,
            method="highs-ds",
            options=OPTIONS,
        )
    if not result.success:
        raise ValueError(
            f"regularized solver failed: {result.status}: {result.message}"
        )
    certificate = {
        "x": result.x.tolist(),
        "eq_dual": result.eqlin.marginals.tolist(),
        "edge_dual": result.ineqlin.marginals.tolist(),
        "lower_dual": result.lower.marginals.tolist(),
    }
    return {
        "model_sha256": digest(model),
        "z_cap": z_cap,
        "objective": "hop_work",
        "solver": {
            "scipy": scipy.__version__,
            "method": "highs-ds",
            "options": OPTIONS,
            "certificate_tolerance": CHECK_TOL,
        },
        "certificate": certificate,
        "checks": regularized_certificate_checks(model, z_cap, certificate),
    }


QP_CHECK_TOL = 1e-6


def load_map(model):
    """Edge-load map M (edges × transitions) and normalization k_e = C_min / C_e."""
    arcs, edges = model["transitions"], model["edges"]
    rows = [edge for _, _, _, _, _, edge in arcs]
    m = coo_matrix(
        (np.ones(len(arcs)), (rows, range(len(arcs)))), shape=(len(edges), len(arcs))
    ).tocsr()
    k = np.array([model["capacity_scale"] / e[3] for e in edges])
    return m, k


def quadratic_problem(model, z_star, z_cap, alpha):
    """Minimize sum_e (z_e / z_star)^2 + alpha * hop_work, with peak z_e <= z_cap.

    z_e = k_e * (M x)_e is the normalized directional utilization of `matrices`.
    Conservation and nonnegativity are those of the state-flow model. Returns
    the Clarabel data: P, q, stacked A, b and cone sizes (equalities, x >= 0,
    peak rows).
    """
    _, eq, rhs, _ = matrices(model)
    m, k = load_map(model)
    n = m.shape[1]
    eq = eq[:, :n].tocsc()
    weighted = scipy.sparse.diags(k / z_star) @ m
    p = 2.0 * (weighted.T @ weighted).tocsc()
    q = np.full(n, float(alpha))
    cap = scipy.sparse.diags(k) @ m
    a = scipy.sparse.vstack([eq, -scipy.sparse.identity(n), cap]).tocsc()
    b = np.concatenate([rhs, np.zeros(n), np.full(m.shape[0], z_cap)])
    return p, q, a, b, (eq.shape[0], n, m.shape[0])


def quadratic_certificate_checks(model, z_star, z_cap, alpha, certificate):
    """Independent KKT residuals for the quadratic stage; convexity makes KKT sufficient."""
    p, q, a, b, (n_eq, n, n_cap) = quadratic_problem(model, z_star, z_cap, alpha)
    x = np.array(certificate["x"])[:-1]
    z = np.array(certificate["dual"])
    if len(x) != n or len(z) != n_eq + n + n_cap:
        raise ValueError("certificate dimensions")
    if not np.isfinite(x).all() or not np.isfinite(z).all():
        raise ValueError("non-finite certificate")
    slack = b - a @ x
    inequality = slice(n_eq, None)
    m, k = load_map(model)
    loads = k * (m @ x)
    checks = {
        "primal_conservation": float(np.max(np.abs(slack[:n_eq]))),
        "primal_nonnegative": max(0.0, float(-np.min(x))),
        "primal_capacity": max(0.0, float(np.max(loads - z_cap))),
        "dual_sign": max(0.0, float(-np.min(z[inequality]))),
        "stationarity": float(np.max(np.abs(p @ x + q + a.T @ z))),
        "complementarity": float(np.max(np.abs(slack[inequality] * z[inequality]))),
    }
    if max(checks.values()) > QP_CHECK_TOL:
        raise ValueError(f"numerical KKT certificate rejected: {checks}")
    peak = float(np.max(loads))
    if not math.isclose(peak, certificate["x"][-1], rel_tol=1e-9, abs_tol=1e-12):
        raise ValueError("recorded peak does not match the certificate loads")
    scale = float(Fraction(*model["total_demand"])) / model["capacity_scale"]
    active = loads > 0
    return {
        "residuals": checks,
        "plateau_energy": float(np.sum((loads / z_star) ** 2)),
        "hop_work": float(np.sum(x)),
        "objective": float(np.sum((loads / z_star) ** 2) + alpha * np.sum(x)),
        "peak_z": peak,
        "peak_utilization": peak * scale,
        "z_cap": z_cap,
        "edges_within_5pct": int(np.sum(loads >= 0.95 * peak)),
        "edges_within_10pct": int(np.sum(loads >= 0.90 * peak)),
        "active_edges": int(np.sum(active)),
        "active_transitions": int(np.sum(x > 1e-9)),
    }


def solve_quadratic(model, z_star, z_cap, alpha):
    import clarabel

    p, q, a, b, (n_eq, n, n_cap) = quadratic_problem(model, z_star, z_cap, alpha)
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.tol_gap_abs = 1e-10
    settings.tol_gap_rel = 1e-10
    settings.tol_feas = 1e-10
    cones = [clarabel.ZeroConeT(n_eq), clarabel.NonnegativeConeT(n + n_cap)]
    solution = clarabel.DefaultSolver(
        scipy.sparse.triu(p, format="csc"), q, a, b, cones, settings
    ).solve()
    # Interior-point status is advisory; the independent KKT residual check
    # below is the acceptance criterion for both Solved and AlmostSolved.
    if str(solution.status) not in ["Solved", "AlmostSolved"]:
        raise ValueError(f"quadratic solver failed: {solution.status}")
    x = np.array(solution.x)
    m, k = load_map(model)
    certificate = {
        "x": [*x.tolist(), float(np.max(k * (m @ x)))],
        "dual": list(solution.z),
    }
    return {
        "model_sha256": digest(model),
        "z_star": z_star,
        "z_cap": z_cap,
        "alpha": alpha,
        "objective": "plateau_energy_plus_hop_work",
        "status": str(solution.status),
        "solver": {
            "clarabel": clarabel.__version__,
            "tolerances": {"gap_abs": 1e-10, "gap_rel": 1e-10, "feas": 1e-10},
            "max_threads": 1,
            "certificate_tolerance": QP_CHECK_TOL,
        },
        "certificate": certificate,
        "checks": quadratic_certificate_checks(
            model, z_star, z_cap, alpha, certificate
        ),
    }

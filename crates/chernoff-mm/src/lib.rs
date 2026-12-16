//! Zero-hyperparameter Chernoff cumulant-generating-function Majorization-Minimization
//! (`Chernoff-MM`) for oblivious randomized dispatch and multipath routing.
//!
//! # Core mathematical insight
//! When class `i` dispatches independent items of sizes `d_{ir}` onto resource `j`
//! with static probability `x_{ij} in [0, 1]` and per-unit cost `c_{ij}`, the exact
//! cumulant generating function (log-MGF) of resource `j`'s load is
//!
//! ```text
//! Lambda_j(x; theta) = sum_{i, r} log(1 - x_{ij} + x_{ij} * exp(theta * d_{ir} * c_{ij}))
//! ```
//!
//! which is **strictly concave in `x`** for every `theta > 0`, vanishes at `x = 0`,
//! equals the exact deterministic load `theta * d * c` at `x = 1`, and yields the
//! provable, hyperparameter-free Chernoff upper bound on expected peak load:
//!
//! ```text
//! E[max_j L_j] <= min_{theta > 0} (1 / theta) * log( sum_j exp(Lambda_j(x; theta)) )
//! ```
//!
//! Linearizing the strictly concave `Lambda_j(x; theta) / theta` at the current iterate
//! yields a tight global affine majorizer, turning each step into a single small LP.
//! Combining this with geometric `theta`-continuation and a 2-counter `(sum_d, sum_d2)`
//! telemetry sketch (`d_eff = sum_d2 / sum_d`, `n_eff = sum_d^2 / sum_d2`) requires
//! zero tuning parameters and zero external solver dependencies.

pub mod lp;

use lp::{solve_lp, LpError, LpProblem};
use std::collections::{BTreeMap, BTreeSet};

/// Two-counter telemetry sketch of a flow/job class: `(sum_d, sum_d2)`.
///
/// Sufficient to represent both elephant classes (`n_eff = 1`) and bulk fine-grained
/// streams (`n_eff >> 1`) in `O(1)` memory without storing full item histograms.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct FlowSketch {
    /// First moment: `sum_r d_r > 0`.
    pub sum_d: f64,
    /// Second moment: `sum_r d_r^2 > 0`.
    pub sum_d2: f64,
}

impl FlowSketch {
    /// Construct from explicit `(sum_d, sum_d2)` moments.
    pub fn from_moments(sum_d: f64, sum_d2: f64) -> Self {
        Self { sum_d, sum_d2 }
    }

    /// Construct from a slice of positive item sizes.
    pub fn from_items(items: &[f64]) -> Self {
        let mut s1 = 0.0;
        let mut s2 = 0.0;
        for &d in items {
            if d > 0.0 {
                s1 += d;
                s2 += d * d;
            }
        }
        Self {
            sum_d: s1,
            sum_d2: s2,
        }
    }

    /// Effective item size `d_eff = sum_d2 / sum_d`.
    pub fn effective_size(&self) -> f64 {
        if self.sum_d > 1e-15 {
            self.sum_d2 / self.sum_d
        } else {
            0.0
        }
    }

    /// Effective item count `n_eff = sum_d^2 / sum_d2`.
    pub fn effective_count(&self) -> f64 {
        if self.sum_d2 > 1e-15 {
            (self.sum_d * self.sum_d) / self.sum_d2
        } else {
            1.0
        }
    }
}

/// Configuration for `Chernoff-MM` with `theta`-continuation and deterministic multi-starts.
#[derive(Clone, Debug)]
pub struct ChernoffConfig {
    /// Homotopy continuation multipliers applied to `theta_opt` (e.g., `[0.15, 0.40, 0.75, 1.0]`).
    /// Empty slice runs cold-start MM directly at optimal `theta`.
    pub continuation_scales: Vec<f64>,
    /// MM-LP iterations per continuation stage.
    pub stage_iters: usize,
    /// Final exact-`theta` polish iterations with damped line search.
    pub polish_iters: usize,
    /// Number of deterministic starts (1 = LP start only; >= 3 recommended for symmetry breaking).
    pub multi_starts: usize,
    /// Deterministic PRNG seed for symmetry-breaking starts.
    pub seed: u64,
}

impl Default for ChernoffConfig {
    fn default() -> Self {
        Self {
            continuation_scales: vec![0.15, 0.40, 0.75, 1.0],
            stage_iters: 2,
            polish_iters: 8,
            multi_starts: 3,
            seed: 2026,
        }
    }
}

/// Deterministic splitmix64 PRNG (zero external dependencies).
#[derive(Clone, Debug)]
struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Self {
        Self(seed.wrapping_add(0x9e37_79b9_7f4a_7c15))
    }
    fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9e37_79b9_7f4a_7c15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xbf58_476d_1ce4_e5b9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94d0_49bb_1331_11eb);
        z ^ (z >> 31)
    }
    /// Uniform float in `[-1.0, 1.0]`.
    fn next_sym(&mut self) -> f64 {
        let u = (self.next_u64() >> 11) as f64 * (1.0 / ((1u64 << 53) as f64));
        2.0 * u - 1.0
    }
}

/// 1D bounded golden-section minimization of `f(x)` on `[lo, hi]`.
fn minimize_scalar_1d<F: Fn(f64) -> f64>(f: F, mut lo: f64, mut hi: f64, tol: f64) -> (f64, f64) {
    let gr = 0.618_033_988_749_894_9; // (sqrt(5) - 1) / 2
    let mut c = hi - gr * (hi - lo);
    let mut d = lo + gr * (hi - lo);
    let mut fc = f(c);
    let mut fd = f(d);
    for _ in 0..48 {
        if (hi - lo) <= tol {
            break;
        }
        if fc < fd {
            hi = d;
            d = c;
            fd = fc;
            c = hi - gr * (hi - lo);
            fc = f(c);
        } else {
            lo = c;
            c = d;
            fc = fd;
            d = lo + gr * (hi - lo);
            fd = f(d);
        }
    }
    let mid = 0.5 * (lo + hi);
    let fm = f(mid);
    if fc <= fd && fc <= fm {
        (c, fc)
    } else if fd <= fm {
        (d, fd)
    } else {
        (mid, fm)
    }
}

// ============================================================================
// 1. Single-stage bipartite oblivious dispatch
// ============================================================================

/// Single-stage bipartite oblivious dispatch instance:
/// `num_classes` traffic/job classes dispatched across `num_resources` servers/links.
#[derive(Clone, Debug)]
pub struct BipartiteProblem {
    pub num_resources: usize,
    /// Per-class eligible edges: `eligible[i]` lists `(resource_idx, unit_cost)` pairs.
    pub eligible: Vec<Vec<(usize, f64)>>,
    /// Per-class 2-counter sketch `(sum_d, sum_d2)`.
    pub sketches: Vec<FlowSketch>,
}

/// Solution to a `BipartiteProblem`.
#[derive(Clone, Debug)]
pub struct BipartiteSolution {
    /// Dispatch probabilities matching `eligible[i]`: `probs[i][k]` is `x_{i, eligible[i][k].0}`.
    pub probs: Vec<Vec<f64>>,
    /// Exact hyperparameter-free Chernoff upper bound `min_{theta>0} (1/theta) log sum_j exp(Lambda_j)`.
    pub chernoff_bound: f64,
    /// Optimal tilting parameter `theta*`.
    pub theta_star: f64,
    /// Expected peak load `max_j mu_j(x)`.
    pub expected_peak: f64,
}

/// Solve a single-stage bipartite oblivious dispatch problem using `Chernoff-MM`.
pub fn solve_bipartite_sketch(
    prob: &BipartiteProblem,
    cfg: &ChernoffConfig,
) -> Result<BipartiteSolution, LpError> {
    let n = prob.eligible.len();
    let m = prob.num_resources;
    if prob.sketches.len() != n || n == 0 || m == 0 {
        return Err(LpError::InvalidInput(
            "empty or mismatched bipartite problem",
        ));
    }

    // Flatten edges: edge_idx -> (class i, local k, resource j, unit_cost)
    let mut edges: Vec<(usize, usize, usize, f64)> = Vec::new();
    let mut class_offsets = Vec::with_capacity(n + 1);
    for (i, row) in prob.eligible.iter().enumerate() {
        if row.is_empty() {
            return Err(LpError::InvalidInput("class has no eligible resources"));
        }
        class_offsets.push(edges.len());
        for (k, &(j, c)) in row.iter().enumerate() {
            if j >= m || c < 0.0 {
                return Err(LpError::InvalidInput("invalid resource index or cost"));
            }
            edges.push((i, k, j, c));
        }
    }
    class_offsets.push(edges.len());
    let num_e = edges.len();

    let d_eff: Vec<f64> = prob
        .sketches
        .iter()
        .map(FlowSketch::effective_size)
        .collect();
    let n_eff: Vec<f64> = prob
        .sketches
        .iter()
        .map(FlowSketch::effective_count)
        .collect();
    let sum_d: Vec<f64> = prob.sketches.iter().map(|s| s.sum_d).collect();

    // Solve weighted min-max LP over flattened x[0..num_e], z = z_pos - z_neg
    let solve_step_lp = |grad: &[f64], const_res: &[f64]| -> Result<Vec<f64>, LpError> {
        let z_pos = num_e;
        let z_neg = num_e + 1;
        let mut c = vec![0.0; num_e + 2];
        c[z_pos] = 1.0;
        c[z_neg] = -1.0;

        let mut eq_rows = Vec::with_capacity(n);
        for i in 0..n {
            let start = class_offsets[i];
            let end = class_offsets[i + 1];
            let entries: Vec<(usize, f64)> = (start..end).map(|idx| (idx, 1.0)).collect();
            eq_rows.push((entries, 1.0));
        }

        let mut ub_entries = vec![Vec::new(); m];
        for (idx, &(_, _, j, _)) in edges.iter().enumerate() {
            if grad[idx].abs() > 1e-15 {
                ub_entries[j].push((idx, grad[idx]));
            }
        }
        let mut ub_rows = Vec::with_capacity(m);
        for j in 0..m {
            let mut row = std::mem::take(&mut ub_entries[j]);
            row.push((z_pos, -1.0));
            row.push((z_neg, 1.0));
            ub_rows.push((row, -const_res[j]));
        }

        let lp_prob = LpProblem {
            num_vars: num_e + 2,
            c,
            eq_rows,
            ub_rows,
        };
        let sol = solve_lp(&lp_prob)?;
        let mut x = sol.x[..num_e].to_vec();
        // Renormalize each class simplex cleanly
        for i in 0..n {
            let start = class_offsets[i];
            let end = class_offsets[i + 1];
            let s: f64 = x[start..end].iter().map(|v| v.max(0.0)).sum();
            if s > 1e-12 {
                for v in &mut x[start..end] {
                    *v = v.max(0.0) / s;
                }
            } else {
                let u = 1.0 / (end - start) as f64;
                for v in &mut x[start..end] {
                    *v = u;
                }
            }
        }
        Ok(x)
    };

    // Initial min-max expected-load LP
    let base_grad: Vec<f64> = edges
        .iter()
        .map(|&(i, _, _, cost)| sum_d[i] * cost)
        .collect();
    let x0 = solve_step_lp(&base_grad, &vec![0.0; m])?;
    let mut mu0 = vec![0.0; m];
    for (idx, &(i, _, j, cost)) in edges.iter().enumerate() {
        mu0[j] += sum_d[i] * cost * x0[idx];
    }
    let z_scale = mu0.iter().copied().fold(0.0f64, f64::max).max(1e-6);

    let cgf_and_grad = |x: &[f64], theta: f64| -> (Vec<f64>, Vec<f64>) {
        let mut lam = vec![0.0; m];
        let mut grad = vec![0.0; num_e];
        for (idx, &(i, _, j, cost)) in edges.iter().enumerate() {
            let w = d_eff[i] * cost;
            let a = theta * w;
            let em = (-a).exp();
            let xi = x[idx].clamp(0.0, 1.0);
            let denom = ((1.0 - xi) * em + xi).max(1e-300);
            lam[j] += n_eff[i] * (a + denom.ln());
            grad[idx] = n_eff[i] * (1.0 - em) / (denom * theta);
        }
        let g: Vec<f64> = lam.into_iter().map(|l| l / theta).collect();
        (g, grad)
    };

    let exact_bound = |x: &[f64]| -> (f64, f64) {
        let center = -z_scale.ln();
        let (log_th, val) = minimize_scalar_1d(
            |lt| {
                let th = lt.exp();
                let mut lam = vec![0.0; m];
                for (idx, &(i, _, j, cost)) in edges.iter().enumerate() {
                    let xi = x[idx].clamp(0.0, 1.0);
                    if xi <= 1e-15 {
                        continue;
                    }
                    let a = th * d_eff[i] * cost;
                    let em = (-a).exp();
                    let denom = ((1.0 - xi) * em + xi).max(1e-300);
                    lam[j] += n_eff[i] * (a + denom.ln());
                }
                let mx = lam.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                let lse = mx + lam.iter().map(|&l| (l - mx).exp()).sum::<f64>().ln();
                lse / th
            },
            center - 5.0,
            center + 6.0,
            1e-2,
        );
        (val, log_th.exp())
    };

    let run_single = |x_init: &[f64]| -> (Vec<f64>, f64, f64) {
        let mut cur_x = x_init.to_vec();
        let (mut best_val, mut th_opt) = exact_bound(&cur_x);
        let mut best_x = cur_x.clone();

        for &sc in &cfg.continuation_scales {
            let th = (th_opt * sc).max(1e-9);
            for _ in 0..cfg.stage_iters {
                let (g_cur, grad) = cgf_and_grad(&cur_x, th);
                let mut lin = vec![0.0; m];
                for (idx, &(_, _, j, _)) in edges.iter().enumerate() {
                    lin[j] += grad[idx] * cur_x[idx];
                }
                let const_res: Vec<f64> = g_cur.iter().zip(&lin).map(|(g, l)| g - l).collect();
                let Ok(nxt) = solve_step_lp(&grad, &const_res) else {
                    break;
                };
                let diff = cur_x
                    .iter()
                    .zip(&nxt)
                    .map(|(a, b)| (a - b).abs())
                    .fold(0.0f64, f64::max);
                cur_x = nxt;
                let (val, new_th) = exact_bound(&cur_x);
                if val < best_val - 1e-7 {
                    best_val = val;
                    best_x = cur_x.clone();
                    th_opt = new_th;
                }
                if diff < 1e-4 {
                    break;
                }
            }
        }

        cur_x = best_x.clone();
        let mut th = th_opt;
        for _ in 0..cfg.polish_iters {
            let (g_cur, grad) = cgf_and_grad(&cur_x, th);
            let mut lin = vec![0.0; m];
            for (idx, &(_, _, j, _)) in edges.iter().enumerate() {
                lin[j] += grad[idx] * cur_x[idx];
            }
            let const_res: Vec<f64> = g_cur.iter().zip(&lin).map(|(g, l)| g - l).collect();
            let Ok(nxt) = solve_step_lp(&grad, &const_res) else {
                break;
            };
            let (val, new_th) = exact_bound(&nxt);
            if val < best_val - 1e-7 {
                best_val = val;
                best_x = nxt.clone();
                cur_x = nxt;
                th = new_th;
            } else {
                break;
            }
        }
        (best_x, best_val, th)
    };

    let (mut best_x, mut best_val, mut best_th) = run_single(&x0);
    let mut rng = Rng::new(cfg.seed);

    let mut starts: Vec<Vec<f64>> = Vec::new();
    if cfg.multi_starts >= 2 {
        // Uniform start (zero LP vertex bias)
        let mut x_uni = vec![0.0; num_e];
        for i in 0..n {
            let start = class_offsets[i];
            let end = class_offsets[i + 1];
            let u = 1.0 / (end - start) as f64;
            for v in &mut x_uni[start..end] {
                *v = u;
            }
        }
        starts.push(x_uni);
    }
    if cfg.multi_starts >= 3 {
        // Argmax-biased start to escape symmetric x=0.5 ties
        let mut x_arg = vec![0.0; num_e];
        for i in 0..n {
            let start = class_offsets[i];
            let end = class_offsets[i + 1];
            let mut best_k = start;
            for idx in start..end {
                if x0[idx] > x0[best_k] {
                    best_k = idx;
                }
            }
            for idx in start..end {
                x_arg[idx] = 0.25 * x0[idx] + if idx == best_k { 0.75 } else { 0.0 };
            }
        }
        starts.push(x_arg);
    }
    while starts.len() + 1 < cfg.multi_starts {
        let mut xp = x0.clone();
        for i in 0..n {
            let start = class_offsets[i];
            let end = class_offsets[i + 1];
            let mut s = 0.0;
            for v in &mut xp[start..end] {
                *v = (*v + 0.12 * rng.next_sym()).clamp(0.0, 1.0);
                s += *v;
            }
            if s > 1e-12 {
                for v in &mut xp[start..end] {
                    *v /= s;
                }
            } else {
                xp[start..end].copy_from_slice(&x0[start..end]);
            }
        }
        starts.push(xp);
    }

    for xp in &starts {
        let (cx, cv, ct) = run_single(xp);
        if cv < best_val {
            best_val = cv;
            best_x = cx;
            best_th = ct;
        }
    }

    let mut mu = vec![0.0; m];
    for (idx, &(i, _, j, cost)) in edges.iter().enumerate() {
        mu[j] += sum_d[i] * cost * best_x[idx];
    }
    let expected_peak = mu.iter().copied().fold(0.0f64, f64::max);

    let mut probs = Vec::with_capacity(n);
    for i in 0..n {
        probs.push(best_x[class_offsets[i]..class_offsets[i + 1]].to_vec());
    }
    Ok(BipartiteSolution {
        probs,
        chernoff_bound: best_val,
        theta_star: best_th,
        expected_peak,
    })
}

// ============================================================================
// 2. Multi-hop acyclic DAG / FIB weight optimization
// ============================================================================

/// A directed transition in a loop-free per-destination forwarding DAG.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DagArc {
    /// Destination identifier (groups states sharing the same FIB destination entry).
    pub dst: usize,
    /// Origin state ID (unique within `dst`, e.g., `(router, context)`).
    pub from_state: usize,
    /// Target state ID (`None` if this arc delivers directly to the destination).
    pub to_state: Option<usize>,
    /// Physical directed link index `0..edge_capacities.len()`.
    pub edge: usize,
}

/// One `(source_state, dst)` traffic class with its 2-counter sketch.
#[derive(Clone, Copy, Debug)]
pub struct DagDemand {
    pub dst: usize,
    pub src_state: usize,
    pub sketch: FlowSketch,
}

/// Multi-hop loop-free forwarding DAG weight-optimization problem.
#[derive(Clone, Debug)]
pub struct DagProblem {
    /// Capacities `C_e > 0` for each directed physical link `e`.
    pub edge_capacities: Vec<f64>,
    /// Permitted loop-free transitions.
    pub arcs: Vec<DagArc>,
    /// Active `(src_state, dst)` traffic sketches.
    pub demands: Vec<DagDemand>,
}

/// Optimal transition flows on the permitted DAG.
#[derive(Clone, Debug)]
pub struct DagSolution {
    /// Conserved normalized flow on each arc in `problem.arcs` (sum of outgoing arcs at
    /// each state defines the optimal split ratio for that FIB group).
    pub arc_flows: Vec<f64>,
    /// Exact hyperparameter-free Chernoff upper bound on `E[max_e utilization_e]`.
    pub chernoff_bound: f64,
    /// Optimal tilting parameter `theta*`.
    pub theta_star: f64,
}

struct DstPlan {
    n_states: usize,
    pair_ids: Vec<usize>,
    pair_dems: Vec<f64>,
    src_local_state: Vec<usize>,
    /// Topological steps: `(local_state_u, arc_indices, next_local_states_opt, active_edge_indices)`
    steps: Vec<(usize, Vec<usize>, Vec<Option<usize>>, Vec<usize>)>,
}

/// Optimize nexthop split ratios on any loop-free multi-hop forwarding DAG via `Chernoff-MM`.
pub fn solve_dag_sketch(prob: &DagProblem, cfg: &ChernoffConfig) -> Result<DagSolution, LpError> {
    let n_arcs = prob.arcs.len();
    let n_pairs = prob.demands.len();
    if n_arcs == 0 || n_pairs == 0 || prob.edge_capacities.is_empty() {
        return Err(LpError::InvalidInput("empty DAG problem"));
    }

    let total_demand: f64 = prob.demands.iter().map(|d| d.sketch.sum_d).sum();
    if total_demand <= 1e-15 {
        return Err(LpError::InvalidInput("zero total demand"));
    }

    // Compress active directed edges so unused physical edges do not bloat LP rows
    let mut active_edge_set = BTreeSet::new();
    for a in &prob.arcs {
        if a.edge >= prob.edge_capacities.len() || prob.edge_capacities[a.edge] <= 0.0 {
            return Err(LpError::InvalidInput("invalid edge index or capacity"));
        }
        active_edge_set.insert(a.edge);
    }
    let active_edges: Vec<usize> = active_edge_set.into_iter().collect();
    let edge_to_local: BTreeMap<usize, usize> = active_edges
        .iter()
        .enumerate()
        .map(|(li, &e)| (e, li))
        .collect();
    let n_edges = active_edges.len();
    let inv_caps: Vec<f64> = active_edges
        .iter()
        .map(|&e| 1.0 / prob.edge_capacities[e])
        .collect();
    let arc_local_edge: Vec<usize> = prob.arcs.iter().map(|a| edge_to_local[&a.edge]).collect();

    // Index states `(dst, state)` for flow-conservation equalities
    let mut states_set: BTreeSet<(usize, usize)> = BTreeSet::new();
    for a in &prob.arcs {
        states_set.insert((a.dst, a.from_state));
        if let Some(to) = a.to_state {
            states_set.insert((a.dst, to));
        }
    }
    for d in &prob.demands {
        states_set.insert((d.dst, d.src_state));
    }
    let states: Vec<(usize, usize)> = states_set.into_iter().collect();
    let state_to_eq: BTreeMap<(usize, usize), usize> =
        states.iter().enumerate().map(|(i, &st)| (st, i)).collect();
    let n_eq = states.len();

    let mut eq_entries = vec![Vec::new(); n_eq];
    for (ai, a) in prob.arcs.iter().enumerate() {
        eq_entries[state_to_eq[&(a.dst, a.from_state)]].push((ai, 1.0));
        if let Some(to) = a.to_state {
            eq_entries[state_to_eq[&(a.dst, to)]].push((ai, -1.0));
        }
    }
    let mut eq_rhs = vec![0.0; n_eq];
    for d in &prob.demands {
        eq_rhs[state_to_eq[&(d.dst, d.src_state)]] += d.sketch.sum_d / total_demand;
    }
    let base_eq_rows: Vec<(Vec<(usize, f64)>, f64)> = eq_entries
        .into_iter()
        .zip(eq_rhs)
        .filter(|(entries, rhs)| !entries.is_empty() || rhs.abs() > 1e-15)
        .collect();

    // Build per-destination topological forward-walk plans
    let mut arcs_by_dst_state: BTreeMap<(usize, usize), Vec<usize>> = BTreeMap::new();
    let mut dst_states_map: BTreeMap<usize, BTreeSet<usize>> = BTreeMap::new();
    for (ai, a) in prob.arcs.iter().enumerate() {
        arcs_by_dst_state
            .entry((a.dst, a.from_state))
            .or_default()
            .push(ai);
        dst_states_map
            .entry(a.dst)
            .or_default()
            .insert(a.from_state);
        if let Some(to) = a.to_state {
            dst_states_map.entry(a.dst).or_default().insert(to);
        }
    }
    let mut pairs_by_dst: BTreeMap<usize, Vec<usize>> = BTreeMap::new();
    for (pi, d) in prob.demands.iter().enumerate() {
        pairs_by_dst.entry(d.dst).or_default().push(pi);
        dst_states_map.entry(d.dst).or_default().insert(d.src_state);
    }

    let mut dst_plans: Vec<DstPlan> = Vec::with_capacity(pairs_by_dst.len());
    for (dst, pair_ids) in pairs_by_dst {
        let st_set = &dst_states_map[&dst];
        let mut indeg: BTreeMap<usize, usize> = st_set.iter().map(|&s| (s, 0)).collect();
        let mut adj: BTreeMap<usize, Vec<usize>> = BTreeMap::new();
        for &s in st_set {
            if let Some(aids) = arcs_by_dst_state.get(&(dst, s)) {
                for &ai in aids {
                    if let Some(to) = prob.arcs[ai].to_state {
                        adj.entry(s).or_default().push(to);
                        *indeg.get_mut(&to).unwrap() += 1;
                    }
                }
            }
        }
        let mut queue: Vec<usize> = indeg
            .iter()
            .filter_map(|(&s, &deg)| (deg == 0).then_some(s))
            .collect();
        let mut order = Vec::with_capacity(st_set.len());
        while let Some(u) = queue.pop() {
            order.push(u);
            if let Some(nbrs) = adj.get(&u) {
                for &v in nbrs {
                    let d = indeg.get_mut(&v).unwrap();
                    *d -= 1;
                    if *d == 0 {
                        queue.push(v);
                    }
                }
            }
        }
        if order.len() != st_set.len() {
            return Err(LpError::InvalidInput("forwarding graph contains a cycle"));
        }
        let local_id: BTreeMap<usize, usize> =
            order.iter().enumerate().map(|(i, &s)| (s, i)).collect();
        let pair_dems: Vec<f64> = pair_ids
            .iter()
            .map(|&pi| prob.demands[pi].sketch.sum_d)
            .collect();
        let src_local_state: Vec<usize> = pair_ids
            .iter()
            .map(|&pi| local_id[&prob.demands[pi].src_state])
            .collect();
        let mut steps = Vec::new();
        for (uid, &s) in order.iter().enumerate() {
            if let Some(aids) = arcs_by_dst_state.get(&(dst, s)) {
                let nexts: Vec<Option<usize>> = aids
                    .iter()
                    .map(|&ai| prob.arcs[ai].to_state.map(|to| local_id[&to]))
                    .collect();
                let edges: Vec<usize> = aids.iter().map(|&ai| arc_local_edge[ai]).collect();
                steps.push((uid, aids.clone(), nexts, edges));
            }
        }
        dst_plans.push(DstPlan {
            n_states: order.len(),
            pair_ids,
            pair_dems,
            src_local_state,
            steps,
        });
    }

    let d_eff: Vec<f64> = prob
        .demands
        .iter()
        .map(|d| d.sketch.effective_size())
        .collect();
    let n_eff: Vec<f64> = prob
        .demands
        .iter()
        .map(|d| d.sketch.effective_count())
        .collect();
    let totals: Vec<f64> = prob.demands.iter().map(|d| d.sketch.sum_d).collect();

    // Helper: solve conserved-flow min-max LP from sparse per-edge row coefficients
    let solve_rows_lp = |mut ub_entries: Vec<Vec<(usize, f64)>>,
                         const_edge: &[f64]|
     -> Result<(Vec<f64>, f64), LpError> {
        let z_pos = n_arcs;
        let z_neg = n_arcs + 1;
        let mut c = vec![0.0; n_arcs + 2];
        c[z_pos] = 1.0;
        c[z_neg] = -1.0;

        let mut ub_rows = Vec::with_capacity(n_edges);
        for le in 0..n_edges {
            let mut row = std::mem::take(&mut ub_entries[le]);
            row.push((z_pos, -1.0));
            row.push((z_neg, 1.0));
            ub_rows.push((row, -const_edge[le]));
        }
        let lp_prob = LpProblem {
            num_vars: n_arcs + 2,
            c,
            eq_rows: base_eq_rows.clone(),
            ub_rows,
        };
        let sol = solve_lp(&lp_prob)?;
        Ok((sol.x[..n_arcs].to_vec(), sol.objective))
    };

    let solve_arc_grad_lp =
        |grad_arc: &[f64], const_edge: &[f64]| -> Result<(Vec<f64>, f64), LpError> {
            let mut ub_entries = vec![Vec::new(); n_edges];
            for (ai, &le) in arc_local_edge.iter().enumerate() {
                if grad_arc[ai].abs() > 1e-15 {
                    ub_entries[le].push((ai, grad_arc[ai]));
                }
            }
            solve_rows_lp(ub_entries, const_edge)
        };

    // Initial flat min-max LP
    let base_grad: Vec<f64> = arc_local_edge
        .iter()
        .map(|&le| total_demand * inv_caps[le])
        .collect();
    let (x0, z0) = solve_arc_grad_lp(&base_grad, &vec![0.0; n_edges])?;
    let z_scale = z0.max(1e-6);

    // Exact topological forward walk -> Q[pair * n_edges + le] and reach[plan_idx][src * n_states + st]
    let forward_walk = |x: &[f64]| -> (Vec<f64>, Vec<Vec<f64>>) {
        let mut q = vec![0.0f64; n_pairs * n_edges];
        let mut reaches = Vec::with_capacity(dst_plans.len());
        for plan in &dst_plans {
            let n_src = plan.pair_ids.len();
            let mut reach = vec![0.0f64; n_src * plan.n_states];
            for (si, &init_st) in plan.src_local_state.iter().enumerate() {
                reach[si * plan.n_states + init_st] = 1.0;
            }
            for (uid, aids, nexts, edges) in &plan.steps {
                let mut sum_w = 0.0;
                for &ai in aids {
                    sum_w += x[ai].max(0.0);
                }
                let deg = aids.len();
                for si in 0..n_src {
                    let r_u = reach[si * plan.n_states + *uid];
                    if r_u <= 1e-15 {
                        continue;
                    }
                    let q_base = plan.pair_ids[si] * n_edges;
                    for k in 0..deg {
                        let pr = if sum_w > 1e-12 {
                            x[aids[k]].max(0.0) / sum_w
                        } else {
                            1.0 / deg as f64
                        };
                        if pr <= 1e-15 {
                            continue;
                        }
                        let tr = r_u * pr;
                        q[q_base + edges[k]] += tr;
                        if let Some(nxt) = nexts[k] {
                            reach[si * plan.n_states + nxt] += tr;
                        }
                    }
                }
            }
            reaches.push(reach);
        }
        (q, reaches)
    };

    // Pack non-zero Q entries for fast CGF evaluation during 1D theta search
    let eval_bound = |x: &[f64]| -> (f64, f64, Vec<f64>, Vec<Vec<f64>>) {
        let (q, reaches) = forward_walk(x);
        let mut active_q: Vec<(usize, usize, f64)> = Vec::new();
        for p in 0..n_pairs {
            let base = p * n_edges;
            for le in 0..n_edges {
                let qv = q[base + le];
                if qv > 1e-12 {
                    active_q.push((p, le, qv));
                }
            }
        }
        let center = -z_scale.ln();
        let (log_th, val) = minimize_scalar_1d(
            |lt| {
                let th = lt.exp();
                let mut lam = vec![0.0f64; n_edges];
                for &(p, le, qv) in &active_q {
                    let a = th * d_eff[p] * inv_caps[le];
                    let em = (-a).exp();
                    let denom = ((1.0 - qv) * em + qv).max(1e-300);
                    lam[le] += n_eff[p] * (a + denom.ln());
                }
                let mx = lam.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                let lse = mx + lam.iter().map(|&l| (l - mx).exp()).sum::<f64>().ln();
                lse / th
            },
            center - 5.0,
            center + 6.0,
            2e-2,
        );
        (val, log_th.exp(), q, reaches)
    };

    let mm_step =
        |cur_x: &[f64], theta: f64, q: &[f64], reaches: &[Vec<f64>]| -> Option<Vec<f64>> {
            // 1. Compute g_cur[le] = Lambda_e(q; theta) / theta and scaled d_g_dq[p, le]
            let mut g_cur = vec![0.0f64; n_edges];
            let mut scaled = vec![0.0f64; n_pairs * n_edges];
            for p in 0..n_pairs {
                let base = p * n_edges;
                let mult = total_demand / totals[p];
                let de = d_eff[p];
                let ne = n_eff[p];
                for le in 0..n_edges {
                    let qv = q[base + le];
                    let a = theta * de * inv_caps[le];
                    let em = (-a).exp();
                    let denom = ((1.0 - qv) * em + qv).max(1e-300);
                    if qv > 1e-15 {
                        g_cur[le] += (ne * (a + denom.ln())) / theta;
                    }
                    scaled[base + le] = mult * (ne * (1.0 - em) / (denom * theta));
                }
            }

            // 2. Exact reverse-mode DAG chain-rule Jacobian:
            //    d g_{e'} / d x_{a_k} = (sum_s pi_{s, u} * scaled[s, e']) * (H_{a_k}(e') - P(u ~> e'))
            //    On the flow-conservation polytope this telescopes identically to the 1-hop
            //    fluid LP when `scaled[s, e']` is uniform across `s`, while backpropagating
            //    exact per-source downstream collision penalties when `n_eff` is finite.
            let mut ub_entries: Vec<Vec<(usize, f64)>> = vec![Vec::new(); n_edges];
            let mut lin_cur = vec![0.0f64; n_edges];
            for (plan, reach) in dst_plans.iter().zip(reaches.iter()) {
                let n_src = plan.pair_ids.len();
                let mut p_reach: Vec<BTreeMap<usize, f64>> = vec![BTreeMap::new(); plan.n_states];
                for (uid, aids, nexts, edges) in plan.steps.iter().rev() {
                    let mut sum_w = 0.0;
                    for &ai in aids {
                        sum_w += cur_x[ai].max(0.0);
                    }
                    let deg = aids.len();
                    let mut map = BTreeMap::new();
                    for k in 0..deg {
                        let pr = if sum_w > 1e-12 {
                            cur_x[aids[k]].max(0.0) / sum_w
                        } else {
                            1.0 / deg as f64
                        };
                        if pr <= 1e-15 {
                            continue;
                        }
                        *map.entry(edges[k]).or_insert(0.0) += pr;
                        if let Some(nxt) = nexts[k] {
                            for (&le, &pv) in &p_reach[nxt] {
                                *map.entry(le).or_insert(0.0) += pr * pv;
                            }
                        }
                    }
                    p_reach[*uid] = map;
                }

                let mut pi = vec![0.0f64; n_src];
                let mut rel_edges = BTreeSet::new();
                for (uid, aids, nexts, edges) in &plan.steps {
                    if aids.len() <= 1 {
                        continue;
                    }
                    let mut f_tot = 0.0;
                    for si in 0..n_src {
                        f_tot += reach[si * plan.n_states + *uid] * plan.pair_dems[si];
                    }
                    if f_tot > 1e-12 {
                        for si in 0..n_src {
                            pi[si] =
                                (reach[si * plan.n_states + *uid] * plan.pair_dems[si]) / f_tot;
                        }
                    } else {
                        pi.fill(1.0 / n_src as f64);
                    }
                    rel_edges.clear();
                    rel_edges.extend(p_reach[*uid].keys().copied());
                    rel_edges.extend(edges.iter().copied());
                    for nxt in nexts.iter().flatten() {
                        rel_edges.extend(p_reach[*nxt].keys().copied());
                    }
                    for &le in &rel_edges {
                        let mut w_bar = 0.0;
                        for si in 0..n_src {
                            let share = pi[si];
                            if share > 1e-15 {
                                w_bar += share * scaled[plan.pair_ids[si] * n_edges + le];
                            }
                        }
                        if w_bar.abs() <= 1e-15 {
                            continue;
                        }
                        let p_u = p_reach[*uid].get(&le).copied().unwrap_or(0.0);
                        for (k, &ai) in aids.iter().enumerate() {
                            let h_k = (if edges[k] == le { 1.0 } else { 0.0 })
                                + nexts[k]
                                    .and_then(|nxt| p_reach[nxt].get(&le).copied())
                                    .unwrap_or(0.0);
                            let coeff = w_bar * (h_k - p_u);
                            if coeff.abs() > 1e-15 {
                                ub_entries[le].push((ai, coeff));
                                lin_cur[le] += coeff * cur_x[ai];
                            }
                        }
                    }
                }
            }

            // 3. Affine majorizer constants per edge
            let const_edge: Vec<f64> = g_cur.iter().zip(&lin_cur).map(|(g, l)| g - l).collect();
            solve_rows_lp(ub_entries, &const_edge).ok().map(|(x, _)| x)
        };

    let run_single = |x_init: &[f64]| -> (Vec<f64>, f64, f64) {
        let mut cur_x = x_init.to_vec();
        let (mut best_val, mut th_opt, mut q, mut reaches) = eval_bound(&cur_x);
        let mut best_x = cur_x.clone();

        for &sc in &cfg.continuation_scales {
            let th = (th_opt * sc).max(1e-9);
            for _ in 0..cfg.stage_iters {
                let Some(nxt) = mm_step(&cur_x, th, &q, &reaches) else {
                    break;
                };
                cur_x = nxt;
                let (val, new_th, nq, nr) = eval_bound(&cur_x);
                q = nq;
                reaches = nr;
                if val < best_val - 1e-7 {
                    best_val = val;
                    best_x = cur_x.clone();
                    th_opt = new_th;
                }
            }
        }

        cur_x = best_x.clone();
        let (bv, mut th, mut q, mut reaches) = eval_bound(&cur_x);
        best_val = bv;
        for _ in 0..cfg.polish_iters {
            let Some(nxt) = mm_step(&cur_x, th, &q, &reaches) else {
                break;
            };
            let mut improved = false;
            for &alpha in &[1.0, 0.5, 0.25] {
                let try_x: Vec<f64> = cur_x
                    .iter()
                    .zip(&nxt)
                    .map(|(a, b)| (1.0 - alpha) * a + alpha * b)
                    .collect();
                let (val, new_th, nq, nr) = eval_bound(&try_x);
                if val < best_val - 1e-7 {
                    best_val = val;
                    best_x = try_x.clone();
                    cur_x = try_x;
                    th = new_th;
                    q = nq;
                    reaches = nr;
                    improved = true;
                    break;
                }
            }
            if !improved {
                break;
            }
        }
        (best_x, best_val, th)
    };

    let (mut best_x, mut best_val, mut best_th) = run_single(&x0);
    let mut rng = Rng::new(cfg.seed);

    for _ in 1..cfg.multi_starts {
        let pert_grad: Vec<f64> = base_grad
            .iter()
            .map(|&g| g * (1.0 + 0.08 * rng.next_sym()))
            .collect();
        if let Ok((xp, _)) = solve_arc_grad_lp(&pert_grad, &vec![0.0; n_edges]) {
            let (cx, cv, ct) = run_single(&xp);
            if cv < best_val {
                best_val = cv;
                best_x = cx;
                best_th = ct;
            }
        }
    }

    Ok(DagSolution {
        arc_flows: best_x,
        chernoff_bound: best_val,
        theta_star: best_th,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bipartite_mixed_snaps_elephants_and_splits_bulk() {
        // 4 servers: 2 fine bulk streams (150x size 2 = 300 each) + 4 giant elephants (1x size 100 each)
        // Each bulk class eligible on all 4 servers; each elephant eligible on 2 servers.
        let mut eligible = Vec::new();
        let mut sketches = Vec::new();
        // 2 bulk classes
        for _ in 0..2 {
            eligible.push(vec![(0, 1.0), (1, 1.0), (2, 1.0), (3, 1.0)]);
            sketches.push(FlowSketch::from_items(&[2.0; 150]));
        }
        // 4 elephant classes, each eligible on 2 servers in a cycle
        for i in 0..4 {
            eligible.push(vec![(i, 1.0), ((i + 1) % 4, 1.0)]);
            sketches.push(FlowSketch::from_items(&[100.0]));
        }
        let prob = BipartiteProblem {
            num_resources: 4,
            eligible,
            sketches,
        };
        let sol = solve_bipartite_sketch(&prob, &ChernoffConfig::default()).expect("should solve");

        // All 4 elephants should snap decisively to 0/1 corners (max prob >= 0.99)
        for i in 2..6 {
            let max_p = sol.probs[i].iter().copied().fold(0.0f64, f64::max);
            assert!(
                max_p > 0.99,
                "elephant class {i} should snap to corner, got {:?}",
                sol.probs[i]
            );
        }
        // Bulk streams should remain split across multiple servers to balance load
        let bulk_active: usize = (0..2)
            .map(|i| sol.probs[i].iter().filter(|&&p| p > 0.05).count())
            .sum();
        assert!(
            bulk_active >= 4,
            "bulk classes should stay split across servers, got probs {:?}, {:?}",
            sol.probs[0],
            sol.probs[1]
        );
        // Expected peak should stay right at the balanced optimum (~250.0)
        assert!(
            sol.expected_peak <= 255.0,
            "expected peak {} should stay near 250.0",
            sol.expected_peak
        );
    }

    #[test]
    fn dag_solver_eliminates_elephant_collisions_on_parallel_paths() {
        // Simple 2-spine Clos: leaves 0,1,2,3 -> spines 4,5 -> dst leaves.
        // 4 single-elephant pairs (0->2, 1->2, 2->0, 3->0) all share the 2 spines!
        // Under uniform ECMP, 0->2 and 1->2 collide on spine 4 or 5 with prob 50% (expected max 150).
        // Chernoff-MM should deterministically assign 0->2 to one spine and 1->2 to the other (peak 100)!
        let edge_capacities = vec![1.0; 16]; // 8 bidirectional links = 16 directed edges
                                             // Edges: leaf i (0..4) -> spine s (0..2): e = i*2 + s (0..8)
                                             //        spine s (0..2) -> leaf j (0..4): e = 8 + s*4 + j (8..16)
        let mut arcs = Vec::new();
        for dst in [0usize, 2usize] {
            for leaf in 0..4 {
                if leaf == dst {
                    continue;
                }
                for s in 0..2 {
                    // leaf -> spine (state = 4 + s)
                    arcs.push(DagArc {
                        dst,
                        from_state: leaf,
                        to_state: Some(4 + s),
                        edge: leaf * 2 + s,
                    });
                }
            }
            for s in 0..2 {
                arcs.push(DagArc {
                    dst,
                    from_state: 4 + s,
                    to_state: None,
                    edge: 8 + s * 4 + dst,
                });
            }
        }
        let demands = vec![
            DagDemand {
                dst: 2,
                src_state: 0,
                sketch: FlowSketch::from_items(&[100.0]),
            },
            DagDemand {
                dst: 2,
                src_state: 1,
                sketch: FlowSketch::from_items(&[100.0]),
            },
            DagDemand {
                dst: 0,
                src_state: 2,
                sketch: FlowSketch::from_items(&[100.0]),
            },
            DagDemand {
                dst: 0,
                src_state: 3,
                sketch: FlowSketch::from_items(&[100.0]),
            },
        ];
        let prob = DagProblem {
            edge_capacities,
            arcs,
            demands,
        };
        let sol = solve_dag_sketch(&prob, &ChernoffConfig::default()).expect("dag should solve");
        // Check that Chernoff bound is right near deterministic optimum (~100 + tiny log(M)/theta)
        assert!(
            sol.chernoff_bound < 115.0,
            "Chernoff-MM should separate colliding elephants onto disjoint spines, bound={}",
            sol.chernoff_bound
        );
    }

    #[test]
    fn fluid_and_atomic_limits_recover_and_dominate_wcmp() {
        // Formal Theorem 2 verification:
        // (1) Fluid limit (`n_eff -> inf`) on a damaged Fat-Tree pod (Agg 4 has 2 working
        //     unit-capacity core exits; Agg 5 has 1 working unit-capacity core exit)
        //     recovers Google WCMP's exact `2/3 : 1/3` capacity-proportional split.
        let pod_prob = DagProblem {
            edge_capacities: vec![10.0, 10.0, 1.0, 1.0, 1.0],
            arcs: vec![
                DagArc {
                    dst: 99,
                    from_state: 0,
                    to_state: Some(4),
                    edge: 0,
                },
                DagArc {
                    dst: 99,
                    from_state: 0,
                    to_state: Some(5),
                    edge: 1,
                },
                DagArc {
                    dst: 99,
                    from_state: 4,
                    to_state: None,
                    edge: 2,
                },
                DagArc {
                    dst: 99,
                    from_state: 4,
                    to_state: None,
                    edge: 3,
                },
                DagArc {
                    dst: 99,
                    from_state: 5,
                    to_state: None,
                    edge: 4,
                },
            ],
            demands: vec![DagDemand {
                dst: 99,
                src_state: 0,
                // M = 3.0, V = 3e-5 => n_eff = 300,000 (fluid regime)
                sketch: FlowSketch::from_moments(3.0, 3e-5),
            }],
        };
        let pod_sol =
            solve_dag_sketch(&pod_prob, &ChernoffConfig::default()).expect("pod dag should solve");
        let s_out = pod_sol.arc_flows[0] + pod_sol.arc_flows[1];
        let split_agg4 = pod_sol.arc_flows[0] / s_out;
        let split_agg5 = pod_sol.arc_flows[1] / s_out;
        assert!(
            (split_agg4 - 2.0 / 3.0).abs() < 1e-3 && (split_agg5 - 1.0 / 3.0).abs() < 1e-3,
            "fluid limit should recover exact WCMP (2/3, 1/3), got ({split_agg4:.4}, {split_agg5:.4})"
        );

        // (2) Asymmetric 2-tier Clos(4, 4) with `(Leaf 0, Sp0)` and `(Leaf 1, Sp0)` down,
        //     under a `3 -> 1` gather (`0 -> 3`, `1 -> 3`, `2 -> 3` of demand `1.0` each)
        //     over the EXACT same valley-free up/down DAG:
        //     - Myopic Google WCMP splits healthy Leaf 2 `(1/4, 1/4, 1/4, 1/4)`, overloading
        //       downlinks `(Sp1..3 -> Leaf 3)` to `1/3 + 1/3 + 1/4 = 11/12 = 0.9167`.
        //     - Fluid `Chernoff-MM` (`n_eff = 10^5`) shifts Leaf 2 onto `Sp0` (`3/4 : 1/12 : 1/12 : 1/12`),
        //       achieving the exact `3/4 = 0.7500` cut optimum (`-18.2%` below WCMP).
        //     - Atomic `Chernoff-MM` (`n_eff = 1`, three single `1.0` elephants) snaps all three
        //       sources onto disjoint spines (`expected_peak = 1.0000` vs WCMP's `7/4 = 1.7500`).
        let mut arcs = Vec::new();
        let mut edge_caps = Vec::new();
        // Uplinks from leaves 0, 1, 2 to spines s in 0..4 (states 4..8)
        for leaf in 0..3usize {
            for s in 0..4usize {
                if (leaf == 0 || leaf == 1) && s == 0 {
                    continue; // (Leaf 0, Sp0) and (Leaf 1, Sp0) are down
                }
                let e = edge_caps.len();
                edge_caps.push(1.0);
                arcs.push(DagArc {
                    dst: 3,
                    from_state: leaf,
                    to_state: Some(4 + s),
                    edge: e,
                });
            }
        }
        // Downlinks from spines s in 0..4 (states 4..8) to dst Leaf 3
        for s in 0..4usize {
            let e = edge_caps.len();
            edge_caps.push(1.0);
            arcs.push(DagArc {
                dst: 3,
                from_state: 4 + s,
                to_state: None,
                edge: e,
            });
        }

        let fluid_clos = DagProblem {
            edge_capacities: edge_caps.clone(),
            arcs: arcs.clone(),
            demands: (0..3usize)
                .map(|src| DagDemand {
                    dst: 3,
                    src_state: src,
                    sketch: FlowSketch::from_moments(1.0, 1e-5),
                })
                .collect(),
        };
        let sol_fluid = solve_dag_sketch(&fluid_clos, &ChernoffConfig::default())
            .expect("fluid clos should solve");
        let fluid_peak = 3.0 * sol_fluid.arc_flows.iter().copied().fold(0.0f64, f64::max);
        assert!(
            (fluid_peak - 0.75).abs() < 1e-2 && sol_fluid.chernoff_bound <= 0.78,
            "fluid Chernoff-MM should achieve cut optimum 0.7500 (beating myopic WCMP 11/12 = 0.9167), got peak={fluid_peak}, bound={}",
            sol_fluid.chernoff_bound
        );

        let atomic_clos = DagProblem {
            edge_capacities: edge_caps,
            arcs,
            demands: (0..3usize)
                .map(|src| DagDemand {
                    dst: 3,
                    src_state: src,
                    sketch: FlowSketch::from_items(&[1.0]),
                })
                .collect(),
        };
        let sol_atomic = solve_dag_sketch(&atomic_clos, &ChernoffConfig::default())
            .expect("atomic clos should solve");
        let atomic_peak = 3.0 * sol_atomic.arc_flows.iter().copied().fold(0.0f64, f64::max);
        assert!(
            (atomic_peak - 1.0).abs() < 2e-2 && sol_atomic.chernoff_bound < 1.15,
            "atomic Chernoff-MM should separate all 3 elephants onto disjoint spines (peak ~1.0 vs WCMP 1.75), got peak={atomic_peak}, bound={}",
            sol_atomic.chernoff_bound
        );
    }
}

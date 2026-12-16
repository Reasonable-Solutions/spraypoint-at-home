# `chernoff-mm`

Zero-hyperparameter **Chernoff cumulant-generating-function Majorization-Minimization (`Chernoff-MM`)** for oblivious randomized dispatch and multipath routing, with zero external Rust dependencies.

## Problem

Given traffic or job classes $i = 1, \dots, N$ that independently dispatch items of sizes $\{d_{ir}\}$ onto eligible resources $j \in \mathcal{E}_i$ using static oblivious probabilities $x_{ij} \in [0, 1]$ (with $\sum_j x_{ij} = 1$) and per-unit costs $c_{ij}$, minimize the realized expected peak load $\mathbb{E}[\max_j L_j(x)]$.

Standard min-max LPs optimize only expected load $\mu_j(x)$, parking near fractional splits $x_{ij} \approx 1/2$ where Bernoulli variance $x_{ij}(1 - x_{ij})$ peaks. Deterministic integer rounding (`MILP-Det`, Lenstra–Shmoys–Tardos) forces $0/1$ corners, which blows up on fine-grained bulk streams and undersubscribed pools and times out at scale.

## Method

For any tilting parameter $\theta > 0$, the exact cumulant generating function (log-MGF) of resource $j$'s load is

$$\Lambda_j(x; \theta) = \sum_{i, r} \log\!\big(1 - x_{ij} + x_{ij} e^{\theta d_{ir} c_{ij}}\big),$$

which is **strictly concave in $x$** and satisfies the provable, hyperparameter-free Chernoff upper bound

$$\mathbb{E}[\max_j L_j(x)] \;\le\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{j=1}^M \exp\big(\Lambda_j(x; \theta)\big).$$

Because $\Lambda_j(x; \theta)/\theta$ is strictly concave in $x$, its first-order Taylor expansion at the current iterate $x^{(t)}$ is a tight global affine majorizer. Minimizing the max of those affine majorizers is a single small LP per iteration, coupled with geometric $\theta$-continuation ($0.15\,\theta^* \to \theta^*$) to avoid local basins.

### Two-counter telemetry sketch (`FlowSketch`)

Instead of full item-size histograms, `FlowSketch` summarizes each class by just two streaming counters $(M_i, V_i) = (\sum_r d_{ir}, \sum_r d_{ir}^2)$ via

$$d_{\text{eff}, i} = \frac{V_i}{M_i}, \qquad n_{\text{eff}, i} = \frac{M_i^2}{V_i}.$$

This recovers exact moments for both single-elephant classes ($n_{\text{eff}} = 1$) and fine-grained bulk streams ($n_{\text{eff}} \gg 1$), and can be collected in $O(1)$ memory from eBPF, sFlow, or switch counters.

## API

- `solve_bipartite_sketch(&BipartiteProblem, &ChernoffConfig)` — single-stage oblivious dispatch across heterogeneous servers, GPU pools, or consistent-hash shards.
- `solve_dag_sketch(&DagProblem, &ChernoffConfig)` — multi-hop acyclic forwarding DAG weight optimization (used by `spraypoint-core`'s `Strategy::ChernoffReweight`).
- `lp::solve_lp(&LpProblem)` — built-in zero-dependency sparse-aware two-phase Simplex LP solver with Bland's anti-cycling rule.

For large-scale Python workloads backed by HiGHS (`scipy.optimize.linprog`), see `analysis/chernoff_mm.py`.

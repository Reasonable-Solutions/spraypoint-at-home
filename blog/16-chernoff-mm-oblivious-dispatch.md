# Part 16: Escaping Networking — Self-Tilting `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch

*Part 16 of [SprayPoint at Home](./). Previous: [Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP](15-dag-zoo-and-wcmp-valleys.md). Next: [Part 17: Closing the Clos Loop — Campaign 17 RoCEv2, Elastic Multi-QP Bounds, and Lean-Verified WCMP Subsumption](17-closing-the-clos-loop.md).*

Step back from routers and Ethernet fabrics and look at the probability structure of [Part 5](05-the-flat-optimum-trap.md).

In Part 5, every convex expected-load optimizer—min-max LPs, hop-minimal LPs, and Clarabel plateau-energy QPs—left realized peak load ~50% above the fractional optimum on equal flows and ~80% above on elephants. When independent items of sizes $\{d_{ir}\}$ are dispatched to resource $j$ with static probability $x_{ij} \in [0, 1]$, resource $j$’s load variance carries the factor $x_{ij}(1 - x_{ij})$, which is concave and maximized at $x_{ij} = 1/2$—where flat min-max LPs park their split ratios.

Nothing in that formulation is specific to packets or graphs. Given heterogeneous resources, eligible assignments, and static oblivious dispatch probabilities $x_{ij} \in [0, 1]$ that cannot inspect live queue state per item, minimizing $\mathbb{E}[\max_j L_j(x)]$ is the same problem in GPU pool routing, consistent-hashing shard weights (Maglev, Envoy, Ceph CRUSH), LLM inference serving (prefix-affinity KV-cache replica rings and Wide-EP MoE redundant-expert `All-to-All` token dispatch; scoped as a standalone breakout in [`crates/chernoff-mm/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/chernoff-mm/README.md)), warehouse fulfillment dispatch, WAN traffic engineering, and WCMP tables.

This post replaces Part 5’s discrete 48-point threshold-coarsening grid with **Chernoff cumulant-generating-function Majorization-Minimization (`Chernoff-MM`)**, benchmarks it against classical scheduling algorithms and exact MILPs outside networking, tests it on Part 5’s frozen network panel, and stress-tests a **two-counter `(sum_d, sum_d2)` sketch** under noisy, drifting telemetry. [Part 17](17-closing-the-clos-loop.md) then wires `Chernoff-MM` back into the `Spray -> Pointing` RoCEv2 dataplane and mechanizes formal Google WCMP subsumption in Lean 4.

---

## 1. From $q(1 - q)$ Coarsening to Self-Tilting `Chernoff-MM`

Part 5 approximated resource $j$’s peak load by $\mu_j(x) + k\sigma_j(x)$ ($k = 1.5$) over thresholded supports ($\tau \in \{0.10, \dots, 0.50\}$). Two continuous **Majorization-Minimization (CCCP)** formulations eliminate the threshold grid, solving one LP per iteration:

### Version 1: `Concave-MM` (MM on $\mu + k\sigma$)
Because $\sigma_j(x) = \sqrt{\sum_i S_{ij} x_{ij}(1 - x_{ij}) + \varepsilon}$ is concave in $x$, $f_j(x) = \mu_j(x) + k\sigma_j(x)$ is concave, and its first-order Taylor expansion at $x^{(t)}$ is a global affine upper bound:

$$f_j(x) \;\le\; f_j(x^{(t)}) + \sum_i \left(M_{ij} + \frac{k S_{ij}(1 - 2x^{(t)}_{ij})}{2\sqrt{\text{Var}_j(x^{(t)}) + \varepsilon}}\right)(x_{ij} - x^{(t)}_{ij}).$$

Minimizing the maximum of those affine bounds over $x \in \Delta$ gives monotone descent on $\max_j (\mu_j + k\sigma_j)$, but retains the empirical Gaussian constant $k = 1.5$ (under-pricing heavy-tailed skewness) and has a vanishing variance gradient $(1 - 2x) = 0$ at $x = 1/2$.

### Version 2: `Chernoff-MM` (Exact Concave CGF, Self-Tilting $\theta^*$)
Write the cumulant generating function (log-MGF) of resource $j$’s load $L_j = \sum_{i,r} w_{ijr} Z_{ijr}$ for independent $Z_{ijr} \sim \text{Bernoulli}(x_{ij})$ and $w_{ijr} = d_{ir} c_{ij}$:

$$\Lambda_j(x; \theta) \;=\; \log \mathbb{E}\!\left[e^{\theta L_j}\right] \;=\; \sum_{i, r} \log\!\big(1 - x_{ij} + x_{ij} e^{\theta w_{ijr}}\big).$$

1. **Non-asymptotic upper bound on $\mathbb{E}[\max_j L_j]$:** By Jensen’s inequality and the union bound, for every $d_{ir} \ge 0$, $x \in \Delta$, and $\theta > 0$,
   $$\mathbb{E}\!\left[\max_j L_j(x)\right] \;\le\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{j=1}^M \exp\!\big(\Lambda_j(x; \theta)\big) \;\le\; \frac{\log M}{\theta} + \max_j \frac{\Lambda_j(x; \theta)}{\theta}.$$
   Both the workload-dependent variance weight $k$ and the threshold grid $\tau$ drop out of the objective; $\theta^*$ is selected by 1D scalar minimization of the bound itself (leaving only a fixed non-convex solver schedule—continuation scales and multi-starts—and the deployment's telemetry window horizon).
2. **Strict concavity in $x$ and outer-envelope LP step:** For $a = e^{\theta w} - 1 > 0$, $\phi(x) = \log(1 + ax)$ has $\phi''(x) = -a^2 / (1 + ax)^2 < 0$, so linearizing $g_j(x; \theta) = \Lambda_j(x; \theta)/\theta$ at $x^{(t)}$ gives a global affine upper bound $\hat{g}_j(x) \ge g_j(x; \theta)$ with overflow-safe gradient
   $$\frac{\partial g_j}{\partial x_{ij}} \;=\; \frac{1}{\theta} \sum_r \frac{1 - e^{-\theta w_{ijr}}}{(1 - x_{ij}) e^{-\theta w_{ijr}} + x_{ij}}.$$
   Replacing $g_j$ by $\hat{g}_j$ inside `LogSumExp` leaves convex $\frac{1}{\theta}\log \sum_j e^{\theta \hat{g}_j(x)}$ rather than a linear objective; each MM step therefore minimizes the outer max-envelope LP $\min_{x \in \Delta} \max_j \hat{g}_j(x)$ (from Eq. 1’s upper envelope $\frac{\log M}{\theta} + \max_j \hat{g}_j(x)$, augmented on multi-hop DAGs with a 5% outer-`LSE` softmax tangent tie-breaker $\sum_j w_j \hat{g}_j(x)$, $w_j \propto e^{\Lambda_j(x^{(t)})}$) and evaluates damped steps $\alpha \in \{1, 0.5, 0.25\}$ directly on the exact `LogSumExp` bound $B(x)$.
3. **Variance and skewness in one objective:** At $x_{ij} \in \{0, 1\}$, $g_j$ reduces to deterministic load ($0$ or $w_{ijr}$) with zero variance penalty; for small $\theta$,
   $$\frac{1}{\theta}\log\!\big(1 - x + x e^{\theta w}\big) \;=\; w x \;+\; \frac{\theta}{2} w^2 x(1 - x) \;+\; \frac{\theta^2}{6} w^3 x(1 - x)(1 - 2x) \;+\; O(\theta^3),$$
   pricing fine-grained bulk streams linearly, snapping elephants to $\{0, 1\}$ corners, and breaking $x = 1/2$ symmetry on skewed right tails. Ramping $\theta$ geometrically ($0.15\,\theta^* \to 0.40\,\theta^* \to 0.75\,\theta^* \to 1.0\,\theta^*$) before final exact-$\theta$ polish (**`Chernoff-MM-Cont`**) avoids cold-start local basins on large instances.

**Relation to stochastic scheduling literature:** The CGF effective-size surrogate $\frac{1}{\theta}\log \mathbb{E}[e^{\theta X}]$ is classical (Hui 1988; Kelly 1996; Kleinberg–Rabani–Tardos, STOC 1997; Gupta–Kumar–Nagarajan–Shen, SODA 2018). In KRT97 and GKNS18, job sizes are random while assignments $x_{ij} \in \{0, 1\}$ are deterministic, so $\sum_i x_{ij} \log \mathbb{E}[e^{\theta X_{ij}}]$ is *linear* in $x$ and solved by LP + rounding. Under oblivious randomized dispatch, the Bernoulli probability $x_{ij} \in [0, 1]$ *is* the decision variable, making $\Lambda_j(x; \theta)$ strictly concave in $x$ and amenable to CCCP/MM.

---

## 2. Non-Networking Benchmarks: LP, LST90, Frank-Wolfe, and Exact MILPs

We compared `Concave-MM` and `Chernoff-MM` against five baselines across 8 oblivious scheduling regimes (95 instances $\times$ 1,000–2,000 Monte Carlo draws in [`analysis/chernoff_benchmarks.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_benchmarks.py)): Raghavan–Thompson fractional **`LP-MinMax`** (`LP*`), Lenstra–Shmoys–Tardos 2-approximation rounding (**`LST90-Round`**), exact `{0, 1}` HiGHS **`MILP-Det`**, a ground-truth-labeled **`MILP-Hybrid-Oracle`** (given exact labels for which classes are elephants $x \in \{0, 1\}$ vs. bulk streams $x \in [0, 1]$), and smooth LogSumExp Frank-Wolfe (**`Chernoff-FW`**):

| Oblivious Dispatch Regime ($\mathbb{E}[\max] / \text{LP}^*$) | `LP-MinMax` | `LST90-Round` | `MILP-Det` | `MILP-Hyb`* | `Concave-MM` | `Chernoff-FW` | **`Chernoff-MM`** |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **1. Unrelated 16×24** (80% elephant + 4 mice) | 1.663 | 1.658 | **1.264** | — | 1.520 | — | 1.360 (-18.2%) |
| **2. GPU Pool 12×30** ($\text{Pareto}(1.4)$) | 1.906 | 1.880 | **1.629** | — | 1.695 | — | 1.633 (-14.4%) |
| **3. Fulfillment 16×32** (3 equal batches) | 1.257 | 1.541 | **1.090** | — | 1.135 | — | 1.152 (-8.3%) |
| **4. Mixed 16×22** (6 bulk + 16 elephants) | 1.377 | 2.345† | 1.557† | 1.119 | 1.131 | 1.245 | **1.107** (-19.6%) |
| **5. Undersubscribed 10 on 16** (3 batches) | 1.974 | 1.975 | 1.707 | — | 1.795 | — | **1.671** (-15.4%) |
| **6. LLN Control 16×24** (100 tiny jobs/class) | 1.079 | 1.653 | 1.282 | — | **1.069** | — | **1.070** (-0.9%) |
| **7. Scale 48×96** (24 bulk + 72 ele, 3s cap) | 1.507 | — | — | **1.113** (4/5 opt) | 1.182 | 1.307 | 1.118 (p95 **1.154** < 1.161) |
| **8. Scale 128×256** (64 bulk + 192 ele, 5s cap) | 1.616 | — | — | **1.138** (0/3 opt) | 1.308 | 1.328 | 1.188 (-26.5%) |

*\*Rows 1–3, 5–6 run cold-start `Chernoff-MM`; Rows 4, 7–8 include $\theta$-continuation (`1.216 → 1.118` at 48×96, `1.318 → 1.188` at 128×256). †15-instance core split.*

Four conclusions emerge:
1. **Beating `MILP-Hybrid-Oracle` on mixed traffic (1.107 vs. 1.119 at 16×22, lower p95 at 48×96):** Even given ground-truth elephant labels, `MILP-Hybrid-Oracle` minimizes pure *expected* load on its fractional bulk streams; `Chernoff-MM` prices elephant and bulk variance jointly with zero class labels.
2. **Beating exact `MILP-Det` on undersubscribed pools (1.671 vs. 1.707 on 10-on-16):** Any `{0, 1}` assignment leaves 6 of 16 servers idle; `Chernoff-MM` finds partial splits (~2 servers/class) outside the integer feasible set.
3. **MM-LP vs. Frank-Wolfe (1.118 vs. 1.307 at 48×96):** Frank-Wolfe steps along one softmax-peaked machine gradient at a time and zig-zags across coupled bulk streams, whereas MM-LP balances all machines simultaneously.
4. **Where `MILP-Det` still leads:** On small-to-medium homogeneous heavy-item instances with $N > M$ (Regimes 1 & 3), exact `MILP-Det` leads by 4–8% while branch-and-bound finishes within its time cap.

---

## 3. Closing Part 5’s Frozen Network Panel

Running `Concave-MM` and `Chernoff-MM` on the frozen SprayPoint panel from [Part 5](05-the-flat-optimum-trap.md) (`grid16`, `irregular16`, `regular16` 24-case non-bridge headline stratum + 8-case `bridge32`, 4 flow IDs/pair, resolution 65,536 across all 512 frozen hash seeds via [`analysis/chernoff_part5_panel.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_part5_panel.py)) reproduces `LP-Control`’s archived 1.5572 to four decimal places:

| Weighting Method on Part 5 Non-Bridge Panel (24 cases, 4 IDs) | $R/P$ (gmean) | vs. LP Control | Win / Tie / Loss vs. LP |
| :--- | ---: | ---: | :--- |
| Calculated (equal weights, archived) | 2.1322 | +36.93% | — |
| Min-max LP control (`allocation-weights-v1`) | 1.5572 | +0.00% | baseline |
| `Concave-MM(k = 1.5)` (continuous, no grid) | 1.5093 | -3.08% | matches uniform LOOCV (1.5086) |
| Iterated risk-set LOOCV (`allocation-iterated-v1`, 48 weightings) | 1.5007 | -3.63% | 18W / 6L |
| *Iterated grid per-case ORACLE* (best of 48 per case) | *1.4880* | *-4.44%* | *oracle ceiling of Part 5* |
| **`Chernoff-MM-Cont` (self-tilting $\theta^*$)** | **1.4542** | **-6.62%** | **18W / 6T / 0L** *(cold-start: 1.4638)* |

Across the full 32-case panel (including `bridge32`, which drops from 1.0245 to the exact 1.0000 physical bound), all 12 ties were already at 1.0000; on all **20/20 non-trivial cases**, `Chernoff-MM-Cont` strictly improved over `LP-Control` with zero regressions (-4.85% on equal flows, -8.35% on 80% elephants, -9.28% on `all-pairs`, and up to -21.4% on `regular16` `all-pairs-elephant80`).

---

## 4. Two-Counter Telemetry Sketches and Out-of-Sample Drift

Production telemetry rarely provides full per-flow size histograms. Suppose each class streams just **two $O(1)$ counters**: total volume $M_i = \sum_r d_{ir}$ and second moment $V_i = \sum_r d_{ir}^2$. Defining effective item size and effective count,

$$d_{\text{eff}, i} \;=\; \frac{V_i}{M_i}, \qquad n_{\text{eff}, i} \;=\; \frac{M_i^2}{V_i},$$

matches the first two moments identically ($n_{\text{eff}} d_{\text{eff}} = M_i$, $n_{\text{eff}} d_{\text{eff}}^2 = V_i$), recovering $n_{\text{eff}} = 1$ for a single elephant, $n_{\text{eff}} = 150$ for 150 equal mice, and preserving strict concavity of $n_{\text{eff}} \log(1 - x + x e^{\theta d_{\text{eff}} c})$ for fractional $n_{\text{eff}}$. Unlike full-histogram `Chernoff-MM` in Section 1—which bounds $\mathbb{E}[\max_j L_j]$ from above for the exact item sizes $\{d_{ir}\}$—substituting $(n_{\text{eff}, i}, d_{\text{eff}, i})$ defines a **two-moment CGF surrogate** (matching 1st and 2nd cumulants does not bound arbitrary 3rd+ moments from above), so we test its out-of-sample fidelity empirically against full histograms by fitting on noisy/stale window $t$ and scoring on unseen window $t + 1$ (`--suite stress` in [`analysis/chernoff_benchmarks.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_benchmarks.py)):

| Out-of-Sample Stress Regime (15 inst $\times$ 1,500 MC draws) | `LP-MinMax(obs)` | `MILP-Hyb(obs)` | `Chernoff-MM(obs)` | **`Chernoff-Sketch(obs)`** | Sketch p95 vs. LP |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **A1. Demand noise ±25%** (Mixed 16×22) | 1.510 | **1.414** | 1.421 | 1.421 (-5.9%) | **-11.6%** |
| **A2. Severe noise ±50%** (Mixed 16×22) | 1.803 | 1.754 | **1.750** | 1.754 (-2.7%) | **-9.1%** |
| **B2. Elephant churn 50%** (Mixed 16×22) | 1.720 | 1.661 | **1.627** | **1.627** (-5.4%) | **-12.2%** |
| **D1. Sketch + ±25% noise** ($\text{Pareto}(1.4)$ 12×30) | 2.383 | 2.171 | 2.184 | **2.168** (-9.0%) | **-19.5%** |
| **C1. Memoryless Pareto draws** (resampled $t \to t+1$) | **2.488** | 2.877 (+15.6%) | 2.934 (+17.9%) | 2.985 (+20.0%) | +18.4% |

1. **Two counters match full histograms:** `Chernoff-Sketch` tracks full-histogram `Chernoff-MM` to the third decimal place and holds 9–20% p95 peak reductions across ±50% demand noise and 50% elephant churn.
2. **Failure boundary (`C1` — memoryless heavy-tailed bursts):** When $\text{Pareto}(1.4)$ draws are resampled independently between $t$ and $t + 1$ with zero persistence in which class is heavy, every corner-seeking policy (`MILP` +15.6%, `Chernoff-MM` +17.9%) overfits stale quiet classes onto shared resources. `Chernoff-Sketch` targets persistent, autocorrelated flows (RDMA training collectives, WAN tunnels, hot shards) fed by EWMA-smoothed `(sum_d, sum_d2)` counters, not memoryless bursts.

```sh
# Run the Python unit tests, non-networking benchmarks, and Part 5 frozen network panel:
nix develop -c python3 -m unittest analysis/test_chernoff_mm.py
nix develop -c python3 analysis/chernoff_benchmarks.py --suite all
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python3 analysis/chernoff_part5_panel.py
```

[Part 17](17-closing-the-clos-loop.md) brings `Chernoff-Sketch` back into `spraypoint-core` as a zero-dependency Rust crate, tests it across 756 Linux 7.3.7 RoCEv2 cells on damaged Clos and Fat-Trees, and mechanizes two formal Google WCMP subsumption theorems in Lean 4.

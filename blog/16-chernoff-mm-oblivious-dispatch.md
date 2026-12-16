# Part 16: Escaping Networking — Zero-Hyperparameter `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch Beyond Fabrics

*Part 16 of [SprayPoint at Home](./). Previous: [Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP](15-dag-zoo-and-wcmp-valleys.md).*

Step back from routers and Ethernet fabrics and look at the probability structure of [Part 5](05-the-flat-optimum-trap.md).

In Part 5, every convex expected-load optimizer—min-max LPs, hop-minimal LPs, and Clarabel plateau-energy QPs—left realized peak load ~50% above the fractional optimum on equal flows and ~80% above on elephants. When independent items of sizes $\{d_{ir}\}$ are dispatched to resource $j$ with static probability $x_{ij} \in [0, 1]$, resource $j$’s load variance carries the factor $x_{ij}(1 - x_{ij})$, which is concave and maximized at $x_{ij} = 1/2$—where flat min-max LPs park their split ratios.

Nothing in that formulation is specific to packets or graphs. Given heterogeneous resources, eligible assignments, and static oblivious dispatch probabilities $x_{ij} \in [0, 1]$ that cannot inspect live queue state per item, minimizing $\mathbb{E}[\max_j L_j(x)]$ is the same problem in GPU pool routing, consistent-hashing shard weights (Maglev, Envoy, Ceph CRUSH), warehouse fulfillment dispatch, WAN traffic engineering, and RoCEv2 WCMP tables.

This post replaces Part 5’s discrete threshold-coarsening grid (`allocation-variance-v1` and `allocation-iterated-v1`) with **Chernoff cumulant-generating-function Majorization-Minimization (`Chernoff-MM`)**, benchmarks it against classical scheduling algorithms and exact MILPs outside networking, evaluates it on Part 5’s frozen 32-case network panel, stress-tests a **two-counter `(sum_d, sum_d2)` sketch** under noisy/drifting telemetry, runs it in Linux `7.3.7` KVM RoCEv2 on damaged Clos and Fat-Trees (**Campaign 17**, `756` cells), and proves **two formal WCMP subsumption and recovery theorems** mechanized in Lean 4.

---

## 1. From $q(1 - q)$ Coarsening to Hyperparameter-Free `Chernoff-MM`

Part 5 approximated resource $j$’s peak load by $\mu_j(x) + k\sigma_j(x)$ ($k = 1.5$) over a 48-point grid of thresholded supports ($\tau \in \{0.10, \dots, 0.50\}$). Two continuous **Majorization-Minimization (CCCP)** formulations eliminate the threshold grid, solving one LP per iteration:

### Version 1: `Concave-MM` (MM on $\mu + k\sigma$)
Because $\sigma_j(x) = \sqrt{\sum_i S_{ij} x_{ij}(1 - x_{ij}) + \varepsilon}$ is concave in $x$, $f_j(x) = \mu_j(x) + k\sigma_j(x)$ is concave, and its first-order Taylor expansion at $x^{(t)}$ is a tight global affine upper bound:

$$f_j(x) \;\le\; f_j(x^{(t)}) + \sum_i \left(M_{ij} + \frac{k S_{ij}(1 - 2x^{(t)}_{ij})}{2\sqrt{\text{Var}_j(x^{(t)}) + \varepsilon}}\right)(x_{ij} - x^{(t)}_{ij}).$$

Minimizing the maximum of those affine bounds over $x \in \Delta$ gives monotone descent on $\max_j (\mu_j + k\sigma_j)$, but retains the empirical Gaussian constant $k = 1.5$ (under-pricing heavy-tailed skewness) and has a vanishing variance gradient $(1 - 2x) = 0$ at $x = 1/2$.

### Version 2: `Chernoff-MM` (Exact Concave CGF, Zero Hyperparameters)
Write the cumulant generating function (log-MGF) of resource $j$’s load $L_j = \sum_{i,r} w_{ijr} Z_{ijr}$ for independent $Z_{ijr} \sim \text{Bernoulli}(x_{ij})$ and $w_{ijr} = d_{ir} c_{ij}$:

$$\Lambda_j(x; \theta) \;=\; \log \mathbb{E}\!\left[e^{\theta L_j}\right] \;=\; \sum_{i, r} \log\!\big(1 - x_{ij} + x_{ij} e^{\theta w_{ijr}}\big).$$

1. **Non-asymptotic upper bound on $\mathbb{E}[\max_j L_j]$:** By Jensen’s inequality and the union bound, for every $d_{ir} \ge 0$, $x \in \Delta$, and $\theta > 0$,
   $$\mathbb{E}\!\left[\max_j L_j(x)\right] \;\le\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{j=1}^M \exp\!\big(\Lambda_j(x; \theta)\big) \;\le\; \frac{\log M}{\theta} + \max_j \frac{\Lambda_j(x; \theta)}{\theta}.$$
   Both $k$ and $\tau$ drop out; $\theta$ is selected by 1D scalar minimization of the bound itself.
2. **Strict concavity in $x$:** For $a = e^{\theta w} - 1 > 0$, $\phi(x) = \log(1 + ax)$ has $\phi''(x) = -a^2 / (1 + ax)^2 < 0$. Linearizing $g_j(x; \theta) = \Lambda_j(x; \theta)/\theta$ at $x^{(t)}$ gives a global affine majorizer solved by one LP per step, with overflow-safe gradient
   $$\frac{\partial g_j}{\partial x_{ij}} \;=\; \frac{1}{\theta} \sum_r \frac{1 - e^{-\theta w_{ijr}}}{(1 - x_{ij}) e^{-\theta w_{ijr}} + x_{ij}}.$$
3. **Variance and skewness in one objective:** At $x_{ij} \in \{0, 1\}$, $g_j$ reduces to deterministic load ($0$ or $w_{ijr}$) with zero variance penalty; for small $\theta$,
   $$\frac{1}{\theta}\log\!\big(1 - x + x e^{\theta w}\big) \;=\; w x \;+\; \frac{\theta}{2} w^2 x(1 - x) \;+\; \frac{\theta^2}{6} w^3 x(1 - x)(1 - 2x) \;+\; O(\theta^3),$$
   pricing fine-grained bulk streams linearly, snapping elephants to $\{0, 1\}$ corners, and breaking $x = 1/2$ symmetry on skewed right tails.

**$\theta$-Continuation (`Chernoff-MM-Cont`):** Because minimizing a concave surrogate is non-convex, ramping $\theta$ geometrically ($0.15\,\theta^* \to 0.40\,\theta^* \to 0.75\,\theta^* \to 1.0\,\theta^*$) before final exact-$\theta$ polish avoids cold-start local basins on large instances.

**Relation to stochastic scheduling literature:** The CGF effective-size surrogate $\frac{1}{\theta}\log \mathbb{E}[e^{\theta X}]$ is classical (Hui 1988; Kelly 1996; Kleinberg–Rabani–Tardos, STOC 1997; Gupta–Kumar–Nagarajan–Shen, SODA 2018). In KRT97 and GKNS18, job sizes are random while assignments $x_{ij} \in \{0, 1\}$ are deterministic, so $\sum_i x_{ij} \log \mathbb{E}[e^{\theta X_{ij}}]$ is *linear* in $x$ and solved by LP + rounding. Under oblivious randomized dispatch, the Bernoulli probability $x_{ij} \in [0, 1]$ *is* the decision variable, making $\Lambda_j(x; \theta)$ strictly concave in $x$ and amenable to CCCP/MM.

---

## 2. Non-Networking Benchmarks: LP, LST90, Frank-Wolfe, and Exact MILPs

We compared `Concave-MM-MS` and `Chernoff-MM` (`Cold` and `Cont`) against five baselines across 7 oblivious scheduling regimes (`95` instances $\times$ `1,000–2,000` Monte Carlo draws; [`analysis/chernoff_benchmarks.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_benchmarks.py)):
- **`LP-MinMax`**: Raghavan–Thompson (1987) fractional expected-load LP (`LP*`).
- **`LST90-Round`**: Lenstra–Shmoys–Tardos (1990) parametric LP + bipartite-matching 2-approximation.
- **`MILP-Det`**: Exact deterministic `{0, 1}` assignment via HiGHS (`scipy.optimize.milp`).
- **`MILP-Hybrid-Oracle`**: An oracle MILP on mixed workloads given exact ground-truth labels for which classes are elephants ($x \in \{0, 1\}$) versus fractional bulk streams ($x \in [0, 1]$).
- **`Chernoff-FW-MS`**: Frank-Wolfe directly on the smooth LogSumExp Chernoff bound.

### Core 6-Regime Comparison (`E[max] / LP*`, 15 inst/regime $\times$ 2,000 MC draws)

| Regime | `LP-MinMax` | `LST90-Round` | `MILP-Det` | `MILP-Hyb`* | `Uniform-Coarsen` | `Concave-MM-MS` | **`Chernoff-MM-Cold`** |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **1. Unrelated `16×24`** (80% elephant + 4 mice) | `1.6633` | `1.6576` (`-0.3%`) | **`1.2640`** (`-24.0%`) | — | `1.4784` (`-11.1%`) | `1.5204` (`-8.6%`) | `1.3602` (`-18.2%`) |
| **2. GPU Pool `12×30`** (Pareto 1.4) | `1.9063` | `1.8801` (`-1.4%`) | **`1.6291`** (`-14.5%`) | — | `1.7146` (`-10.1%`) | `1.6949` (`-11.1%`) | `1.6325` (`-14.4%`) |
| **3. Fulfillment `16×32`** (3 equal batches) | `1.2565` | `1.5406` (`+22.6%`) | **`1.0899`** (`-13.3%`) | — | `1.1227` (`-10.7%`) | `1.1346` (`-9.7%`) | `1.1521` (`-8.3%`) |
| **4. Mixed `16×22`** (6 bulk + 16 elephants) | `1.3484` | `2.3454` (`+74.0%`) | `1.5573` (`+15.5%`) | `1.1160` (`-17.2%`) | `1.3204` (`-2.1%`) | **`1.1053`** (`-18.0%`) | `1.1104` (`-17.7%`) |
| **5. Undersubscribed `10 on 16`** (3 batches/class) | `1.9741` | `1.9753` (`+0.1%`) | `1.7071` (`-13.5%`) | — | `1.8215` (`-7.7%`) | `1.7951` (`-9.1%`) | **`1.6707`** (`-15.4%`) |
| **6. Control `16×24`** (100 tiny jobs/class, LLN) | `1.0789` | `1.6532` (`+53.2%`) | `1.2816` (`+18.8%`) | — | `1.0792` (`+0.0%`) | **`1.0692`** (`-0.9%`) | `1.0696` (`-0.9%`) |

### $\theta$-Continuation, Frank-Wolfe Ablation, and Scale Tests (`48×96` & `128×256`)

| Regime | `LP-MinMax` | `MILP-Oracle`* | `Concave-MM-MS` | `Chernoff-FW-MS` | `Chernoff-MM-Cold` | **`Chernoff-MM-Cont`** |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4. Mixed `16×22` (10 inst) | `1.3767` | `1.1187` (Hyb, 10/10 opt) | `1.1312` | `1.2451` (`-9.6%`) | `1.1164` (`-18.9%`) | **`1.1071`** (`-19.6%`, `p95 1.153`) |
| 7. Scale `48×96` (24 bulk + 72 ele, 3s cap) | `1.5069` | **`1.1128`** (Hyb, 4/5 opt) | `1.1821` | `1.3073` (`-13.2%`) | `1.2158` (`-19.3%`) | `1.1179` (`-25.8%`, `p95 1.154 < 1.161`) |
| 8. Scale `128×256` (64 bulk + 192 ele, 5s cap) | `1.6162` | **`1.1380`** (Hyb, 0/3 opt) | `1.3077` | `1.3283` (`-17.8%`) | `1.3183` (`-18.4%`) | `1.1880` (`-26.5%`, `p95 1.228`) |

1. **Beating `MILP-Hybrid-Oracle` on mixed traffic (`1.1071` vs. `1.1187` at `16×22`, lower `p95` at `48×96`):** `MILP-Hybrid-Oracle` knows which classes are elephants, yet still minimizes pure *expected* load on its fractional bulk streams; `Chernoff-MM-Cont` prices elephant and bulk variance jointly with zero class labels.
2. **Beating exact `MILP-Det` on undersubscribed pools (`1.6707` vs. `1.7071` on `10 on 16`):** Any `{0, 1}` assignment leaves 6 of 16 servers idle; `Chernoff-MM` finds non-integer partial splits (~2 servers/class) outside the integer feasible set.
3. **MM-LP vs. Frank-Wolfe (`1.1179` vs. `1.3073` at `48×96`):** Frank-Wolfe steps along one softmax-peaked machine gradient at a time and zig-zags across coupled bulk streams, whereas MM-LP balances all machines simultaneously and $\theta$-continuation removes cold-start basins (`1.2158 → 1.1179` at `48×96`, `1.3183 → 1.1880` at `128×256`).
4. **Where `MILP-Det` still leads:** On small-to-medium homogeneous heavy-item instances with $N > M$ (Regimes 1 & 3), exact `MILP-Det` leads by `4–8%` while branch-and-bound finishes within its time cap.

---

## 3. Part 5’s Frozen 32-Case Network Panel

Running `Concave-MM` and `Chernoff-MM` on the frozen 32-case SprayPoint panel from [Part 5](05-the-flat-optimum-trap.md) (`grid16`, `irregular16`, `regular16` non-bridge headline stratum + `bridge32`, 4 flow IDs/pair, `resolution = 65,536`, evaluated through `spraypoint-experiments realization` across all 512 frozen hash seeds via [`analysis/chernoff_part5_panel.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_part5_panel.py)) reproduces `LP-Control`’s archived `1.5572` to four decimal places:

| Method on Part 5 Non-Bridge Stratum (24 cases, 4 IDs) | R/P (gmean) | vs. LP Control | Notes |
| :--- | ---: | ---: | :--- |
| Calculated (equal weights, archived) | `2.1322` | `+36.93%` | |
| Min-max LP control (`allocation-weights-v1`) | `1.5572` | `+0.00%` | exact reproduction |
| Uniform best `resolve-10` (`allocation-variance-v1`) | `1.5241` | `-2.13%` | `16/24` wins |
| `Concave-MM(k=1.5)` (continuous, no grid) | `1.5093` | `-3.08%` | matches uniform LOOCV (`1.5086`) |
| Iterated risk-set best (`allocation-iterated-v1`) | `1.5076` | `-3.19%` | `18/24` wins |
| Iterated risk-set LOOCV (`allocation-iterated-v1`) | `1.5007` | `-3.63%` | 48 weightings, 12 chains |
| *Iterated grid per-case ORACLE* (`allocation-iterated-v1`) | *`1.4880`* | *`-4.44%`* | *per-case best of 48* |
| **`Chernoff-MM-Cold`** (zero hyperparameters) | `1.4638` | `-6.00%` | beats Part 5’s 48-point oracle |
| **`Chernoff-MM-Cont`** (zero hyperparameters) | **`1.4542`** | **`-6.62%`** | `18W / 6T / 0L` (`-2.3%` below oracle) |

| Stratum (`R/P` gmean) | `LP-Control` | `Concave-MM(1.5)` | `Chernoff-Cold` | **`Chernoff-Cont`** | vs. LP | W/T/L |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Non-Bridge Headline (24) | `1.5572` | `1.5093` | `1.4638` | **`1.4542`** | **`-6.62%`** | `18W/6T/0L` |
| Equal flows (12) | `1.4736` | `1.4314` | `1.4078` | **`1.4022`** | `-4.85%` | `9W/3T/0L` |
| 80% Elephants (12) | `1.6456` | `1.5915` | `1.5219` | **`1.5081`** | `-8.35%` | `9W/3T/0L` |
| All-Pairs (12) | `1.2948` | `1.2426` | `1.1799` | **`1.1746`** | `-9.28%` | `10W/2T/0L` |
| Permutation (12) | `1.8728` | `1.8332` | `1.8159` | **`1.8003`** | `-3.87%` | `8W/4T/0L` |
| `grid16` (8) | `1.4038` | `1.3512` | `1.3002` | **`1.2856`** | `-8.42%` | `8W/0T/0L` |
| `irregular16` (8) | `1.0136` | `1.0042` | `1.0000` | **`1.0000`** | `-1.34%` | `2W/6T/0L` |
| `regular16` (8) | `2.6538` | `2.5339` | `2.4122` | **`2.3919`** | `-9.87%` | `8W/0T/0L` |
| `bridge32` (8) | `1.0245` | `1.0004` | `1.0000` | **`1.0000`** | `-2.39%` | `2W/6T/0L` |

All 12 ties across the 32-case panel were already at the `1.0000` physical lower bound; on all `20/20` non-trivial cases (`LP > 1.0000`), `Chernoff-MM-Cont` strictly improved over `LP-Control` with zero regressions (`regular16-h1-all-pairs-elephant80`: `1.9997 → 1.5720`, `-21.4%`).

---

## 4. Two-Counter Telemetry Sketches and Out-of-Sample Drift

Production telemetry rarely provides full per-flow size histograms. Suppose each class streams just **two $O(1)$ counters**: total volume $M_i = \sum_r d_{ir}$ and second moment $V_i = \sum_r d_{ir}^2$. Define effective item size and effective count:

$$d_{\text{eff}, i} \;=\; \frac{V_i}{M_i}, \qquad n_{\text{eff}, i} \;=\; \frac{M_i^2}{V_i}.$$

Both moments match identically ($n_{\text{eff}} d_{\text{eff}} = M_i$, $n_{\text{eff}} d_{\text{eff}}^2 = V_i$), recovering $n_{\text{eff}} = 1$ for a single elephant, $n_{\text{eff}} = 150$ for 150 equal mice, and preserving strict concavity of $n_{\text{eff}} \log(1 - x + x e^{\theta d_{\text{eff}} c})$ for fractional $n_{\text{eff}}$. Fitting on noisy/stale window $t$ and scoring on unseen window $t + 1$ (`--suite stress` in [`analysis/chernoff_benchmarks.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_benchmarks.py)):

| Stress Regime (15 inst $\times$ 1,500 MC draws) | `LP-Uniform` | `LP-MinMax(obs)` | `MILP-Hyb(obs)` | `Chernoff-MM(obs)` | **`Chernoff-Sketch(obs)`** | `Chernoff-Damp15` | `Chernoff-Robust` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **A1. Telemetry noise ±25%** (Mixed `16×22`) | `2.6489` | `1.5103` (`p95 1.715`) | **`1.4139`** (`-6.4%`) | `1.4207` (`-5.9%`) | `1.4207` (`-5.9%`, `p95 -11.6%`) | `1.4481` (`-4.1%`) | `1.5071` (`-0.2%`) |
| **A2. Severe noise ±50%** (Mixed `16×22`) | `2.8345` | `1.8029` (`p95 2.049`) | `1.7540` (`-2.7%`) | **`1.7501`** (`-2.9%`, `p95 -9.3%`) | `1.7543` (`-2.7%`, `p95 -9.1%`) | `1.7604` (`-2.4%`) | `1.8414` (`+2.1%`) |
| **B1. Elephant churn 25%** (Mixed `16×22`) | `2.6515` | `1.5855` (`p95 1.898`) | `1.5303` (`-3.5%`) | `1.5140` (`-4.5%`) | **`1.5128`** (`-4.6%`, `p95 -17.0%`) | `1.5327` (`-3.3%`) | `1.6713` (`+5.4%`) |
| **B2. Extreme churn 50%** (Mixed `16×22`) | `2.6300` | `1.7198` (`p95 1.950`) | `1.6607` (`-3.4%`) | **`1.6273`** (`-5.4%`, `p95 -12.2%`) | **`1.6273`** (`-5.4%`, `p95 -12.2%`) | `1.6468` (`-4.3%`) | `1.7302` (`+0.6%`) |
| **D1. Sketch + ±25% noise** (Pareto `12×30`) | `3.2445` | `2.3831` (`p95 3.026`) | `2.1709` (`-8.9%`) | `2.1844` (`-8.3%`) | **`2.1681`** (`-9.0%`, `p95 -19.5%`) | `2.2106` (`-7.2%`) | `2.4627` (`+3.3%`) |
| **C1. Fresh memoryless Pareto draws** (`12×30`) | `2.8740` | **`2.4884`** (`p95 2.629`) | `2.8773` (`+15.6%`) | `2.9339` (`+17.9%`) | `2.9853` (`+20.0%`) | `2.8452` (`+14.3%`) | `2.8767` (`+15.6%`) |

1. **Two counters match full histograms:** `Chernoff-Sketch` holds `-9%` to `-20%` `p95` peak reductions across ±50% demand noise and 50% elephant churn (`A1–B2`, `D1`).
2. **Failure boundary (`C1` — memoryless heavy-tailed bursts):** When `Pareto(1.4)` draws are resampled independently between $t$ and $t + 1$ with zero persistence in which class is heavy, every corner-seeking policy (`MILP` `+15.6%`, `Chernoff-MM` `+17.9%`) overfits stale quiet classes onto shared resources. `Chernoff-Sketch` targets persistent, autocorrelated flows (RDMA training collectives, WAN tunnels, hot shards) fed by EWMA-smoothed `(sum_d, sum_d2)` counters, not memoryless bursts.

---

## 5. Damaged Clos & Fat-Tree RoCEv2: Simulation and Campaign 17 (`756` Cells)

### Offline Simulation on Campaign 16’s 3 Damaged Fabrics (`1..=252` Quantized Weights)

From [`analysis/chernoff_damaged_clos_sim.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_damaged_clos_sim.py):

| Topology & Workload | `spf_ecmp` | `wcmp` | `spray_cap_d2` | `wcmp+Chernoff` | **`spray+Chernoff`** | `spray+Ch(±25%)` | vs. WCMP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Clos(16, 4) 8-down** — `moe-8-1qp` | `231.8` | `231.8` | `295.7` | `156.6` | **`150.0`** | `150.0` | `-35.3%` |
| **Clos(16, 4) 8-down** — `ring-4qp` | `91.2` | `91.2` | `117.9` | `97.0` | **`85.9`** | `100.0` | `-5.8%` |
| **Fat-Tree `k=4` 4-down** — `skewed-perm-1qp` | `144.9` | `144.9` | `144.9` | **`100.0`** | **`100.0`** | `100.0` | `-31.0%` |
| **Fat-Tree `k=4` 4-down** — `moe-8-1qp` | `330.0` | `330.0` | `330.0` | **`207.4`** | `209.8` | `257.8` | `-37.2%` |
| **Fat-Tree `k=6` 6-down** — `skewed-perm-1qp` | `180.3` | `180.3` | `180.3` | **`100.0`** | **`100.0`** | `100.0` | `-44.5%` |
| **Fat-Tree `k=6` 6-down** — `moe-8-1qp` | `268.2` | `268.2` | `268.2` | **`150.0`** | **`150.0`** | `151.2` | `-44.1%` |

### Campaign 17: Linux `7.3.7` KVM RoCEv2 (`sokk-02`, 756 Cells)

We packaged `Chernoff-MM` as a zero-dependency Rust crate ([`crates/chernoff-mm`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/crates/chernoff-mm)), wired `Strategy::ChernoffReweight { base, sketches, max_weight, prune_subquantum, resolved }` into `spraypoint-core` (solving weights once at the controller while each switch validates resolved nexthops locally against its verified base DAG in `0.1 ms`), and ran **Campaign 17** across all three damaged RoCEv2 fabrics (`252` cells each = `756` cells, `n = 2` interleaved reps, `0` QP errors, `0.0000` OOO).

#### Static 1-QP & 4-QP Highlights (`n = 2` interleaved reps, `rdma_rxe`)

| Topology & Static Cell | `wcmp` | `spf_ecmp` | `cap_d2` | `wcmp_ch` | `spray_ch` | `spray_ch_noisy` (±25%) | Best Ch vs. WCMP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** `skewed-perm / 1qp` (Mbps) | `98.21` | `95.65` | `96.44` | `125.49` | **`127.24`** | `114.23` (`+16.3%`) | **`+29.6%`** |
| **Fat-Tree `k=4`** `ring / 1qp` p50 (ms) | `233.54` | `214.58` | `211.67` | **`183.83`** | `250.01` | `210.04` (`-10.1%`) | **`-21.3%`** |
| **Fat-Tree `k=4`** `mixed-fct / 1qp` mice p99 (ms) | `361.98` | `380.99` | `378.46` | `304.70` | `303.55` | **`270.08`** (`-25.4%`) | `-16.1%` |
| **Fat-Tree `k=4`** `mixed-fct / 4qp` mice p99 (ms) | `273.49` | `274.74` | `285.54` | **`231.17`** | `240.24` | `276.65` | **`-15.5%`** |
| **Fat-Tree `k=4`** `moe-8 / 1qp` p50 (ms) | `297.93` | `314.51` | `311.90` | `322.76` | **`282.37`** | `318.91` | **`-5.2%`** |
| **Clos(16, 4)** `elephant-4 / 4qp` (Mbps) | `127.68` | `130.30` | `132.71` | `129.30` | **`148.99`** | `133.12` | **`+16.7%`** |
| **Clos(16, 4)** `ring / 4qp` p50 (ms) | `313.94` | `312.88` | `269.19` | `353.92` | **`253.98`** | `279.39` | **`-19.1%`** |
| **Clos(16, 4)** `mixed-fct / 1qp` mice p99 (ms) | `250.49` | `194.59` | `235.29` | **`188.28`** | `262.82` | `230.42` | **`-24.8%`** |
| **Clos(16, 4)** `skewed-perm / 4qp` (Mbps) | `413.73` | **`428.00`** | `383.18` | `325.37` | `286.76` | `232.77` | `-21.4%` *(elastic cap)* |
| **Fat-Tree `k=6`** `moe-8 / 1qp` p50 (ms) | `503.09` | `467.72` | `507.40` | **`460.62`** | `519.56` | `511.37` | **`-8.4%`** |
| **Fat-Tree `k=6`** `ring / 1qp` p50 (ms) | `650.15` | `651.35` | `628.81` | **`616.63`** | `620.57` | `675.85` | **`-5.2%`** |
| **Fat-Tree `k=6`** `skewed-perm / 4qp` (Mbps) | `355.40` | `357.83` | **`371.77`** | `244.51` | `252.14` | `238.46` | `-29.1%` *(elastic cap)* |

#### Means Across All 252 Cells per Topology (Static + FlowCut Escape Combined)

| Topology | Strategy | Write Mbps | Ring p50 ms | MoE p50 ms | Mixed Mice p99 ms | Peak Util |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** | `wcmp` | `105.68` | `286.66` | **`262.90`** | `304.28` | `0.661` |
| **Fat-Tree `k=4`** | `spray_spf_cap_d2` | `104.45` | `277.55` | `264.67` | `312.50` | `0.666` |
| **Fat-Tree `k=4`** | `wcmp_chernoff` | `110.87` (`+4.9%`) | **`271.61`** (`-5.2%`) | `294.16` | `262.53` (`-13.7%`) | `0.669` |
| **Fat-Tree `k=4`** | **`spray_spf_chernoff`** | **`113.02`** (`+6.9%`) | `292.23` | `269.22` | **`262.29`** (`-13.8%`) | `0.665` |
| **Clos(16, 4)** | `wcmp` | **`224.49`** | `326.75` | **`201.88`** | `201.49` | `0.645` |
| **Clos(16, 4)** | `spray_spf_cap_d2` | `216.61` | **`303.41`** | `207.42` | **`197.48`** | `0.649` |
| **Clos(16, 4)** | `wcmp_chernoff` | `197.22` | `361.72` | `293.88` | `205.18` | `0.677` |
| **Clos(16, 4)** | `spray_spf_chernoff` | `181.69` | `307.05` | `257.84` | `252.90` | `0.657` |
| **Fat-Tree `k=6`** | `wcmp` | `190.03` | `366.01` | `325.86` | **`230.62`** | `0.688` |
| **Fat-Tree `k=6`** | `spray_spf_cap_d2` | **`191.66`** | **`349.78`** | `330.76` | `232.94` | `0.693` |
| **Fat-Tree `k=6`** | `wcmp_chernoff` | `162.57` | `359.71` (`-1.7%`) | **`316.65`** (`-2.8%`) | `247.57` | `0.730` |
| **Fat-Tree `k=6`** | `spray_spf_chernoff` | `163.92` | `366.11` | `329.69` | `239.44` | `0.723` |

#### Open-Loop Pinning vs. Closed-Loop Elastic Multi-QP Capping

1. **1-QP static RoCEv2 and damaged `fat-tree k=4` overall:** Where a single QP occupies at most one link at a time, `Chernoff-Sketch` delivers `+29.6%` write goodput (`-77%` to `-80%` ECN marks), `-21.3%` Ring step latency, `-16.1%` to `-24.8%` mixed 64 KB RPC mice `p99`, and `-8.4%` MoE / `-5.2%` Ring latency on 45-switch `fat-tree k=6`.
2. **Closed-loop elastic 4-QP writes (`skewed-permutation / 4qp-static` on `clos(16,4)` and `k=6`, `-21.4%` and `-29.1%`):** Two effects compounded here. First, Campaign 17’s harness (`build_chernoff_sketches` in [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py)) passed `flows_per_pair = 1` rather than `flows_per_pair * qps_per_flow`, feeding **pair-aggregated `n_eff = 1` sketches** even on `4-QP` and `8-QP` cells so the solver modeled 4 elastic QPs as one indivisible elephant. Second, an open-loop fixed-demand objective treats each pair’s rate as fixed and pins onto a single `25 Mbps` uplink to eliminate hash variance, whereas closed-loop elastic QPs expand to fill parallel uplinks (`4 × 25 = 100 Mbps`) when left spread. Likewise, `prune_subquantum = true` removes backup ports that host-side `FlowCut` escape (`4qp/8qp-escape`) needs to re-hash onto.
3. **Untested follow-up design for closed-loop elastic multi-QP classes:** A tight box cap $x_{ij} \le 1 / \min(Q, K)$ would be too restrictive: whenever $Q \ge K$ (e.g., $Q = 4$ QPs across $K = 4$ surviving spines), $x_{ij} \le 1/4$ with $\sum_{j=1}^4 x_{ij} = 1$ collapses the feasible simplex to a single uniform point $(1/4, 1/4, 1/4, 1/4)$, ruling out even asymmetric WCMP ratios. The clean (untested) extension combines (a) **per-QP sketches** ($n_{\text{eff}} = Q$, $d_{\text{eff}} = M_p / Q$), (b) a **slack** box upper bound $x_{ij} \le \min\!\big(1,\, \beta / \min(Q, K)\big)$ with $\beta \in (1, 2]$ (preventing `4 → 1` single-link collapse while keeping asymmetric capacity ratios feasible when $Q \ge K$), and (c) `prune_subquantum = false` whenever host `FlowCut` escape is enabled.

---

## 6. Formal Subsumption and Recovery of Google WCMP

Our framework recovers Google WCMP (Zhou et al., EuroSys 2014) along two independent axes—topologically via tier-free `CapacityHopDecay` and variationally via `Chernoff-MM`’s fluid limit—while extending WCMP across severed valley-free cuts, asymmetric global gathers, and atomic 1-QP elephants.

### Setup: Striped Folded Clos and $k$-ary Fat-Trees Under Arbitrary Link Failures
Let $G = (V_0 \sqcup V_1 \sqcup \dots \sqcup V_L, E)$ be an $(L + 1)$-tier **striped folded Clos / $k$-ary Fat-Tree**: hosts attach to ToRs $V_0$, edges run strictly between adjacent tiers $V_r \leftrightarrow V_{r+1}$ with uniform nominal capacity $C$, and from every apex switch $c \in V_\ell$ there is a unique downward valley-free path to any destination ToR $t \in V_0$ (pods partition tier-$r$ switches into stripes with no higher-tier intra-pod shortcuts). Let $F \subseteq E$ be an arbitrary set of failed links.

### Theorem 1 — Topology-Only WCMP Recovery and Valley Subsumption (`CapacityHopDecay`)

Consider `Strategy::SprayDag { dag: ShortestPathDag { max_fanout: None }, weights: CapacityHopDecay { max_weight: W, decay: γ, prune_subquantum: true } }`, taking zero tier labels as input:

1. **Bipartite parity and $\Delta = 0$ isolation of valley-free paths:** Any walk in $G \setminus F$ from $u \in V_r$ to $t \in V_0$ with maximum tier $\ell \ge r$ takes at least $\ell - r$ upward steps and $\ell$ downward steps, so $\text{len}(P) \ge 2\ell - r$ with equality if and only if $P$ is valley-free ($r \nearrow \ell \searrow 0$). Because striped pods have no higher-tier intra-pod shortcuts, whenever a valley-free path from $s \in V_0$ to $t \in V_0$ survives at minimum apex tier $\ell_0(s, t)$, every surviving valley-free path has shortest length $d_0 = 2\ell_0(s, t)$ ($\Delta = 0$) while every valley path takes at least $+2$ extra hops ($\Delta \ge 2$).
2. **Exact integer reduction to Google WCMP:** Let $P_0(s, t) = \{v \in N_{G \setminus F}(s) : \Delta_t(v) = 0\}$ have bottom-up pointing-DAG capacities $C_t(v)$, sum $S_0 = \sum_{v \in P_0} C_t(v)$, and maximum $C_{\max, 0} = \max_{v \in P_0} C_t(v) \ge S_0 / |P_0|$. Every valley port $u$ in class $c = \Delta_t(u) \ge 2$ has class-normalized score $C_t(u) / (\gamma^c S_c) \le \gamma^{-2}$. Whenever
   $$\gamma \;>\; \sqrt{2 W |P_0(s, t)|}$$
   (for $W = 252, |P_0| \le 4$, $\sqrt{2016} \approx 44.9$, so $\gamma = 64$ suffices), every $\Delta \ge 2$ valley port quantizes to `0` and is pruned, and on every $\Delta = 0$ port $v \in P_0(s, t)$ the class sum $S_0$ cancels identically:
   $$w(s \to v) \;=\; \left\lfloor \frac{W \cdot C_t(v) \cdot S_0 + \frac{1}{2} C_{\max, 0} S_0}{C_{\max, 0} S_0} \right\rfloor \;=\; \left\lfloor \frac{W \cdot C_t(v) + \frac{1}{2} C_{\max, 0}}{C_{\max, 0}} \right\rfloor.$$
   Because `ShortestPathDag` applies the identical bottom-up recursion $C_t(u) = \sum_{v : d_t(v) = d_t(u) - 1} \min(\text{cap}(u, v), C_t(v))$ in `Context::Pointing`, `CapacityHopDecay` produces identical forwarding DAGs and edge-traversal probabilities to Google WCMP across every valley-free-connected pair (`10,724/10,724` damaged 2-tier Clos pairs, `5,400/5,400` damaged `k = 6` Fat-Tree Agg–Core cut pairs, and `9,984/9,984` arbitrarily damaged `k = 4` Fat-Tree pairs in [`verify_wcmp_subsumption.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/verify_wcmp_subsumption.py)).
3. **Survivability subsumption:** When $F$ severs all valley-free paths between $(s, t)$ while $G \setminus F$ stays connected (`350` pairs in our sweep), valley-free WCMP blackholes $(s, t)$, whereas `ShortestPathDag` promotes shortest surviving 4- or 6-hop valley paths to $\Delta = 0$ with capacity-proportional weights, and admits $\gamma^{-\Delta}$-decayed single-bounce valleys at finite $\gamma \in [2, 16]$.

> [!NOTE]
> **Sharpness of both hypotheses:**
> 1. *Non-striped full-mesh 3-tier Clos:* If every pod Agg connects to every Core and two ToRs in the same pod lose all 2-hop Agg paths, a 4-hop Core path (`0 → 1 → 2 → 1 → 0`, valley-free at $\ell = 2$) ties in hop count with a 4-hop sibling-ToR valley (`0 → 1 → 0 → 1 → 0`), so tier-blind `ShortestPathDag` splits across both.
> 2. *Heterogeneous immediate uplink speeds:* When a ToR uplink itself degrades (e.g., `100G` LAG feeding a `400G` spine), Zhou et al. (§3.2) cap hop-1 weight by $\min(\text{cap}(u, v), C_t(v))$, whereas `CapacityHopDecay` weights hop-1 by $C_t(v)$ so 3-tier `100G` ToR→Agg links feeding Aggs with `300G` vs. `200G` of surviving Core capacity preserve `3 : 2` ratios rather than clamping to `1 : 1`. Variational `Chernoff-MM` resolves heterogeneous edge capacities across all tiers jointly in its LP constraints.

### Theorem 2 — Variational Recovery and Three-Regime Subsumption (`Chernoff-MM`)

Over any verified multi-hop DAG $\mathcal{D}$ with two-counter sketches $(M_p, V_p)$ and $n_{\text{eff}, p} = M_p^2 / V_p \in [1, \infty)$, `Chernoff-MM` minimizes
$$B(x) \;=\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{e \in E} \exp\!\left(\sum_{p} n_{\text{eff}, p} \log\!\Big(1 - q_{p,e}(x) + q_{p,e}(x)\, e^{\theta M_p / (n_{\text{eff}, p} C_e)}\Big)\right)$$
via the **reverse-mode DAG Markov perturbation Jacobian** $G_{e', a_k} = \bar{W}_{u, e'}\big(H_{a_k}(e') - P(u \leadsto e')\big)$, spanning three regimes as a function of $n_{\text{eff}}$:

1. **Fluid limit ($n_{\text{eff}, p} \to \infty$ at fixed $M_p$):** Uniformly on $\Delta(\mathcal{D})$,
   $$\max_{e \in E} \mu_e(x) \;\le\; B(x) \;\le\; \max_{e \in E} \mu_e(x) + O\!\left(\sqrt{\frac{\log |E|}{\min_p n_{\text{eff}, p}}}\right) \;\xrightarrow{n_{\text{eff}} \to \infty}\; \max_{e \in E} \mu_e(x),$$
   and $\frac{\partial(\Lambda_e / \theta)}{\partial q_{p,e}} \to \frac{M_p}{C_e}$ becomes independent of $p$ and $q$, telescoping $G_{e', a_k}$ on the flow-conservation polytope to the exact min-max multicommodity-flow LP in one step:
   - *Uniform fluid recovery:* On damaged `Clos(N, K)` where $1 \le M \le N - 1$ leaves lose a spine (cut bound $\frac{N-1}{K-1}$), every healthy leaf’s WCMP load onto a healthy spine is $\frac{M}{K-1} + \frac{N-1-M}{K} \le \frac{N-1}{K-1}$, so Google WCMP is cut-optimal and fluid `Chernoff-MM` recovers WCMP’s capacity ratios (`(2/3, 1/3)` to `< 10^{-3}` on a 2- vs. 1-core damaged Fat-Tree pod).
   - *Non-uniform fluid dominance:* On `Clos(4, 4)` with `(Leaf 0, Sp0)` and `(Leaf 1, Sp0)` down under a `3 → 1` gather (`0, 1, 2 → 3` at rate `1` each), myopic WCMP splits healthy `Leaf 2` equally `(1/4, 1/4, 1/4, 1/4)`, overloading `(Sp1..3 → Leaf 3)` to `11/12 ≈ 0.9167` while leaving `(Sp0 → Leaf 3)` at `1/4`. Fluid `Chernoff-MM` shifts `Leaf 2` to `(3/4, 1/12, 1/12, 1/12)` (`252 : 28 : 28 : 28`), hitting the `3/4 = 0.7500` cut optimum (`-18.2%`) on the same valley-free paths.
2. **Moderate-$n_{\text{eff}}$ saddle-point limit:** Expanding $\Lambda_e/\theta \approx \mu_e + \frac{\theta}{2}\sigma_e^2$ around active bottleneck multiplicity $M_{\text{eff}} \in [1, |E|]$ gives $\theta^* = \sqrt{2 \log M_{\text{eff}}} / \sigma_{e^*}$ and $B(x) \approx \max_e (\mu_e(x) + \sqrt{2 \log M_{\text{eff}}}\,\sigma_e(x))$, matching Part 5’s empirical $k = 1.50$ at $M_{\text{eff}} \approx 3.1$.
3. **Atomic limit ($n_{\text{eff}, p} = 1$):** At $q \in \{0, 1\}$, $\frac{1}{\theta}\log(1 - q + q e^{\theta w}) \equiv w q$ has zero variance penalty while interior splits incur strict concave excess $\to w(1 - q) > 0$ as $\theta \to \infty$. On the same damaged `Clos(4, 4)` `3 → 1` gather with three unit elephants (`1`-QP streams), WCMP averages $\mathbb{E}[\max] = 7/4 = 1.7500$ across its $3 \times 3 \times 4 = 36$ hash outcomes, whereas `Chernoff-MM` ($n_{\text{eff}} = 1$) backpropagates the downlink collision Jacobian and assigns disjoint spines with peak `1.0000` (`-42.9%`).

| Regime / Property | Google WCMP (Zhou et al. 2014) | `SprayDag(SPF, CapacityHopDecay)` | `Chernoff-MM` (`ChernoffReweight`) |
| :--- | :--- | :--- | :--- |
| **Inputs** | Tier labels + link capacities | Topology + capacities (zero tiers) | Base verified DAG + `(sum_d, sum_d2)` |
| **Uniform fluid Clos/Fat-Tree (`n_eff → ∞`)** | Cut-optimal capacity ratios | Exact recovery ($\gamma > \sqrt{2 W |P_0|}$, pruned) | Exact recovery (`(2/3, 1/3)` in 1 LP step) |
| **Severed valley-free paths** | Blackholes (needs separate fallback) | Automatic loop-free valley promotion | Optimizes weights over surviving valley DAG |
| **Asymmetric non-uniform fluid gather** | Myopic (`11/12 = 0.9167` on `Clos(4,4)`) | Myopic at $\gamma \to \infty$; valley offload at finite $\gamma$ | Cut optimum (`3/4 = 0.7500`, `-18.2%`) |
| **Atomic 1-QP elephants (`n_eff = 1`)** | Hash collisions (`7/4 = 1.7500`) | Hash collisions (`7/4 = 1.7500`) | Disjoint `0/1` spines (`1.0000`, `-42.9%`) |

---

## 7. Libraries, Reproducibility Scripts, and Lean 4 Mechanization

- **Lean `4.35.0` + Mathlib4 formalization ([`lean/`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/lean), `nix build .#lean-proofs`):** Zero-`sorry` proofs audited at compile time via `Lean.collectAxioms` (`#assert_standard_axioms` in [`lean/SpraypointProofs.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs.lean)):
  - [`SpraypointProofs/ContextSafety.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ContextSafety.lean): 1-bit `Spray -> Pointing` loop-freedom (`no_forwarding_cycle`) and single-bounce hop bound (`spray_only_at_head`, `spray_trace_hops_le_succ_rank`).
  - [`SpraypointProofs/WcmpTopology.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/WcmpTopology.lean): Theorem 1 bipartite parity (`Walk.length_eq_two_maxTier_iff_isValleyFree`), striped Clos/Fat-Tree valley isolation (`Walk.striped_tor_valley_isolation`), non-striped 4-hop sharpness counterexample (`non_striped_four_hop_tie_counterexample`), and exact `Nat.div` floor-division WCMP collapse (`valley_port_quantizes_to_zero`, `delta_zero_exact_nat_wcmp_recovery`).
  - [`SpraypointProofs/ChernoffMm.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ChernoffMm.lean): Theorem 2 CGF strict concavity (`cgfSurrogate_strictConcaveOn`, `cgfSurrogate_gt_linear_on_interior`), stabilized gradient & global affine majorizer (`cgfGradStabilized_eq_cgfGrad`, `cgfSurrogate_le_affine_majorizer`), two-counter fluid sandwich & LogSumExp envelope (`sketchCgf_fluid_sandwich`, `logSumExp_envelope`), reverse-mode DAG Jacobian telescoping (`reverse_mode_jacobian_telescopes`), and damaged-Clos WCMP cut optimality & `Chernoff-MM` dominance (`uniform_damaged_clos_wcmp_cut_optimal`, `damaged_clos44_fluid_and_atomic_dominance`).
- **Zero-dependency Rust crate ([`crates/chernoff-mm`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/crates/chernoff-mm)):** Two-phase Simplex LP solver (`src/lp.rs`, Bland anti-cycling), `solve_bipartite_sketch`, `solve_dag_sketch`, and `FlowSketch`, wired into `spraypoint-core` via `Strategy::ChernoffReweight`.
- **Python library and benchmark scripts ([`analysis/chernoff_mm.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_mm.py)):** SciPy/HiGHS `solve_bipartite_chernoff` and `solve_dag_chernoff`, plus standalone reproduction scripts for Sections 2–6 ([`chernoff_benchmarks.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_benchmarks.py), [`chernoff_part5_panel.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_part5_panel.py), [`chernoff_damaged_clos_sim.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_damaged_clos_sim.py), [`verify_wcmp_subsumption.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/verify_wcmp_subsumption.py)) and Campaign 17 ([`scripts/run-sokk02-chernoff-wcmp.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-chernoff-wcmp.sh)):

```sh
# 1. Lean 4 + Mathlib4 proofs & Rust/Python unit tests:
nix build .#checks.x86_64-linux.lean-proofs
nix develop -c cargo test -p chernoff-mm -p spraypoint-core
nix develop -c python3 -m unittest analysis/test_chernoff_mm.py

# 2. Section 6 WCMP recovery & three-regime subsumption sweep (~2 s):
nix develop -c python3 analysis/verify_wcmp_subsumption.py

# 3. Sections 2, 3, 4 & 5 offline benchmarks and Part 5 frozen network panel:
nix develop -c python3 analysis/chernoff_benchmarks.py --suite all
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python3 analysis/chernoff_part5_panel.py
nix develop -c python3 analysis/chernoff_damaged_clos_sim.py

# 4. Campaign 17 Linux 7.3.7 KVM RoCEv2 (756 cells on sokk-02):
./scripts/run-sokk02-chernoff-wcmp.sh
```

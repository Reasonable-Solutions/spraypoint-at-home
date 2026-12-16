# Part 5: The Flat-Optimum Trap — Why Min-Max LP Weights Maximize Variance (and How Coarsening Rescues Elephants)

*Part 5 of [SprayPoint at Home](./). Previous: [Part 4: Why More Paths Can Make Your Network 50% Worse](04-more-paths-higher-load.md). Next: [Part 6: When Lower Prediction Error Makes Worse Decisions](06-when-lower-error-lies.md).*

By [Part 4](04-more-paths-higher-load.md), SprayPoint looked uncompetitive on dense matrices like `all-pairs`: it burned ~60% more hop capacity than `SPF-ECMP` and lost peak utilization by 27–54%.

That comparison confounded two distinct things: **path-set quality** and **weight allocation**. Under uniform spray weights, a 1-hop direct neighbor and a 3-hop detour receive equal `1 : 1` weight. Uniform weights losing on `all-pairs` does not imply that the permitted SprayPoint DAG lacks a good weight assignment.

Separating those two effects produced an eight-study sequence (`allocation-bound-v1` through `allocation-iterated-v1`) spanning dual-certified LPs, Clarabel convex QPs, 192 integer multicommodity-flow MILPs, a preregistered refutation of single-pass risk-set gating, and an iterated risk-set refinement.

---

## 1. Path Set vs. Weights (`allocation-bound-v1`)

In [`allocation-bound-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-bound-v1/README.md), we took the 64 frozen cases of our four-fixture panel (`grid16`, `irregular16`, `bridge32`, and degree-6 `regular16`) and measured four quantities per case:

- **$P$ (Physical fractional optimum):** Minimum peak directional utilization over all physical directed edges in the graph.
- **$A$ (Permitted-FIB fractional optimum):** Minimum peak directional utilization using only transitions present in the `(router, Spray|Pointing, destination)` FIB state machine. Because future permitted hops depend only on `(router, context, destination)`, one conserved commodity per destination is exact without enumerating paths.
- **$E$ (Calculated expected peak):** Maximum expected edge utilization under the FIB’s installed equal weights.
- **$R$ (Realized mean peak):** Empirical mean of $\max_e L_e$ across 512 deterministic flow-hash seeds.

The total gap relative to the physical network factors into three ratios:

$$\frac{R}{P} \;=\; \underbrace{\left(\frac{A}{P}\right)}_{\substack{\text{path-set}\\\text{restriction}}} \;\times\; \underbrace{\left(\frac{E}{A}\right)}_{\substack{\text{weight}\\\text{allocation}}} \;\times\; \underbrace{\left(\frac{R}{E}\right)}_{\substack{\text{finite-flow}\\\text{realization}}}.$$

We solved all 40 unique LPs with HiGHS dual simplex (`SciPy 1.18.0`) and checked primal conservation, dual stationarity, complementary slackness, and zero duality gap (worst normalized residual: `2.22e-16`). On the degree-6 `regular16` witness (4 equal flows/pair):

| Demand | Strategy | $A/P$ (path set) | $E/A$ (weights) | $R/E$ (realization) | $R/P$ (total) |
| --- | --- | ---: | ---: | ---: | ---: |
| **All-pairs** | SprayPoint $h=2$ | **`1.000`** | `2.022` | `1.363` | `2.756` |
| **All-pairs** | `SPF-ECMP` | `1.581` | `1.204` | `1.139` | `2.167` |
| **Permutation** | SprayPoint $h=2$ | **`1.111`** | `1.709` | `2.001` | `3.799` |
| **Permutation** | `SPF-ECMP` | `5.000` | `1.000` | `1.001` | `5.005` |

On `all-pairs`, SprayPoint $h = 2$ achieves $A/P = 1.000$: its permitted FIB paths match the unrestricted physical graph optimum (`0.633×` of ECMP’s shortest-path bound), and do so in 7 of the 8 panel cases (vs. 4/8 for `SPF-ECMP`). On permutation, shortest-path restriction alone costs `SPF-ECMP` `5.0×` the physical optimum versus `1.111×` for SprayPoint.

SprayPoint was not losing `all-pairs` because its two-context DAG excluded good paths. It lost because uniform weights yielded $E/A = 2.022$, twice the peak load its own FIB paths could carry.

---

## 2. Installing LP and QP Weights (`allocation-weights-v1`)

We next installed the optimal LP split ratios as integer nexthop weights (`total = 65,536` per group via largest-remainder rounding, minimum weight `1`, splitting shared groups where `Spray` and `Pointing` differed—isolating high-precision weights in simulation before [Part 9](09-killing-the-hop-tax.md) quantizes into Linux `NHA_GROUP`’s 1-byte `1..=255` budget) and re-ran the same 512 hash seeds ([`allocation-weights-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-v1/README.md)):

- $E / A$ dropped to `1.000` everywhere (worst quantization residual `1.6e-4`).
- Mean hop count fell in `28/32` SprayPoint cases (`2.63 → 1.78` hops on `regular16` all-pairs) as the LP pruned unproductive detours.
- Realized mean peak $R$ improved in `30/32` cases (up to `-47%`).

At the same time, the finite-flow realization ratio $R/E$ worsened in `19/32` cases. On degree-6 permutation, $R/E$ rose from `2.001 → 2.850` on equal flows and from `2.703 → 4.106` on an 80% elephant. Raising flow count to 16 flows/pair ([`allocation-weights-count-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-count-v1/README.md)) reduced equal-flow variance under both weightings without shrinking the LP’s relative $R/E$ penalty, and barely moved the elephant case (`4.106 → 4.040`).

Two geometric fixes failed to move the needle:
1. **Hop-minimal tie-breaking ([`allocation-weights-slack-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-slack-v1/README.md)):** Solving 96 stage-2 LPs minimizing total hop work subject to $z \le (1 + s) z^*$ for $s \in \{0, 2\%, 5\%, 10\%\}$ shaved `1.6%` off $R/P$ at zero slack (`1.474 → 1.451`), while positive slack cost more in $E$ than it saved in $R/E$.
2. **Plateau-shrinking convex QPs ([`allocation-weights-quadratic-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-quadratic-v1/README.md)):** Minimizing $\sum_e (z_e / z^*)^2 + \alpha \cdot \text{hops}$ across 96 QPs in `Clarabel 0.11.1` (KKT residuals $\le 2.2 \times 10^{-8}$) cut the count of near-peak edges within 5% of $z^*$ from `22.8` to `9.0`, and left $R/P$ unchanged (`1.454` vs. `1.451`).

Across all four convex expected-load optimizers on the 24 non-bridge SprayPoint cases (4 equal flows/pair), normalized realization excess $(R - E)/P$ barely moved: `0.52` (min-max LP), `0.49` (hop-minimal LP), `0.49` (plateau QP, slack 0), and `0.47` (plateau QP, slack 5%).

---

## 3. Discreteness vs. Random Placement (`unsplittable-oracle-v1`)

To check whether four discrete flows per pair simply cannot pack onto the permitted paths without a ~50% overshoot, [`unsplittable-oracle-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/unsplittable-oracle-v1/README.md) enumerated every permitted path per case (`16` to `8,012` paths, zero truncation) and solved 192 integer multicommodity-flow MILPs in HiGHS for the optimal single-path assignment $D$:

- **Equal flows:** $D / A$ is `1.055–1.057` at 4 flows/pair and `1.022` at 16 flows/pair, and the best single seed among 512 random hash draws reached `1.065×`. Discrete packing was not the bottleneck; random hash placement ($R / D = 1.26\text{–}1.28\times$ under LP weights) was.
- **80% elephants:** The integer floor itself rises ($D / A = 1.22\text{–}1.26$ panel-wide, `3.60×` on degree-6 permutation) because an indivisible elephant cannot split across parallel links.

---

## 4. The $q(1 - q)$ Variance Trap (`allocation-variance-v1`)

Because the 1-bit `Spray -> Pointing` transition and strict `Pointing` rank guarantee that each walk traverses any directed edge $e$ at most once ($N_{fe} \in \{0, 1\}$), edge $e$’s load variance under independent flow hashes is exact:

$$\text{Var}_e \;=\; \sum_f \left(\frac{d_f}{C_e}\right)^2 q_{fe}(1 - q_{fe}).$$

Bernoulli variance vanishes at $q \in \{0, 1\}$ and peaks at $q = 1/2$. Min-max LPs and sum-of-squares QPs lower expected peak load by splitting flows evenly across parallel branches (`50/50`, `33/33/33`), parking hundreds of split groups near the interior maximum of $q(1 - q)$. No convex function of expected edge loads $U_e$ penalizes this, because $\sum q(1 - q)$ is concave in the split probabilities.

In [`allocation-variance-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-variance-v1/README.md) (`983,040` realizations, `224` restricted LPs), we pruned outgoing split shares below $\tau \in \{0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50\}$ (always retaining each group’s largest branch and keeping a `1/65536` floor weight so FIB reachability stayed unchanged), then re-solved the min-max LP on the surviving support (`resolve-τ`):

| Installed weighting (non-bridge stratum) | $E/A$ | $R/E$ (4 IDs) | $(R-E)/P$ (Equal, 4 IDs) | $(R-E)/P$ (Elephant, 16 IDs) | Combined $R/P$ (4 IDs) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Calculated (equal weights) | — | — | `0.430` | `0.820` | `2.1322` |
| Min-max LP control ($\tau = 0$) | `1.0000` | `1.4258` | `0.521` | `0.800` | `1.5572` |
| **`resolve`, $\tau = 0.10$** | `1.0312` | `1.3533` | `0.463` | `0.703` | **`1.5241`** (`16/24` win) |
| `resolve`, $\tau = 0.20$ | `1.0801` | `1.2990` | `0.440` | `0.642` | `1.5323` (`14/24` win) |
| `resolve`, $\tau = 0.30$ | `1.3075` | `1.0926` | `0.182` | `0.234` | `1.5601` (`11/24` win) |
| `resolve`, $\tau = 0.40\text{–}0.50$ | `1.4728` | **`1.0001`** | **`0.000`** | **`0.000`** | `1.6087` (`7/24` win) |

Three conclusions follow from the sweep:
1. **Realization excess drops continuously to zero:** By $\tau = 0.40$, $(R - E)/P$ falls from `0.521` (equal) and `0.800` (elephant) to `0.000`.
2. **Coarsening rescues elephants where finer flow counts could not:** At 16 equal flows/pair, averaging has already reduced $\sum d_f^2$ (`1.2970` control vs. `1.3012` at $\tau = 0.10$). On 80%-elephant `regular16` all-pairs cases, coarsening cut realized peak load by `16.7–18.4%` (`1.9997 → 1.6312`).
3. **Analytic moment selection picks $\tau$ without simulation:** Minimizing $\max_e (\mu_e + k \sigma_e)$ from analytic moments alone scored `1.5086` under leave-one-case-out cross-validation (`-3.1%` vs. flat LP, with `22/24` folds picking $k = 1.5$), transferred $k = 1.5$ to 16 flows (`82%` of oracle gain), and brought `bridge32` to `R/P = 1.0000`.

---

## 5. Single-Pass Refutation and Iterated Risk-Set Coarsening

Coarsening every router uniformly pays expected-load cost even on underloaded links. We preregistered a selective alternative in [`allocation-selective-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-selective-v1/README.md) (`2,304` LPs, `2,424,832` realizations): coarsen only states feeding near-peak "risk edges."

Single-pass selective gating failed at both 4 IDs (`1.5257` vs. uniform `1.5241`) and 16 IDs (`1.4355` vs. `1.4353`). When Pass 1 coarsens states feeding the initial bottleneck and re-solves the LP, concentrated flow shifts onto other edges and creates a new peak outside Pass 1’s risk set.

Recomputing the risk set after each pass while monotonically shrinking support up to 6 passes ([`allocation-iterated-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-iterated-v1/README.md), `4,608` LPs, `3,211,264` realizations) fixed that migration:

- **4 flows/pair:** All `12/12` gating chains beat their own Pass 1. The best fixed chain (`mean-005-20-p6`) reached `1.5076` (hitting $R/E = 1.240$ at $E/A = 1.113$, whereas uniform coarsening required $E/A = 1.308$), and $\mu_e + k\sigma_e$ selection scored **`1.5007` LOOCV** (`18/24` wins, `-3.63%` vs. flat LP; `1.5005` using transferred $k = 1.5$). ([Part 16](16-chernoff-mm-oblivious-dispatch.md) later replaces this discrete threshold grid with zero-hyperparameter `Chernoff-MM`, dropping the same 24-case panel further to `1.4542`.)
- **16 flows/pair:** Under our preregistered transfer rule, $k = 1.5$ scored `1.4177` against uniform’s `1.4152`—recorded as a refutation (post-hoc refitting to $k = 2.0$ would have scored `1.4103`).

Alongside weight optimization, we ran seven holdout studies fitting statistical predictors for win/loss parity (`ratio < 1.0`) and `p95` tail utilization. Cutting regression error by 14% dropped win/loss accuracy on bridged graphs from 100% to 33%, and cutting Wasserstein-1 CDF error by 41% bought zero `p95` pinball-loss gain. [Part 6](06-when-lower-error-lies.md) examines both failure modes.

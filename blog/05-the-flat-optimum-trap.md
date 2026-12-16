# Part 5: The Flat-Optimum Trap — Why Min-Max LP Weights Maximize Variance (and How Coarsening Rescues Elephants)

*Part 5 of [SprayPoint at Home](./). Previous: [Part 4: Why More Paths Can Make Your Network 50% Worse](04-more-paths-higher-load.md). Next: [Part 6: When Lower Prediction Error Makes Worse Decisions](06-when-lower-error-lies.md).*

By [Part 4](04-more-paths-higher-load.md), it was tempting to write off SprayPoint on dense traffic matrices like all-pairs: it burned ~60% more hop-capacity work than `SPF-ECMP` and lost peak utilization by 27–54%.

Before closing the book, though, I wanted to separate **path-set quality** from **weight-allocation quality**. When a SprayPoint router sprays uniformly across all $d$ fabric ports, a 1-hop neighbor and a 3-hop detour get identical `1:1` weights. Just because *uniform weights* lose on all-pairs doesn’t mean the *permitted SprayPoint DAG* lacks good allocations!

Dissecting that question turned into an eight-study chain (`allocation-bound-v1` through `allocation-iterated-v1`)—complete with dual-certified LPs, Clarabel convex QPs, 192 integer multicommodity-flow MILPs, a clean hypothesis refutation, and an iterative fix that reversed the refutation.

---

## Step 1: Separating the path set from the weights (`allocation-bound-v1`)

In [`allocation-bound-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-bound-v1/README.md), I took the 64 frozen cases from our 4-fixture deep panel (`grid16`, `irregular16`, `bridge32`, and `regular16` degree-6) and defined four quantities for every case:

- **$P$ (Physical fractional optimum):** Minimum peak directional utilization achievable over *all* physical directed edges in the graph.
- **$A$ (Permitted-FIB fractional optimum):** Minimum peak directional utilization achievable using *only* positive-weight transitions in the actual installed `(router, Spray|Pointing, destination)` FIB state machine. (Because remaining permitted hops depend only on `(router, context, destination)`, one compact flow commodity per destination is exact—no path enumeration or truncation required!)
- **$E$ (Calculated expected peak):** Maximum expected edge utilization under the FIB’s installed equal weights.
- **$R$ (Realized mean peak):** Empirical mean of $\max_e L_e$ across 512 deterministic flow-hash draws.

Every total gap against the physical network now factors cleanly into three ratios:

$$\frac{R}{P} \;=\; \underbrace{\left(\frac{A}{P}\right)}_{\substack{\text{path-set}\\\text{restriction}}} \;\times\; \underbrace{\left(\frac{E}{A}\right)}_{\substack{\text{ideal weight}\\\text{allocation}}} \;\times\; \underbrace{\left(\frac{R}{E}\right)}_{\substack{\text{finite-flow}\\\text{realization}}}.$$

We solved all 40 unique LPs with HiGHS dual simplex (`SciPy 1.18.0`) and independently verified primal conservation, dual stationarity, complementary slackness, and zero duality gap (worst normalized residual across all 40 certificates: **`2.22e-16`**).

Look at what came back on the `regular16` degree-6 witness (4 equal flows/pair):

| Demand | Strategy | $A/P$ (path set) | $E/A$ (weights) | $R/E$ (realization) | $R/P$ (total) |
| --- | --- | ---: | ---: | ---: | ---: |
| **All-pairs** | SprayPoint $h=2$ | **`1.000`** | `2.022` | `1.363` | `2.756` |
| **All-pairs** | `SPF-ECMP` | `1.581` | `1.204` | `1.139` | `2.167` |
| **Permutation** | SprayPoint $h=2$ | **`1.111`** | `1.709` | `2.001` | `3.799` |
| **Permutation** | `SPF-ECMP` | `5.000` | `1.000` | `1.001` | `5.005` |

Read that first row twice:

**On all-pairs, SprayPoint $h=2$’s permitted path set achieves $A/P = 1.000$—matching the unrestricted physical graph optimum (`0.633×` of ECMP’s shortest-path bound)!** Across all eight graph/matrix combinations on the panel, $h=2$ matched the unrestricted physical optimum in **7 out of 8 cases** (vs. 4/8 for `SPF-ECMP`). And on permutation, `SPF-ECMP`’s shortest-path restriction alone cost **5.0×** the physical optimum, versus `1.111×` for SprayPoint!

SprayPoint wasn’t losing all-pairs because its two-context DAG banned good paths. It was losing because uniform weights gave $E/A = 2.022$—double the peak load its own FIB paths could support.

---

## Step 2: Installing LP & QP weights—and hitting an invisible wall

Naturally, the next move was to **install those optimal LP split ratios as integer nexthop weights** (`total = 65,536` per group via largest-remainder rounding, minimum weight `1`, splitting shared groups where `Spray` and `Pointing` wanted different ratios—isolating ideal continuous weight precision in simulation before [Part 9](09-killing-the-hop-tax.md) quantizes into Linux `NHA_GROUP`’s 1-byte `1..=255` hardware budget) and run the exact same 512 hash draws through the simulator ([`allocation-weights-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-v1/README.md)).

The good news:
- **$E / A$ dropped to `1.000` everywhere** (worst quantization error `1.6e-4`).
- **Mean hop count dropped automatically** in 28/32 SprayPoint cases (from `2.63 → 1.78` hops on `regular16` all-pairs—the LP stopped spraying traffic onto useless detours!).
- **Realized mean peak $R$ dropped in 30/32 cases** (by up to 47%).

**The surprise:** Even as total $R/P$ improved, **the finite-flow realization factor $R/E$ got *sharply worse* in 19/32 cases!** On the degree-6 permutation witness, $R/E$ jumped from `2.001 → 2.850` on equal flows and from **`2.703 → 4.106`** on an 80% elephant! Going to 16 flows/pair ([`allocation-weights-count-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-count-v1/README.md)) shrank equal-flow noise proportionally under both weightings, left the installed $R/E$ penalty intact, and barely moved elephant flows at all (`4.106 → 4.040`).

Why did LP weights inflate $R/E$? My first two hypotheses were geometric:
1. *Maybe HiGHS picked a degenerate LP vertex with unnecessarily long paths?* In [`allocation-weights-slack-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-slack-v1/README.md), I solved 96 stage-2 LPs minimizing total hop-work subject to $z \le (1 + s) z^*$ for $s \in \{0, 2\%, 5\%, 10\%\}$. Zero-slack hop minimization shaved `1.6%` off $R/P$ (`1.474 → 1.451`), and every positive slack cost more in $E$ than it gained in $R/E$.
2. *Maybe min-max LPs create a wide "plateau" of 23 tied edges, so taking the maximum over 23 noisy edges inflates the peak?* In [`allocation-weights-quadratic-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-weights-quadratic-v1/README.md), I added `Clarabel 0.11.1` and solved 96 convex QPs minimizing plateau energy $\sum_e (z_e / z^*)^2 + \alpha \cdot \text{hops}$ (KKT residuals $\le 2.2 \times 10^{-8}$). The QP knocked out **one-third to two-thirds** of near-maximum edges (`22.8 → 15.1 → 9.0` edges within 5% of peak)—**and $R/P$ didn’t budge (`1.454` vs. `1.451`)!**

Look at the absolute realization excess $(R - E)/P$ across all four expected-load optimizers on the 24 non-bridge SprayPoint cases (4 equal flows/pair):

- Min-max LP vertex: **`0.52`**
- Hop-minimal LP (slack 0): **`0.49`**
- Plateau-energy QP (slack 0): **`0.49`**
- Plateau-energy QP (slack 5%): **`0.47`**

Four convex objectives—and $(R - E)/P$ was practically an invariant!

---

## Step 3: Is it discreteness or placement? (`unsplittable-oracle-v1`)

Before blaming randomness, I had to check whether four discrete flows simply *can’t* pack cleanly onto the permitted paths without overshooting the fractional LP by ~50%.

In [`unsplittable-oracle-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/unsplittable-oracle-v1/README.md), we enumerated every complete permitted path per case (16 to 8,012 paths, zero truncation) and solved **192 integer multicommodity-flow MILPs** in HiGHS to find $D$, the best deterministic single-path assignment per flow:

- For **equal flows**, $D / A$ is only **`1.055–1.057`** at 4 flows/pair and **`1.022`** at 16 flows/pair! Even better, the single luckiest draw out of 512 random hash seeds landed within **6%** of the integer oracle (`1.065×`). Discreteness wasn’t the problem—random hash placement ($R / D = 1.26\text{–}1.28\times$ under LP weights, `1.73×` under calculated weights) was!
- For **80% elephants**, the discrete floor itself jumped ($D / A = 1.22\text{–}1.26$ panel-wide, and **`3.60×`** on degree-6 permutation), because an indivisible giant flow cannot split across branches.

---

## Step 4: The $q(1 - q)$ revelation (`allocation-variance-v1`)

Why did every convex LP and QP leave $(R - E)/P$ stuck around `0.52` on equal flows and `0.82` on elephants?

Write down the exact load variance on directed edge $e$ when each flow $f$ of demand $d_f$ takes an independent walk traversing $e$ with probability $q_{fe}$ (note that the 1-bit `Spray -> Pointing` transition plus strict `Pointing` rank guarantees every walk visits any directed edge *at most once*, $N_{fe} \in \{0, 1\}$, so the Bernoulli variance formula below is exact without multi-visit covariance corrections):

$$\text{Var}_e \;=\; \sum_f \left(\frac{d_f}{C_e}\right)^2 q_{fe}(1 - q_{fe}).$$

Look at $q(1 - q)$. **Bernoulli variance is zero at $q \in \{0, 1\}$ and reaches its global maximum at $q = 1/2$!**

A min-max LP—or a sum-of-squares QP—lowers expected peak load precisely by *splitting flow across parallel branches* (`50/50`, `33/33/33`), parking ~350 split groups **right near the variance-maximizing interior of the allocation polytope**! No objective written purely in terms of expected edge loads $U_e$ can shrink $(R - E)/P$, because $(R - E)/P$ is driven by $\sum q(1-q)$, which is *concave* (combinatorial/sparse) in the split ratios.

In [`allocation-variance-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-variance-v1/README.md), I tested that mechanism directly across **983,040 realizations** and **224 restricted LP solves**: drop any outgoing split share below $\tau \in \{0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50\}$ (always retaining the largest branch so every destination stays reachable, and keeping minimum integer weight `1/65536` so zero nexthops are removed from the FIB), then re-solve the min-max LP on the surviving support (`resolve-τ`):

| Installed weighting (non-bridge stratum) | $E/A$ | $R/E$ (4 IDs) | $(R-E)/P$ (Equal, 4 IDs) | $(R-E)/P$ (Elephant, 16 IDs) | Combined $R/P$ (4 IDs) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Calculated (equal weights) | — | — | `0.430` | `0.820` | `2.1322` |
| Min-max LP control ($\tau = 0$) | `1.0000` | `1.4258` | `0.521` | `0.800` | `1.5572` |
| **`resolve`, $\tau = 0.10$** | `1.0312` | `1.3533` | `0.463` | `0.703` | **`1.5241`** (`16/24` win) |
| `resolve`, $\tau = 0.20$ | `1.0801` | `1.2990` | `0.440` | `0.642` | `1.5323` (`14/24` win) |
| `resolve`, $\tau = 0.30$ | `1.3075` | `1.0926` | `0.182` | `0.234` | `1.5601` (`11/24` win) |
| `resolve`, $\tau = 0.40\text{–}0.50$ | `1.4728` | **`1.0001`** | **`0.000`** | **`0.000`** | `1.6087` (`7/24` win) |

Look at what happened:
1. **The "invariant" excess dropped all the way from `0.521` (and `0.819`!) to `0.000`!** Placement excess wasn’t an immutable law of hashing—it was controlled directly by split-ratio coarseness.
2. **Coarsening specifically rescues elephant flows—the exact regime where finer flows failed!** At 16 equal flows/pair, flow granularity has already shrunk $\sum d_f^2$, so coarsening adds nothing (`1.2970` control vs. `1.3012` at $\tau=0.10$). On 80%-elephant cases, where 16 flows couldn’t budge the giant flow, coarsening slashed `regular16` all-pairs elephant peaks by **16.7–18.4%** (`1.9997 → 1.6312`)!
3. **An *a priori* analytic rule picks $\tau$ without running traffic:** Selecting $\arg\min_w \max_e (\mu_e + k \sigma_e)$ from the analytic moment header alone achieved **`1.5086` under leave-one-case-out cross-validation** (`-3.1%` vs. flat LP, with 22/24 folds picking $k = 1.5$), transferred $k = 1.5$ to 16 flows without refitting (`82%` of oracle gain), and drove `bridge32` to **`R/P = 1.0000`** at zero expected-load cost!

---

## Step 5: A clean refutation—and why iterating reversed it

Looking at the table above, a tempting improvement jumped off the page: *why apply $\tau$ uniformly across the whole network and pay expected-load cost on quiet links? Only coarsen states feeding near-peak "risk edges"!*

I preregistered that exact hypothesis in [`allocation-selective-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-selective-v1/README.md) across 2,304 restricted LPs and 2,424,832 realizations—**and refuted it flatly.**

Single-pass selective gating never beat uniform `resolve-10` at either 4 IDs (`1.5257` vs. `1.5241`) or 16 IDs (`1.4355` vs. `1.4353`). Excluding ~65% of edges saved only **2.3–7.2%** of the expected-load penalty, because states that don’t feed near-peak edges carry almost no expected-load penalty *and* almost no peak-variance benefit when coarsened!

Then I realized why a *single* pass got stuck. When Pass 1 coarsens states feeding the original peak and re-solves the LP, **concentrated flow shifts onto different links and creates a *new* peak outside Pass 1’s risk set!** A one-shot gate keeps squeezing the old peak while leaving the new peak noisy.

In [`allocation-iterated-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-iterated-v1/README.md) (4,608 LPs, **3,211,264 realizations**), we recomputed the risk set after each pass while monotonically shrinking support up to 6 passes:

- **At 4 flows/pair, iterating reversed the refutation completely:** **12 out of 12** gating chains beat their own Pass 1, the best fixed chain (`mean-005-20-p6`) reached **`1.5076`** (beating uniform `1.5241` while hitting $R/E = 1.240$ at only $E/A = 1.113$, versus uniform needing $E/A = 1.308$ to get there!), and `mean + k·sd` selection achieved **`1.5007` leave-one-case-out** (`18/24` cases improved, `-3.63%` below flat min-max; `1.5005` using transferred $k = 1.5$ with zero refitting).
- **At 16 flows/pair, our preregistered transfer protocol said "no win":** Transferred $k = 1.5$ scored `1.4177` versus uniform’s `1.4152`. Refitting $k = 2.0$ on that stratum would have scored `1.4103` and looked like a win—so per protocol, we recorded `1.4103` as an unvalidated post-hoc number and reported 16 IDs as **refuted**.

---

## Speaking of metrics that look good until you hold them out…

The variance arc worked because we were optimizing the *actual FIB weights* on a physical state graph. Alongside it, I spent five studies trying a much more standard data-science move: **fitting statistical models to predict when SprayPoint beats ECMP and what its p95 tail utilization will be.**

Those holdouts uncovered two subtle traps—where models with *14% lower prediction error* made *dramatically worse routing decisions*, and *41% better full-distribution error* bought *zero tail accuracy*.

That cautionary tale is **[Part 6: When Lower Prediction Error Makes Worse Decisions](06-when-lower-error-lies.md)**.

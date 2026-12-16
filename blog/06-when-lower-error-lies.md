# Part 6: When Lower Prediction Error Makes Worse Decisions — Parity Traps and Tail Calibration Holdouts

*Part 6 of [SprayPoint at Home](./). Previous: [Part 5: The Flat-Optimum Trap](05-the-flat-optimum-trap.md). Next: [Part 7: Changing Engines in Mid-Air](07-changing-engines-in-mid-air.md).*

Suppose you are running a network controller on a flat fabric. You know from [Part 4](04-more-paths-higher-load.md) that SprayPoint beats `SPF-ECMP` on sparse, splittable workloads and loses on dense or elephant-heavy ones. You don’t want to simulate 2,000 flow-hash realizations every time traffic shifts—you just want a fast analytical formula that answers two questions:

1. **The Decision Question:** *Will SprayPoint have lower peak utilization than `SPF-ECMP` on this demand matrix?* (Predict whether `ratio < 1.0`.)
2. **The Tail Question:** *How bad will the 95th-percentile peak utilization be across hash seeds?* (Predict a calibrated p95 threshold.)

Across seven preregistered holdout studies (`demand-cross-v1` through `training-uncertainty-v1`), I tried increasingly sophisticated statistical and probabilistic predictors for both questions—freezing every feature list, regularization constant, and prediction file *before* generating evaluation samples, and never reusing an inspected test split.

Those holdouts taught me two lessons that rarely make it into ML-for-systems papers because people usually report one metric and stop:

1. **Cutting regression error by 14% made win/loss routing decisions *worse*—collapsing accuracy on bottlenecked graphs from 100% down to 33%.**
2. **Cutting full-distribution Wasserstein distance by 41% produced *zero* improvement in p95 tail loss.**

Here is exactly how both traps work.

---

## Trap 1: Better log-error, worse win/loss decisions

Why do we need a statistical correction at all if we already have the exact expected edge-load profile $E$ from [Part 4](04-more-paths-higher-load.md)?

Because $E = \max_e \mathbb{E}[L_e]$ is the **maximum of expectations**, whereas real networks experience $R = \mathbb{E}[\max_e L_e]$, the **expectation of the maximum**. Because SprayPoint spreads traffic over more random choices than `SPF-ECMP`, finite flows inflate $R_{\text{SP}}$ more than $R_{\text{ECMP}}$. Thus the raw expected ratio $E_{\text{SP}} / E_{\text{ECMP}}$ systematically *over-predicts* SprayPoint wins when flows are coarse or heavy.

Even global effective flow count $F_{\text{eff}} = (\sum d_f)^2 / \sum d_f^2$ isn’t enough by itself: in [`demand-cross-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/demand-cross-v1/README.md), two held-out demand placements on the exact same 16-router grid had identical `F_eff = 73.934` and identical 256 flow paths, yet relocating which pairs carried the heavy traffic flipped the measured SprayPoint/ECMP ratio from **`0.646` to `1.241`** (`pair-placement-witness.json`).

So I ran three successive feature-engineering campaigns on our 8-fixture transfer panel (`grid`, `Clos`, `bridged-regular`, `connected-random`), generating **fresh, disjoint training and test demand-assignment seeds** for each campaign so we never tuned against old test errors:

1. **[`demand-cross-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/demand-cross-v1/README.md)** (train seeds `2001–2003`, test `9001–9003`): Fit ridge-stabilized linear corrections for $y = \ln(R/E)$ using global inverse-root effective flow count $1/\sqrt{F_{\text{eff}}}$ and global peak-to-mean concentrations $\ln K_{\text{SP}}, \ln K_{\text{ECMP}}$.
2. **[`edge-local-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/edge-local-v1/README.md)** (fresh train `3001–3003`, test `10001–10003`): Added exact per-edge expected contribution Herfindahl concentration $\text{root\_HHI}_e = \sqrt{\sum_f u_{fe}^2} / U_e$ at each strategy’s expected peak link.
3. **[`routing-variance-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/routing-variance-v1/README.md)** (fresh train `4001–4003`, test `11001–11003`): Replaced deterministic contribution HHI with exact **routing-choice traversal variance** $V_e = \sum_f (d_f/C_e)^2 (\mathbb{E}[N_{fe}^2] - \mathbb{E}[N_{fe}]^2)$ via the memoized DAG recursion $\mathbb{E}[(1+N)^2] = 1 + 2\mathbb{E}[N] + \mathbb{E}[N^2]$, plus a marginal near-peak competition index $\sum_{e \neq \text{peak}} V_e / (V_e + \text{gap}_e^2)$.

Look at what happened across those campaigns when comparing `SprayPoint h=2` against `SPF-ECMP` out of sample:

| Study & fresh test split | Predictor | Mean `\|ln(R / R_hat)\|` (lower = better) | Win/Tie/Loss Agreement | `bridge32` Win/Loss Agreement |
| --- | --- | ---: | ---: | ---: |
| **`demand-cross-v1`** | Unadjusted expected ratio ($y=0$) | `0.1239` | **`77.9%`** | **`100.0%`** |
| *(seeds `9001–9003`)* | `1/sqrt(F_eff)` + concentration | **`0.1071`** (`-13.5%`) | `66.7%` (`-11.2 pp`) | `41.7%` |
| **`edge-local-v1`** | Unadjusted expected ratio ($y=0$) | `0.1371` | `86.25%` | **`100.0%`** |
| *(seeds `10001–10003`)* | Global + edge-local `root_HHI` | **`0.1175`** (`-14.3%`) | `84.58%` | `75.0%` |
| **`routing-variance-v1`** | Unadjusted expected ratio ($y=0$) | `0.1427` | `69.17%` | `91.67%` |
| *(seeds `11001–11003`)* | Simple global `1/sqrt(F_eff)` | **`0.1221`** (`-14.4%`) | **`82.50%`** | **`100.0%`** |
| *(seeds `11001–11003`)* | Variance + competition | `0.1246` | `70.00%` | **`33.33%`** |
| *(seeds `11001–11003`)* | All 9 features combined | `0.1256` | `70.00%` | ~`33–42%` |

Look at those numbers:
- In `demand-cross-v1` and `edge-local-v1`, adding features cut average numeric error by **13.5–14.3%**, while **destroying win/loss classification accuracy**—especially on `bridge32`, where accuracy plunged from **100% down to 41.7% (and 33.3% under variance + competition)!**
- In `routing-variance-v1`, the fanciest second-moment variance + competition models lost on *both* metrics to the humble 1-parameter `1/sqrt(F_eff)` baseline!

### Why did lower error produce worse decisions?

Two concrete mechanisms caused the wreck—and one of them is now a permanent Rust unit test in [`routing-variance-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/routing-variance-v1/README.md):

1. **Surrogate-loss mismatch: squared error pulls outliers at the expense of the `1.000` decision boundary.** On regular or grid graphs with elephant flows, SprayPoint’s realized peak can sit $+100\%$ above expectation ($\ln(R/E) \approx +0.7$), whereas on `bridge32` the single bottleneck bridge fixes the peak near parity ($R_{\text{SP}}/R_{\text{ECMP}} \approx 1.028$, with almost zero realization gap). Fitting ridge/squared regression error on $\ln(R/E)$ rather than a classification margin around `ratio = 1.000` minimizes residuals on the $+0.7$ outliers by learning a positive upward shift or steep slope—which nudges near-parity cases (`0.98` or `1.02`) right across `1.000`, flipping every close call!
2. **Marginal variance cannot see topological dominance.** Consider a 1-flow diamond (`50/50` split across two branches of capacity 1,000, demand 4) **followed in series by a single common egress link**. The common link has deterministic utilization `0.004` and variance `0`. The two diamond branches each have expected utilization `0.002` and positive variance $4 \times 10^{-6}$, yielding a positive marginal `competition` score of **`2.0`**—even though *neither branch can ever carry more load than the common link downstream*, so the network’s peak utilization is deterministically `0.004` on 100% of draws!

Marginal per-edge moments fundamentally cannot tell whether two noisy links fluctuate *together* or *against* a deterministic bottleneck.

---

## First check: is the flow hash broken? (`realization-gap-v1`)

Before building full joint-distribution predictors, [`realization-gap-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/realization-gap-v1/README.md) tested a simpler suspicion across **65,536 realizations**: *maybe our `+100%` to `+170%` expected-to-realized peak gap on degree-6 permutation traffic is just a quirk of SplitMix64 flow hashing?*

To check, I added a second walker mode to `spraypoint-experiments realization`: alongside the deterministic flow hash, an **ideal independent whole-path sampler** draws fresh unbiased rejection-sampled tickets at every hop via domain-separated `BLAKE3("spraypoint-independent-choice-v1", master, replicate, src, dst, flow, router, context, counter)`.

On the 16-router degree-6 witness (`h=2`, permutation, 4 flows/pair):

| Within-pair sizes | Actual hash mean peak / $E$ | Ideal `BLAKE3` sampler mean peak / $E$ | Runs where true max misses top-2 `95%` expected edges! |
| --- | ---: | ---: | ---: |
| **4 equal flows** | `2.0007×` | `2.0057×` | **`75.78%`** |
| **One 80% elephant** | `2.7034×` | `2.7332×` | **`78.71%`** |

Across all 48 nonzero-variance cases on the panel, empirical summed variance matched analytic ideal variance to a median ratio of **`0.9976`**, and normalized Wasserstein-1 distance between hash and ideal-sampler peaks had a median of **`0.00635`**.

The hash wasn’t broken at all. And look at that right-hand column: **nearly four times out of five, the realized bottleneck link wasn’t even among the top two edges within 95% of the expected peak!** Dozens of moderately loaded, high-variance links were entering the lottery and winning the maximum.

---

## Trap 2: 41% better full CDF, 0% better p95 (`joint-maximum-v1` → `maximum-holdout-v1` → `training-uncertainty-v1`)

If dozens of edges compete for the maximum, how much does **edge-to-edge correlation** (from multi-hop paths sharing flows) matter when predicting the p95 tail?

We tested this in three disciplined stages:

1. **In-sample exact ablation ([`joint-maximum-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/joint-maximum-v1/README.md)):** Using exact `Fraction` arithmetic on the 65,536 archived load vectors, we compared the empirical joint maximum CDF $F_{\text{joint}}(t) = \frac{1}{N}\sum_s \mathbf{1}[\max_e L_{s,e} \le t]$ against the exact product of empirical marginals $F_{\text{product}}(t) = \prod_e F_e(t)$. On `regular16` permutation, stripping edge dependence barely changed the mean maximum (`+0.80%` equal, `+0.88%` elephant—marginal noise + max-taking already explained almost the whole `2.70×` gap!), whereas on `grid16` elephant permutation stripping dependence inflated the mean maximum by **`+8.13%`** (`KS = 0.1581`).
2. **Cryptographically frozen out-of-sample holdout ([`maximum-holdout-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/maximum-holdout-v1/README.md), 286,720 realizations):** On four held-out graphs (`grid20`, two fresh degree-6 graphs `regular-a`/`regular-b`, and `Clos`, whose 8 `Unsupported` SprayPoint cases remained explicitly recorded), we drew **1,024 reference training samples**, froze both predictors’ CDFs and quantile thresholds into a SHA-256 manifest (`prediction-freeze.json`), and *only then* unlocked evaluation across **2,048 actual-hash** and **2,048 fresh reference** draws:

| Metric across 24 supported held-out SprayPoint cases (vs. actual hash) | Joint whole-path predictor | Marginal-product predictor |
| --- | ---: | ---: |
| **Mean normalized Wasserstein-1 CDF distance** | **`0.01168`** *(wins 16/24, `-41%`)* | `0.01970` |
| **Mean absolute p90 exceedance error** | `0.698 pp` | **`0.541 pp`** |
| **Mean normalized p95 pinball loss** | `0.030336` | **`0.030323`** *(dead tie!)* |
| **Mean absolute p95 exceedance error** | `0.688 pp` | **`0.582 pp`** |

Preserving true multi-hop edge dependence cut full-distribution Wasserstein distance by **41%**—and bought **zero** p95 quantile advantage! Because flow demands are discrete integers, both predictors landed on the **exact same p95 support atom in 15 out of 24 cases** (and 24/24 cases at p99).

3. **Separating finite training noise from structural bias ([`training-uncertainty-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/training-uncertainty-v1/README.md), 245,760 realizations):** Was 1,024 training draws just too noisy to resolve p95? We took six diagnostic fixtures, generated **8 disjoint 4,096-draw training batches** (scoring nested `256`, `1,024`, and `4,096` prefixes) crossed against **4 disjoint 1,024-draw evaluation batches**, and decomposed signed tail-error MSE via the exact finite-panel ANOVA identity:
   $$\text{MSE}(Y) = \mu^2 + \overline{A_b^2}_{\text{train}} + \overline{B_k^2}_{\text{eval}} + \overline{I_{bk}^2}_{\text{interaction}}.$$
   Scaling training from `256 → 4,096` draws slashed training-axis p95 SD nearly fivefold (`1.430 pp → 0.304 pp`, dropping below the 1,024-draw evaluation bank’s own `0.383 pp` sampling spread), proved `grid20`’s W1 gap was genuine structural dependence bias (`0.00555` joint vs. `0.096` product at 4,096 draws), nudged p95 exceedance error marginally into joint’s favor (`0.480 pp` vs. `0.515 pp`)—and **still left p95 pinball loss tied to the fifth decimal place (`0.027062` vs. `0.027061`)!**

---

## What those holdouts saved me from

Had I only reported `Mean |ln(R / R_hat)|` in `edge-local-v1` or `Mean Wasserstein-1` in `maximum-holdout-v1`, both studies would have looked like clean, publishable 14% and 41% wins. Checking the actual operational decision rule (`sign(R - 1)` and `p95 pinball loss`) on untouched splits stopped me from building a controller around an illusion.

Meanwhile, running millions of realizations across 950 graph shapes in `regime-v1` created a very concrete systems problem on my laptop: **the campaign was going to take days**, and changing a single line of frozen campaign code mid-run would void its provenance hashes.

How we hot-swapped the running campaign onto a flat-array CPU engine, raced it against a custom `BLAKE3` OpenCL kernel on an Intel Arc 140T iGPU, cut parameter selection from 122 minutes to 171 seconds via `systemd` timers, and rescued Day-14 verification from `"10" < "2"` is **[Part 7: Changing Engines in Mid-Air](07-changing-engines-in-mid-air.md)**.

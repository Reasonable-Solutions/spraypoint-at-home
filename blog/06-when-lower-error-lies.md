# Part 6: When Lower Prediction Error Makes Worse Decisions — Parity Traps and Tail Calibration Holdouts

*Part 6 of [SprayPoint at Home](./). Previous: [Part 5: The Flat-Optimum Trap](05-the-flat-optimum-trap.md). Next: [Part 7: Changing Engines in Mid-Air](07-changing-engines-in-mid-air.md).*

Suppose a controller on a flat fabric needs to answer two operational questions without running 2,000 flow-hash simulations on every traffic update:

1. **Decision (`ratio < 1.0`):** Will SprayPoint have lower peak utilization than `SPF-ECMP` on this demand matrix?
2. **Tail (`p95`):** What will the 95th-percentile peak utilization be across hash seeds?

Across seven preregistered holdout studies (`demand-cross-v1` through `training-uncertainty-v1`), we froze every feature list, regularization constant, and prediction manifest before generating evaluation samples, and never reused an inspected test split. Two evaluation traps appeared:

1. Cutting held-out log-ratio error by `14%` degraded win/loss decisions, dropping accuracy on bridged bottlenecks from `100%` to `33.3%`.
2. Cutting full-distribution Wasserstein-1 distance by `41%` produced zero improvement in `p95` pinball loss.

---

## 1. Trap 1: Lower Log-Error, Worse Win/Loss Decisions

Exact expected edge load $E = \max_e \mathbb{E}[L_e]$ is the maximum of expectations, whereas networks experience $R = \mathbb{E}[\max_e L_e]$, the expectation of the maximum. Because SprayPoint spreads traffic across more random choices than `SPF-ECMP`, finite flows inflate $R_{\text{SP}}$ faster than $R_{\text{ECMP}}$, so $E_{\text{SP}} / E_{\text{ECMP}}$ over-predicts SprayPoint wins when flows are coarse.

Global effective flow count $F_{\text{eff}} = (\sum d_f)^2 / \sum d_f^2$ alone does not resolve placement sensitivity: in [`demand-cross-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/demand-cross-v1/README.md), two demand placements on the same 16-router grid shared identical `F_eff = 73.934` and identical 256 flow paths, yet moving which pairs carried the heavy flows flipped the measured SprayPoint/ECMP ratio from `0.646` to `1.241` (`pair-placement-witness.json`).

We ran three feature-engineering studies on our 8-fixture transfer panel (`grid`, `Clos`, `bridged-regular`, `connected-random`) using fresh, disjoint training and test demand seeds for each study:

1. **[`demand-cross-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/demand-cross-v1/README.md)** (train `2001–2003`, test `9001–9003`): Ridge-stabilized linear models for $y = \ln(R/E)$ using $1/\sqrt{F_{\text{eff}}}$ and global peak-to-mean concentrations $\ln K_{\text{SP}}, \ln K_{\text{ECMP}}$.
2. **[`edge-local-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/edge-local-v1/README.md)** (train `3001–3003`, test `10001–10003`): Added per-edge expected contribution Herfindahl concentration $\text{root\_HHI}_e = \sqrt{\sum_f u_{fe}^2} / U_e$ at each strategy’s expected bottleneck link.
3. **[`routing-variance-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/routing-variance-v1/README.md)** (train `4001–4003`, test `11001–11003`): Added exact routing-choice traversal variance $V_e = \sum_f (d_f/C_e)^2 (\mathbb{E}[N_{fe}^2] - \mathbb{E}[N_{fe}]^2)$ via memoized DAG recursion plus a marginal near-peak competition index $\sum_{e \neq \text{peak}} V_e / (V_e + \text{gap}_e^2)$.

Out-of-sample comparison of `SprayPoint h=2` against `SPF-ECMP`:

| Study & fresh test split | Predictor | Mean `\|ln(R / R_hat)\|` (lower = better) | Win/Tie/Loss Agreement | `bridge32` Win/Loss Agreement |
| --- | --- | ---: | ---: | ---: |
| **`demand-cross-v1`** | Unadjusted expected ratio ($y=0$) | `0.1239` | **`77.9%`** | **`100.0%`** |
| *(seeds `9001–9003`)* | `1/sqrt(F_eff)` + concentration | **`0.1071`** (`-13.5%`) | `66.7%` (`-11.2 pp`) | `41.7%` |
| **`edge-local-v1`** | Unadjusted expected ratio ($y=0$) | `0.1371` | `86.25%` | **`100.0%`** |
| *(seeds `10001–10003`)* | Global + edge-local `root_HHI` | **`0.1175`** (`-14.3%`) | `84.58%` | `75.0%` |
| **`routing-variance-v1`** | Unadjusted expected ratio ($y=0$) | `0.1427` | `69.17%` | `91.67%` |
| *(seeds `11001–11003`)* | Simple global `1/sqrt(F_eff)` | **`0.1221`** (`-14.4%`) | **`82.50%`** | **`100.0%`** |
| *(seeds `11001–11003`)* | Variance + competition | `0.1246` | `70.00%` | `33.33%` |
| *(seeds `11001–11003`)* | All 9 features combined | `0.1256` | `70.00%` | ~`33–42%` |

In `demand-cross-v1` and `edge-local-v1`, richer features reduced mean log error by `13.5–14.3%` while dropping `bridge32` decision accuracy from `100%` to `41.7%` (`33.3%` under variance + competition). In `routing-variance-v1`, the 9-feature variance model lost on both metrics to the one-feature `1/sqrt(F_eff)` baseline.

Two mechanisms caused the divergence:

1. **Surrogate-loss mismatch around `1.000`:** On regular or grid graphs with elephants, realized peak sits up to `+100%` above expectation ($\ln(R/E) \approx +0.7$), whereas on `bridge32` the single cut bridge pins the ratio near parity ($R_{\text{SP}}/R_{\text{ECMP}} \approx 1.028$) with near-zero realization gap. Fitting squared/ridge regression error on $\ln(R/E)$ rather than a classification margin around `ratio = 1.000` reduces residuals on the `+0.7` outliers via an upward intercept/slope shift that pushes near-parity cases (`0.98` or `1.02`) across `1.000`.
2. **Marginal moments miss topological dominance:** Consider a 1-flow diamond (`50/50` split across two capacity-1,000 branches, demand `4`) in series with a single egress link (preserved as a unit test in [`routing-variance-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/routing-variance-v1/README.md)). The common egress link has deterministic utilization `0.004` and variance `0`. Each diamond branch has mean `0.002` and variance $4 \times 10^{-6}$, giving a marginal competition score of `2.0`, even though neither branch can ever exceed the downstream link and true peak utilization is deterministically `0.004` on every draw. Marginal edge variances cannot distinguish independent competing links from sub-links dominated in series.

---

## 2. Checking the Flow Hash Against an Ideal Sampler (`realization-gap-v1`)

Before testing joint-distribution models, [`realization-gap-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/realization-gap-v1/README.md) (`65,536` realizations) checked whether the `2.0×–2.7×` realization gap on degree-6 permutation was an artifact of SplitMix64 hashing. We added an independent whole-path sampler to `spraypoint-experiments realization`, drawing unbiased rejection-sampled tickets per hop from `BLAKE3("spraypoint-independent-choice-v1", master, replicate, src, dst, flow, router, context, counter)`.

On the 16-router degree-6 witness (`h=2`, permutation, 4 flows/pair):

| Within-pair sizes | SplitMix64 hash mean peak / $E$ | Ideal `BLAKE3` sampler mean peak / $E$ | Draws where true max misses top-2 `95%` expected edges |
| --- | ---: | ---: | ---: |
| **4 equal flows** | `2.0007×` | `2.0057×` | **`75.78%`** |
| **One 80% elephant** | `2.7034×` | `2.7332×` | **`78.71%`** |

Across all 48 nonzero-variance panel cases, empirical summed variance matched analytic ideal variance to a median ratio of `0.9976` (median normalized Wasserstein-1 distance `0.00635`). SplitMix64 behaved indistinguishably from independent randomness, and on nearly four out of five draws the realized bottleneck was not even among the top two edges within 95% of the expected peak.

---

## 3. Trap 2: 41% Lower Wasserstein Distance, Zero `p95` Gain

With dozens of edges competing for the maximum, we measured how much multi-hop edge correlation matters for `p95` tail prediction across three stages:

1. **Exact in-sample ablation ([`joint-maximum-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/joint-maximum-v1/README.md)):** Using exact `Fraction` arithmetic over the `65,536` archived load vectors, we compared the empirical joint maximum CDF $F_{\text{joint}}(t) = \frac{1}{N}\sum_s \mathbf{1}[\max_e L_{s,e} \le t]$ against the marginal-product CDF $F_{\text{product}}(t) = \prod_e F_e(t)$. Stripping edge dependence barely shifted `regular16` permutation (`+0.80%` equal, `+0.88%` elephant) while inflating `grid16` elephant permutation by `+8.13%` (`KS = 0.1581`).
2. **Frozen out-of-sample holdout ([`maximum-holdout-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/maximum-holdout-v1/README.md), `286,720` realizations):** Across four held-out graphs (`grid20`, two fresh degree-6 graphs `regular-a`/`regular-b`, and `Clos`, whose 8 `Unsupported` SprayPoint cases were retained explicitly), we drew `1,024` reference training samples, froze both predictors’ CDFs and quantiles in a SHA-256 manifest (`prediction-freeze.json`), and evaluated on `2,048` actual-hash and `2,048` fresh reference draws:

| Metric across 24 supported held-out SprayPoint cases (vs. actual hash) | Joint whole-path predictor | Marginal-product predictor |
| --- | ---: | ---: |
| **Mean normalized Wasserstein-1 CDF distance** | **`0.01168`** *(wins 16/24, `-41%`)* | `0.01970` |
| **Mean absolute p90 exceedance error** | `0.698 pp` | **`0.541 pp`** |
| **Mean normalized p95 pinball loss** | `0.030336` | **`0.030323`** |
| **Mean absolute p95 exceedance error** | `0.688 pp` | **`0.582 pp`** |

Modeling multi-hop correlation cut full-distribution Wasserstein-1 error by `41%` and improved `p95` pinball loss by `0.0%`: because flow demands are discrete integers, both predictors selected the exact same `p95` support atom in `15/24` cases (`24/24` at `p99`).

3. **Training-noise vs. bias decomposition ([`training-uncertainty-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/training-uncertainty-v1/README.md), `245,760` realizations):** Crossing 8 disjoint `4,096`-draw training batches (scored at `256`, `1,024`, and `4,096` prefixes) against 4 disjoint `1,024`-draw evaluation batches decomposed signed tail-error MSE via the exact finite-panel ANOVA identity:

   $$\text{MSE}(Y) = \mu^2 + \overline{A_b^2}_{\text{train}} + \overline{B_k^2}_{\text{eval}} + \overline{I_{bk}^2}_{\text{interaction}}.$$

   Growing training size from `256 → 4,096` cut training-axis `p95` SD nearly fivefold (`1.430 → 0.304 pp`), confirmed `grid20`’s Wasserstein gap as structural dependence bias (`0.00555` joint vs. `0.096` product), and left `p95` pinball loss tied to five decimal places (`0.027062` vs. `0.027061`).

Reporting only `Mean |ln(R / R_hat)|` or `Wasserstein-1` would have presented two clean `14%` and `41%` improvements that failed on the actual operational decision thresholds.

Meanwhile, running the 950-shape `regime-v1` campaign created an immediate systems bottleneck: finishing all realizations and parameter selections on a single laptop was projected to take two weeks under frozen provenance checks. [Part 7](07-changing-engines-in-mid-air.md) covers how we hot-swapped the live campaign across an OpenCL iGPU kernel, a flat-array CPU interpreter, and an indexed SQLite WAL selector without breaking byte-level provenance.

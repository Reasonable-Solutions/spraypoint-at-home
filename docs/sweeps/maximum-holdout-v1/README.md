# Held-out maximum prediction and tail checks

## Protocol and scope

This follows the [empirical dependence diagnostic](../joint-maximum-v1/README.md).
The previous study used the same vectors to estimate marginal and joint CDFs.
Here, predictions are frozen before evaluation simulations start.

The predeclared panel has 64 cases:

- Two 16-router degree-6 regular graphs, generator seeds 610001/610002.
- A 4×5 grid (20 routers), and a 12-leaf/4-spine Clos (16 routers).
- SprayPoint p=2, h=1/h=2, ℓ=1, bounded-small-v1; SPF-ECMP and SPF-single.
- All-pairs/permutation traffic, equal/80%-elephant within-pair flow sizes,
  four flow IDs per pair, with the existing skewed pair-demand treatment.

Routing seed 620001, matrix seed 630001, pair-assignment seed 640001 and size seed
650001 are fixed. Every router has a host, including Clos spines. Capacities are
uniform and full-duplex; the traffic adapter normalizes total offered demand to
router count. This is not a model of server-only Clos traffic.

All four graphs are checked non-isomorphic to the preceding diagnostic's four
fixtures and to each other. This is **graph-instance transfer relative to that
diagnostic**, not a wholly untouched topology-family population. Clos was absent
from the joint diagnostic but has appeared elsewhere in this project's research;
grid also changes size. No fitted parameter, replacement graph, retry seed, or
outcome-dependent case selection is used.

## Prediction/evaluation separation

For each supported configuration:

1. Generate **1,024 independent whole-path reference draws**, master seed 730001,
   replicate IDs 7000000–7001023. The existing Rust FIB interpreter owns all choices.
2. Construct both predictors from those same reference draws: the empirical joint
   maximum CDF, and the product of empirical per-edge CDFs. Compute the quantile
   thresholds from training data alone.
3. Finish every case's prediction, then write a checksum manifest covering the
   plan, training observations and predictions. Evaluation rejects mutations to
   that frozen state.
4. Only then generate **2,048 actual-hash draws**, seeds 8000000–8002047, and
   **2,048 fresh reference draws**, same master but replicate IDs 7100000–7102047.

The reference sampler makes independent flow/path choices, **not independent
edge loads**. The product predictor removes edge dependence and can describe
physically impossible load vectors. It remains an analytical predictor, not a
routing or traffic-allocation policy. Both predictors require reference simulation
on the new graph; neither predicts from graph scores alone.

The maximum budget was 65,536 training and 262,144 evaluation realizations.
Unsupported constructions retain their errors without evaluation or replacement.
Unexpected SPF failure, missing/dropped traffic, graph/FIB/demand disagreement, or
invalid sample schedules fail the campaign rather than being excluded.

## Scores and uncertainty

The primary quantiles are **p90 and p95**. P99 is exploratory: 1,024 training draws
provide only about ten observations in a continuous 1% tail. This experiment is
not sufficient to establish extreme-tail reliability.

- Mean maximum prediction error, Wasserstein-1 CDF distance, and Kolmogorov CDF
  distance. The former two are normalized by E, the analytic maximum expected
  edge load; KS is in probability units.
- At each model's frozen quantile threshold t, report its predicted strict tail
  probability and the evaluation fraction `max_load > t`. Compare those two
  probabilities, not blindly `observed_tail` against `1-q`: discrete atoms matter.
- Quantile error against the evaluation sample quantile, and proper pinball loss
  at q. For observation y, loss is `q*(y-t)` if y≥t and `(1-q)*(t-y)` otherwise;
  average and divide by E. Comparing losses uses the same evaluation observations
  and target q even when model thresholds differ.
- A 95% exact binomial interval for each evaluation tail fraction, using the
  pinned [SciPy implementation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.binomtest.html).
  These intervals are conditional on the frozen threshold, treating the
  pseudorandom draws as independent. They are not simultaneous across cases or
  quantiles and do **not** include training-CDF uncertainty. No interval-inclusion
  count is promoted to a statistical proof of calibration.

There is one training batch per case. Its sampling error remains part of the
prediction error; no bootstrap or repeated-training estimate is claimed. Cases
share graph, demand, routing and seed structure: 64 case rows are not 64 independent
topologies, and tail-score rows are not independent scientific replications.

## Results

Completed with **56 supported cases and 8 retained unsupported cases**:
57,344 training plus 229,376 evaluation realizations, **286,720 total**, below the
predeclared maximum. All supported flows delivered.

### Construction support is a separate result

Both requested SprayPoint settings on Clos reject construction at destination 0:
`outer ring has no inner-ring target`. The eight unsupported traffic rows repeat
**two construction configurations**, not eight independent construction failures.
SPF works on Clos. No replacement seed, alternative parameter or easier fixture
was substituted. Consequently, this run provides no SprayPoint tail-calibration
evidence on Clos; it does not establish impossibility for every Clos configuration.

### Whole-distribution prediction improves; p95 does not improve with it

These are unweighted case averages over the **24 supported SprayPoint cases on
three graphs**, evaluated against actual hashing. Distances/losses are normalized
by E; tail errors are absolute probability differences expressed in percentage
points. Lower is better.

| Metric | Joint reference predictor | Marginal-product predictor |
| --- | ---: | ---: |
| Mean normalized Wasserstein-1 | 0.01168 | 0.01970 |
| Mean absolute p90 exceedance error | 0.698 pp | 0.541 pp |
| Mean normalized p90 pinball loss | 0.04994 | 0.05011 |
| Mean absolute p95 exceedance error | 0.688 pp | 0.582 pp |
| Mean normalized p95 pinball loss | 0.030336 | 0.030323 |

The joint predictor has lower W1 in **16/24** cases and about **41% lower mean
W1**, but the product predictor has lower average tail-probability error.
P95 pinball losses are nearly identical; this is not a convincing universal
quantile winner. Both predictors choose identical p95 thresholds in **15/24**
cases, illustrating how discrete support can make quantile and CDF comparisons
tell different stories.

Fresh reference evaluation gives the same broad result: mean normalized W1
**0.00999 versus 0.01874**, but mean p95 tail error **0.690 versus 0.581 percentage
points**, joint versus product. This is not a distinction observed only under
the actual hash.

The full-distribution advantage is not uniform across new graphs:

| SprayPoint actual-hash cases | Mean joint W1 | Mean product W1 |
| --- | ---: | ---: |
| Grid20 (8 cases) | 0.00743 | 0.02648 |
| Regular-a (8 cases) | 0.01272 | 0.02035 |
| Regular-b (8 cases) | 0.01488 | 0.01228 |

Thus the old grid dependence observation has a counterpart on this new grid,
but even the two new degree-6 graphs do not rank the predictors identically.
Three supported graphs do not establish a population-wide ranking.

### Baselines, tails and limits

Across all **16 ECMP cases on four graphs**, actual-hash mean W1 is **0.00628
versus 0.02852**, joint versus product. Its p95 pinball losses are again nearly
identical (**0.016171 versus 0.016169**). All 16 SPF-single cases are deterministic
negative controls: both models have zero prediction error here. They are not
included in the SprayPoint averages above.

As a concrete imperfect tail prediction, grid20/h=1/permutation/equal has a frozen
joint p95 tail probability **4.883%**, but **132/2048 = 6.445%** of hash evaluations
exceed its threshold. The conditional evaluation interval is **[5.420%, 7.597%]**.
This is an observed case, not a preselected significance test. Its interval
does not account for estimating the threshold and CDF from only 1,024 training
draws, or for examining many cases.

P99 thresholds coincide between models in all 24 supported SprayPoint cases,
so their p99 pinball losses coincide too. This is not proof of extreme-tail
calibration: both inherit the same sparse training support.

**Inference:** preserving joint dependence improves much of the complete CDF on
this panel, but that does not automatically improve p90/p95 tail probabilities
or quantiles. Finite training error, discrete thresholds and model dependence
error have not yet been separated by replicated training batches. Do not call
either predictor reliably calibrated on the strength of this run.

### Verification and next step

The focused Nix check passed. Archive verification reconstructed predictions,
scores and the report byte-for-byte for all 64 cases, validated original load
conservation and seed schedules, and checked the pre-evaluation prediction
manifest. No network simulations were rerun for archive verification; no VM
suite ran.

The next bounded question is **training-sample uncertainty**: predeclare
independent repeated training/evaluation batches and a small sample-size
comparison with both predictors unchanged. Treat the now-inspected graphs as
diagnostic fixtures, not another untouched graph holdout. Do this before claiming
tail calibration or expanding to a large topology campaign.

## Reproducibility and artifacts

`selection.json` fixes the experiment before graph construction. `plan.json`
records concrete request/graph hashes, original-fixture novelty checks, source
and executable identity, statistics-library version, and JJ revision. No Rust
algorithm or dataplane code changes in this study.

`graphs/` and `requests/` reproduce the physical graph and exact Case inputs.
`training/` stores reference vectors; `predictions/` stores the frozen CDFs and
thresholds. `prediction-freeze.json` ties them to the plan. `evaluation/` splits
each mode into two 1,024-sample shards. Repeated headers must be identical to the
training header, including graph/FIB/demand identities. `scores/` and `report.json`
retain supported and unsupported cases. `verification.json` covers numerical
artifacts; README is outside that manifest. Compression uses timestamp zero.

The checker recalculates predictions only from training vectors, recalculates
scores only from frozen predictions and evaluation vectors, and requires
byte-identical serialized predictions, scores and report. It does not rerun traffic.
Run at the recorded source/pinned environment; source drift is rejected.

```sh
# Focused hermetic unit check.
nix build .#checks.x86_64-linux.maximum-calibration --no-link

# Replay analysis from archived data, without network simulations.
nix develop -c python analysis/maximum_holdout.py check docs/sweeps/maximum-holdout-v1

# Deliberate fresh campaign only: this performs new simulator realizations.
nix develop -c python analysis/maximum_holdout.py plan target/maximum-holdout-replay-v1
nix develop -c python analysis/maximum_holdout.py training target/maximum-holdout-replay-v1
nix develop -c python analysis/maximum_holdout.py evaluation target/maximum-holdout-replay-v1
```

Six focused tests cover disjoint seed schedules, frozen-manifest mutation,
unsupported-construction retention, prediction immutability, evaluation outside
training support, discrete atoms, pinball loss, confidence-interval boundaries,
ordering/replay and invalid input. No VM, Linux or VPP suite is needed for this
pure prediction/evaluation boundary.

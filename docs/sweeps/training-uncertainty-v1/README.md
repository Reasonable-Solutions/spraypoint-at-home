# Repeated training batches for maximum prediction

## Why this experiment

The [held-out prediction study](../maximum-holdout-v1/README.md) found that joint
prediction improved full-CDF distance without clearly improving p95. One training
batch could not separate model behavior from training-sample variation. This
study holds both predictors and all physical/routing/traffic inputs fixed while
crossing repeated training and evaluation batches.

These are **selected, already-inspected diagnostic fixtures**, not new held-out
graphs or a population estimate. The selection intentionally includes an earlier
tail discrepancy and contrasting regular-graph cases. It does not retrospectively
turn the preceding study into a training set for a fitted correction.

## Frozen panel and budget

Six exact Case inputs are reused from the preceding archive:

- Grid20, SprayPoint h=1, permutation/equal (prior tail discrepancy).
- Grid20, SprayPoint h=2, all-pairs/equal.
- Regular-a, SprayPoint h=2, permutation/elephant.
- Regular-b, SprayPoint h=2, all-pairs/equal.
- Grid20, SPF-ECMP and SPF-single, permutation/equal controls.

SprayPoint remains p=2, ℓ=1, bounded-small-v1. Routing seed, flow identities,
demand scale and skew, topology and FIB are unchanged. Every newly produced
header must equal the original fixture's header. Known unsupported Clos cases
remain recorded in the originating study; this experiment specifically studies
prediction uncertainty on supported fixtures and does not replace those failures.

For each case, collect **eight disjoint training batches of 4,096 reference
draws**. Prefixes of 256, 1,024 and 4,096 form a paired training-size comparison;
the sizes within one batch are not independent samples. Both predictors receive
the same prefix. All 144 prediction pairs are frozen and checksummed before any
evaluation starts.

Then collect **four disjoint 1,024-draw evaluation batches per mode**, actual hash
and independent whole-path reference. Each prediction is evaluated against every
batch in each mode: 8×4 crossed comparisons per size/case/mode. The shared
evaluation draws avoid conflating a different evaluation sample with each new
training fit. They are independent of training, not independent across every
reported score row.

The budget is **196,608 training + 49,152 evaluation = 245,760 realizations**.
There are 144 prediction pairs and 1,152 crossed score pairs, not 1,152 independent
training/evaluation experiments. No new routing method or simulator semantics
are implemented.

Training batch b uses replicate IDs `9100000 + 10000*b` through the next 4,095 IDs;
reference evaluation uses `9300000 + 10000*k` through the next 1,023 IDs. Both use
reference master 940001. Hash evaluation uses seeds `9200000 + 10000*k` through
the next 1,023 IDs. All ranges are explicit, nonoverlapping and distinct from
previous study ranges. Cases share random-number schedules and are not treated
as independent graph replicates.

## Scores and crossed variation

The existing predictors and scoring code are reused unchanged. Report normalized
Wasserstein-1, p90/p95 quantile loss and signed/absolute tail-probability errors.
P99 remains exploratory. Tail error uses strict exceedance at each frozen
prediction threshold and its predicted probability; discrete atoms mean that
probability need not be exactly `1-q`.

For signed tail-error matrix `Y[b,k]`, let μ be its grand mean, A[b] its row
mean minus μ, and B[k] its column mean minus μ. Define the interaction residual
`I[b,k] = Y[b,k] - μ - A[b] - B[k]`. Equal-weight, population-denominator variances
then satisfy:

```text
variance(Y) = mean_b A[b]² + mean_k B[k]² + mean_bk I[b,k]²
MSE(Y)      = μ² + variance(Y)
```

These are **descriptive finite-panel quantities**, with the identity checked
numerically. They are not unbiased estimates of latent random-effect variance
components, confidence bounds, or proof that all remaining error is intrinsic
model bias. In particular, the mean signed error is reported separately; a small
training-axis variance does not imply a good predictor if its error stays biased.
Thresholds and predicted tail probabilities for all eight training batches are
retained, along with row/column average errors.

The existing per-tail 95% binomial intervals remain conditional on the frozen
threshold and the independent-draw interpretation. They do not include training
uncertainty or multiplicity. This study directly measures variation across eight
training batches, without treating that small number as an extreme-tail guarantee.

## Results

Completed the declared **245,760 realizations**, with no fixture changes,
batch expansion or predictor refit. All flows delivered. All 144 prediction pairs
and 1,152 crossed score pairs replayed byte-for-byte from archived observations.

### Larger training batches reduce variability

The following are unweighted averages over the **four selected SprayPoint
fixtures**, evaluated against actual hashing. Tail errors and standard deviations
are in percentage points. Training-axis SD is the square root of the descriptive
training-axis variance for each fixture, then averaged; it is not a confidence
interval or standard error of a population estimate.

| Training draws | Joint training-axis p95 SD | Product training-axis p95 SD | Joint p95 absolute tail error | Product p95 absolute tail error |
| --- | ---: | ---: | ---: | ---: |
| 256 | 1.430 pp | 1.318 pp | 1.447 pp | 1.252 pp |
| 1,024 | 0.555 pp | 0.538 pp | 0.649 pp | 0.636 pp |
| 4,096 | 0.304 pp | 0.335 pp | 0.480 pp | 0.515 pp |

Within this panel, the small product advantage in p95 absolute tail error at
256/1,024 draws changes sign at 4,096. The difference remains small; this does not
establish a universal sample-size threshold or winner. The previous study had
24 supported SprayPoint cases, not these four selected cases, so these averages
must not be compared as if the populations were identical.

At 4,096 draws the actual-hash average evaluation-axis p95 SD is **0.383 pp**
for joint and **0.386 pp** for product, comparable to or larger than the
training-axis spread. That limits how much this finite evaluation panel can
resolve. Mean signed error and interaction remain separate from those spreads.

Fresh reference evaluation tells a similar story: mean p95 absolute error falls
from **1.497 to 0.602 pp** for joint and **1.259 to 0.635 pp** for product between
256 and 4,096 draws. This training-size effect is not seen only under actual hashing.

### More training does not erase every model discrepancy

Mean normalized W1 over the same four actual-hash fixtures is:

| Training draws | Joint | Product |
| --- | ---: | ---: |
| 256 | 0.01634 | 0.03575 |
| 1,024 | 0.00959 | 0.03216 |
| 4,096 | 0.00785 | 0.03117 |

The strongest persistent example is **grid20/h=1/permutation/equal**. Product W1
stays around **0.096–0.097** as training grows; joint W1 falls **0.01334 → 0.00555**.
At 4,096 draws, fresh-reference W1 is **0.00462 versus 0.09315**, joint versus
product. Additional training did not remove the product-law discrepancy on this
fixture. This is evidence of a dependence-model limitation, not simply too few
training draws; it is not a universal statement about grids.

The regular-a elephant case is a useful counterweight: at 4,096 draws, product
still has lower actual-hash W1 (**0.01426 versus 0.01699**). Preserve per-case
results rather than reducing the experiment to a universal joint-model ranking.

### Quantile loss, probability error and full-CDF distance remain distinct

At 4,096 training draws, mean p95 normalized pinball loss is essentially tied:
**0.0270621 joint versus 0.0270607 product**. The full-CDF advantage does not imply
an equally large p95 decision advantage.

P90 has a clearer separation on these fixtures: actual-hash mean absolute tail
error at 4,096 is **0.804 pp joint versus 1.367 pp product**, with normalized
pinball loss **0.04851 versus 0.04972**. Thus even p90 and p95 should not be
interchanged when discussing “tail performance.”

P99 remains exploratory. At 256 draws, roughly three observations occupy a
continuous 1% training tail. Replication does not convert this sparse training
support into an extreme-tail reliability guarantee.

### Controls and unresolved limits

SPF-single is exactly deterministic here: all scores and crossed variances are
zero at every size.

The ECMP control's training spread decreases, but its mean p95 signed error
does not vanish. At 4,096 draws, joint mean signed error is **−0.998 pp** under
actual hash versus **−0.119 pp** under fresh reference; product is **−1.255 versus
−0.376 pp**. These use the same trained predictions and different evaluation
banks. They retain a useful hash/reference discrepancy, but do not by themselves
identify a hash defect or rule out finite evaluation-bank effects. Do not label
every residual “training noise” or every remaining mean error “intrinsic bias.”

**Conclusion:** training uncertainty materially affected this diagnostic, and
more training narrows it. Some full-distribution model differences persist;
p95 losses can still nearly tie. Neither predictor is certified calibrated,
and this experiment does not establish the graph-family generalization of either.

### Verification and next branch

The focused Nix check passed. Archive verification independently rebuilt every
prediction, score and summary, checked raw-vector schedules/conservation and
unchanged graph/FIB/demand headers, and verified the crossed variance identities.
Verification did not regenerate network traffic. No VM suite ran.

This completes the bounded repeated-training follow-up. The next distinct
research branch is **failure-state transfer**: apply the existing path-cost,
concentration and allocation-bound measurements before/after physical graph
failures, retaining unsupported constructions and physically disconnected cases.
Keep this predictor-uncertainty result and the ECMP discrepancy as recorded
limitations; no additional calibration campaign is scheduled here.

## Artifacts and reproduction

`plan.json` freezes selected cases, exact schedules, sizes, hypotheses and budget,
with source/executable hashes and JJ revision. `requests/` contains the original
Case inputs. `training/`, `hash/` and `independent/` retain raw vectors in
1,024-sample gzip shards. `predictions/` contains all frozen predictor CDFs and
thresholds; `prediction-freeze.json` guards the phase boundary. `scores/` retains
every crossed score, and `report.json` contains per-case/mode/size summaries.
`verification.json` covers numerical artifacts; README is outside the manifest.
Compression timestamps are zero.

Verification rebuilds predictions from training only, scores from frozen
predictions and evaluation only, and summaries from scores. It checks all bytes,
headers, schedules, load conservation and the crossed variance identities. It
does not regenerate simulator traffic. Use the recorded source/pinned environment;
implementation drift is rejected.

```sh
# Focused hermetic checks.
nix build .#checks.x86_64-linux.training-uncertainty --no-link

# Replay analysis from archived vectors without rerunning traffic.
nix develop -c python analysis/training_uncertainty.py check docs/sweeps/training-uncertainty-v1

# Deliberate fresh campaign only, into a new directory.
nix develop -c python analysis/training_uncertainty.py plan target/training-uncertainty-replay-v1
nix develop -c python analysis/training_uncertainty.py training target/training-uncertainty-replay-v1
nix develop -c python analysis/training_uncertainty.py evaluation target/training-uncertainty-replay-v1
```

Six focused tests cover isolated training/evaluation/interaction variation,
the variance identity, scaling/offset/permutation invariance, constant and invalid
matrices, disjoint batch ranges and nested prefixes, prefix-only prediction,
complete crossed indexing, missing/duplicate scores and deterministic summaries.
This boundary requires no VM, Linux or VPP tests.

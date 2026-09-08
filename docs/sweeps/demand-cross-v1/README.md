# Crossing pair-demand skew with flow-size skew

Completed 2026-09-08. Follow-up to the
[family/unequal-flow experiment](../weighted-transfer-v1/README.md).

## Findings

Demand placement matters even when the global concentration measures are
identical. A held-out 16-router grid witness has the same effective total flow
count, **73.934**, under two pair assignments, yet its measured SprayPoint/ECMP
peak ratio changes **0.646→1.241**. The graph, FIB and all 256 individual flow
paths are unchanged; only which endpoint pairs carry the demand changes.

The expected-load model distinguishes those cases: expected ratios are
**0.508 and 1.052**. Thus global effective flow count alone misses placement,
while the traffic-weighted edge-load ensemble captures an important part of it.
This witness does not hold the edge-load/concentration profile fixed.

A fitted correction helps numerical error modestly but hurts winner prediction.
For h=2 against ECMP on held-out assignments:

| Predictor | Mean absolute log error | Win/tie/loss agreement |
|---|---:|---:|
| Unadjusted expected ratio | 0.1239 | 77.9% |
| Fitted constant correction | 0.1329 | 77.5% |
| Effective-flow correction | 0.1092 | 76.7% |
| Effective flow + expected concentration | 0.1071 | 66.7% |

The last model reduces error about 13.5%, but loses 11.25 percentage points of
direction agreement. On the bridge control, agreement falls from 100% to 41.7%
and error increases from 0.0316 to 0.0580. Near parity, modest ratio corrections
can change the predicted winner. Better average numeric fit is not necessarily
a better decision rule, and extra predictors do not automatically improve both.

These are 240 supported held-out comparisons on five graphs, out of 384 requested
comparisons on eight graphs. They are repeated assignments/hashes on the same
graphs, not 240 independent graph samples. No confidence interval or general
population guarantee is claimed. All predeclared models are retained; the test
outcomes were not used to choose a model, features or regularization strength.

## The 2×2 demand experiment

At 16 flows per pair, h=2 versus ECMP, graph-balanced measured peak ratios are:

| Pair totals | All-pairs: equal flows | All-pairs: elephant flows | Permutation: equal flows | Permutation: elephant flows |
|---|---:|---:|---:|---:|
| Equal | 1.218 | 1.192 | 1.010 | 1.208 |
| Skewed, held-out assignments | 1.091 | 1.144 | 0.984 | 1.169 |

Ratios below one favor SprayPoint. Total offered demand remains n in every cell.
Skew can improve a *relative* ratio without reducing either strategy's absolute
peak; it moves demand, not just a scalar load multiplier. Source-router totals
are not held fixed when pair totals change. The four cells do not justify a
blanket statement that skew helps or hurts SprayPoint.

Means first average cases within each supported graph, then equally weight the
graphs. Skewed cells average only the three held-out assignments; uniform controls
are kept separate. This study uses fewer routing/matrix/hash seeds than its
predecessor, so its control averages should not be mistaken for a rerun of the
previous full cohort.

Construction support is unchanged: both Clos fixtures and the 16-router bridged
fixture remain unsupported for SprayPoint at these fixed parameters. Both
baselines support all eight graphs. The complete dataset has **3,584 rows**:
2,912 supported and 672 explicit unsupported outcomes. All supported rows deliver
all offered demand. Unsupported rows have no invented predictions or load values.

## Predeclared inputs and orthogonal factors

The eight physical graphs are exactly the prior family-transfer panel: grids,
Clos, bridged regular and irregular connected-random, n=16/32. No new graph was
selected or substituted based on results. Routing remains `bounded-small-v1`,
p=2, ℓ=1, h=1/2, with SPF-single and ECMP baselines. Routing seed is 42; both
all-pairs and permutation use matrix seed 909. Flow counts are 4/16, forwarding
hash seeds 271828/271829, and elephant-selection seed 12345.

For P directed endpoint pairs, let q=max(1,floor(P/5)). A deterministic ranking
using the recorded pair seed selects q heavy pairs. Their integer demand factor
is `4(P−q)`; every other pair's factor is q. Thus the selected pairs together
carry exactly 80% of demand, and the rest exactly 20%. The selected fraction is
only approximately 20% when P is not divisible by five. Total demand is normalized
exactly with the existing rational scale. Pair selection depends on pair seed
and endpoints, not routing, flow size, flow count or forwarding hash.

Within each pair, flows are either equal or one flow carries 80% and the rest
share 20%, using the existing independent size seed. Pair factors multiply every
flow in that pair equally, preserving its within-pair shares. Changing flow count
or size treatment preserves the pair-demand vector for a fixed pair assignment.
Changing pair assignment preserves the flow IDs and paths at a fixed count/hash.

The new optional `pair_seeds` request field adds skewed treatments; absent/empty
retains the old weighted schedule and byte format. Skewed observations identify
`pair_seed`; null/omitted means uniform pair totals. Enriched requests additionally
record inverse-Herfindahl effective pair and global flow counts:

```text
P_eff = (sum pair demand)^2 / sum(pair demand^2)
F_eff = (sum flow demand)^2 / sum(flow demand^2)
F_eff = P_eff × within-pair effective count   [for these shared within-pair profiles]
```

These are concentration measures, not independent samples or physical paths.
Neither sum captures where demand lands in the network. The complete edge-load
profile still comes from the existing declarative-FIB interpreter, never a new
routing algorithm.

## Calibration and held-out evaluation

[selection.json](selection.json) was written before the campaign, including all
predictors and fitting rules. Pair-assignment seeds 2001/2002/2003 are training;
9001/9002/9003 are test. Uniform-pair controls are excluded from both fitting and
held-out scoring. This holds out **demand assignments on known graphs/FIBs**,
not new graphs, families, traffic rules or hash seeds.

Let R be measured SprayPoint/baseline peak ratio and E the expected ratio. Fit
the correction y=ln(R/E), independently for each h/baseline combination:

- Expected: y=0, no fit.
- Intercept: training mean y.
- Effective: intercept plus 1/sqrt(F_eff).
- Effective/concentration: intercept plus 1/sqrt(F_eff), ln(K_spray), ln(K_baseline),
  where K is expected peak-to-mean utilization.

Predicted ratio is E×exp(predicted y). Features use training-only weighted means
and standard deviations. Fitting minimizes graph-balanced mean squared residual
plus 1e-6 times squared standardized slopes; the intercept is unpenalized.
Deterministic pivoted elimination solves the small normal equations. Stored
coefficients, centering and scaling allow every prediction to be reconstructed.

Evaluation uses natural-log absolute ratio error, `abs(ln(R/predicted R))`, and
win/tie/loss agreement with relative tie tolerance 1e-12 around one. Fitting
optimizes squared error, not either reported decision metric. Both metrics are
reported by family; conditional results must not conceal unsupported construction.
The expected model remains independent weighted next-hop choice, not an exact
expectation over deterministic hashes or an optimal allocation oracle.

## Witness and reproduction

[pair-placement-witness.json](pair-placement-witness.json) preserves both paired
observations and their original row indices. [Low-ratio Case](pair-low-case.json)
and [high-ratio Case](pair-high-case.json) replay directly. Selection is explicit:
largest held-out win-to-loss ratio span among 16-flow equal-size h=2/ECMP cases
varying only pair seed. This is an outcome-selected diagnostic, not a typical
or independently sampled example.

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/demand_cross.py plan target/new-demand-cross
nix develop -c python analysis/demand_cross.py run target/new-demand-cross
nix develop -c python analysis/demand_cross.py analyze target/new-demand-cross --result target/new-demand-cross/report.json
nix develop -c python analysis/check_demand_reference.py target/new-demand-cross
```

Planning uses the archived prior requests/panel, not a regenerated graph population.
Use fresh planning/report paths. Run resumes completed hash-verified checkpoints
only with matching source, binary and inputs; partial files are retained. Analysis
reads saved observations without simulating traffic. `weighted-case REQUEST INDEX`
reconstructs every Case, including its actual flows and rational demand scale.

## Artifacts and verification

All 3,584 original rows are archived as eight exact `observations/*.jsonl` shards.
[requests.json](requests.json), [panel.json](panel.json), and [plan.json](plan.json)
retain reconstruction inputs and provenance. [report.json](report.json) contains
fits, held-out scores and family/aggregate surfaces; its `graph_surface_shards`
links preserve per-graph surfaces separately. Four `predictions/*.jsonl` shards
retain every supported test prediction, features, targets and treatment identity.
Combining the shards reconstructs the complete local report/prediction output.
Local data and the byte-identical analysis replay are in `target/demand-cross-v1/`.

Five focused Rust tests pass, including 32 generated cases checking orthogonal
skew and exact shares, cached/full replay and effective-count factorization.
Three Python tests cover disjoint assignments, solver recovery and graph-balanced
training. Clippy with warnings denied and format/lint checks pass. Independent
Fraction enumeration checks eight skewed cases and 6,074 paths; maximum error is
2.85e-14. New 448-row and legacy 864-row shards replay byte-identically. Full
witness replay confirms identical calculations and all 256 flow paths. Evidence
and artifact hashes are in [verification.json](verification.json).

No VM tests, dependency changes, production routing changes or full prior campaign
reruns were required. Uniform-pair controls are part of this new bounded campaign;
the one legacy shard replay specifically checks backwards-compatible serialization.

## Interpretation and remaining question

Global effective count contributes some out-of-assignment predictive information,
but its combination with expected concentration is not a reliable win/loss rule.
Placement, family-specific constraints and near-parity decisions remain important.
The next useful candidate is **edge-local concentration of demand contributions**,
tested against these frozen held-out assignments with any new fitting/evaluation
split declared separately. These test seeds have now been inspected and should
not be reused as untouched validation for a newly tuned model.

Follow-up completed: [edge-local concentration](../edge-local-v1/README.md)
uses fresh training/test assignments. Local features give modest, configuration-
dependent improvements; the numeric-error versus winner-agreement tension remains.

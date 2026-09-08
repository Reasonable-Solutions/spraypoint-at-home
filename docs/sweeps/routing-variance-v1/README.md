# Routing-choice variance and competing expected peaks

Completed 2026-09-08. Follow-up to the
[edge-local contribution study](../edge-local-v1/README.md).

## Finding

Replacing contribution concentration with actual **ideal-model routing-choice
variance** does not produce a uniformly better predictor. Against ECMP at h=2,
variance plus competition is worse on both metrics than the simpler global
effective-flow-count correction. Against SPF-single at h=2, variance alone does
improve both metrics relative to the unadjusted expected-load ratio. Adding
competition improves numeric error there but loses winner agreement again.

All nine predeclared models, on the same fresh held-out assignments at h=2/ECMP:

| Correction to expected peak ratio | Mean absolute log error | Win/tie/loss agreement |
|---|---:|---:|
| None | 0.14265 | 69.17% |
| Constant | 0.14237 | 79.17% |
| Global effective-flow count | 0.12214 | 82.50% |
| Global count + expected concentration | 0.12516 | 72.50% |
| Edge-local contribution concentration | 0.12726 | 74.17% |
| Global + local concentration | 0.12453 | 70.00% |
| Variance | 0.12552 | 67.50% |
| Variance + competition | 0.12457 | 70.00% |
| Global + local + variance + competition | 0.12561 | 70.00% |

The bridge remains a counterweight to aggregate fit: h=2/ECMP variance plus
competition has error 0.09163 and agreement 33.33%, versus 0.07263/91.67% for
the unadjusted expectation and 0.07076/100% for effective-flow count. Its
performance is not explained away by averaging it into the other families.

The contrasting h=2/SPF-single result:

| Correction | Log error | Agreement |
|---|---:|---:|
| None | 0.14423 | 80.00% |
| Global effective-flow count | 0.11935 | 85.00% |
| Variance | 0.10785 | 85.00% |
| Variance + competition | 0.10502 | 75.83% |
| All features | 0.10425 | 80.00% |

At h=1/ECMP, variance plus competition gives 0.12811/80%, versus
0.12053/88.33% for effective-flow count. At h=1/SPF-single those figures are
0.10093/80% versus 0.10030/90.83%. All h/baseline/model/family scores are in
[report.json](report.json), including null scores for unsupported populations.

These comparisons are within this campaign. Absolute scores from preceding
campaigns use different demand assignments and must not be compared as if the
test cases were identical. No predictor is selected or tuned using these results.

## What was measured

For a flow f and directed edge e, N_fe is the number of traversals under the
existing FIB's ideal independent weighted next-hop choices. Let d_f be normalized
demand and C_e capacity:

```
U_e = sum_f (d_f/C_e) E[N_fe]
V_e = sum_f (d_f/C_e)^2 (E[N_fe^2] - E[N_fe]^2)
peak = deterministic argmax_e U_e
peak_CV = sqrt(V_peak)/U_peak
gap_e = U_peak - U_e
competition = sum_(e != peak, V_e > 0) V_e/(V_e + gap_e^2)
```

The variance sum assumes **independent flows** as well as independent weighted
hop choices. It is not the empirical variance over the deterministic flow hash.
The second-moment recursion uses E[(1+N)^2]=1+2E[N]+E[N^2] when a branch traverses
an edge, then averages branch moments with actual nexthop weights. It interprets
the existing declarative FIB, not a second routing algorithm. No dataplane or
routing choices were changed.

The first two new features are SprayPoint and baseline peak_CV. The other two
are their `ln(1+competition)` scores. All are calculated before reading measured
outcomes. This score summarizes marginal competition with a **fixed expected
maximum**; it is not the probability that the realized peak changes, an expected
maximum, or a joint model of edge loads. Edge-load covariance is not modeled.
Deterministic tied edges contribute zero. Exact floating-point ties select the
smallest `(link,from,to)` tuple; near-ties can differ with rounding.

Descriptive, unfitted fields record the sum of directional edge variances, the
number of edges with U_e >= 0.9 U_peak (including the peak), and
`max_e(U_e+sqrt(V_e))/U_peak - 1`. This one-standard-deviation envelope is **not**
a confidence bound or throughput estimate. Unused directions contribute zero.

Cancellation-sized per-flow variances within `64*f64::EPSILON*abs(E[N^2])` are
set to zero. This prevents arithmetic noise on a deterministic tied edge from
becoming unit competition. Larger negative variance is rejected; small negative
roundoff is clamped. A seven-branch shared-edge regression exercises this case.

## Hand-verifiable limitations and checks

One flow of demand 4 over an equal-probability diamond with capacity 1000 has
expected branch utilization 0.002 and variance 4e-6. Its peak_CV is 1, and three
other tied edges give competition 3. Splitting it into four independent unit
flows preserves the mean, quarters variance and halves CV. Scaling all demand
by three multiplies variance by nine but preserves CV and competition.

Append a common edge after the diamond. That deterministic edge now has expected
utilization 0.004 and variance zero. Each random branch has gap 0.002 and variance
4e-6, producing total competition **2**. Yet no branch can exceed the common
edge's load: the network's maximum is fixed at 0.004 for this flow. The score is
therefore positive without any possible increase in the maximum. This permanent
Rust regression prevents interpreting the score as a calibrated probability.

The distinction from contribution HHI is explicit: a single deterministic path
has positive contribution concentration but zero routing-choice variance.
Properties also check moment means against the existing ensemble and zero
variance for SPF-single on generated connected graphs.

## Frozen design and scope

The same eight 16/32-router grids, Clos, bridged-regular and connected-random
fixtures are retained. Routing is `bounded-small-v1`, p=2, ℓ=1, h=1/2, seed 42,
with ECMP and SPF-single baselines. All-pairs/permutation seed 909; flow counts
4/16; hash seeds 271828/271829; elephant seed 12345. Heavy pairs carry 80% of
demand, independently crossed with equal/80%-elephant within-pair sizes; total
demand remains n. Uniform-pair controls are excluded from fitting/scoring.

Training assignments **4001–4003** and held-out assignments **11001–11003** are
disjoint from both preceding studies. This is assignment holdout on the **same
graphs, FIBs and hashes**, not graph/family holdout. Five supported graphs supply
240 held-out comparisons per h/baseline, out of 384 requested on eight graphs.
They are repeated measurements, not independent graph samples; no significance,
confidence-interval or general-population claim is made.

The dataset retains 3,584 observations: 2,912 supported and 672 unsupported.
Both Clos graphs and the 16-router bridge remain unsupported for SprayPoint;
both baselines support every fixture. All supported observations deliver all
offered demand. Unsupported outcomes receive no invented predictions.

All six previous models plus variance, variance+competition and the combined
model were frozen before measurement. Separate h/baseline fits predict
`ln(actual peak ratio / expected peak ratio)` with training-only standardization,
graph-balanced squared loss, slope ridge 1e-6 and an unpenalized intercept.
Evaluation averages within graphs then equally across graphs. Winner labels use
ratio 1 and relative tie tolerance 1e-12. Exact features and splits are saved in
[selection.json](selection.json); there was no test-driven feature selection.

## Reproduction and artifact layout

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/routing_variance.py plan target/variance-replay
nix develop -c python analysis/routing_variance.py run target/variance-replay
nix develop -c python analysis/routing_variance.py analyze target/variance-replay \
  --result target/variance-replay/report.json
nix develop -c python analysis/check_variance_reference.py target/variance-replay
```

Use a new directory. Plans pin source, binary and inputs; subsequent revisions
can change provenance metadata even when observations reproduce. Weighted
requests opt in with `routing_variance: true`; absent/false preserves prior output.
The campaign also enables `edge_local: true` for the retained baselines.

[plan.json](plan.json), [panel.json](panel.json), [requests.json](requests.json)
and [selection.json](selection.json) retain every input. Eight `observations/`
JSONL shards contain 448 raw rows each. The report keeps aggregate/family surfaces
inline and maps per-graph rows to `surfaces/`. Append those rows and sort by
`(cohort,h,baseline,traffic,flow_ids,sizes,fold)`, then remove the two shard-index
fields to reconstruct the full report. Concatenating `prediction_shards` in its
declared order reconstructs all 8,640 predictions, in 36 shards of 240 rows.

`check_variance_archive.py DIRECTORY` reuses the common archive verifier to check
every prediction and refit every model from training-only inputs. It expects a
second analysis saved as `replay-report.json` beside the local report. All raw
and prediction bytes, input hashes and model checks passed. Exact Fraction
enumeration checked 12 cases and 6,586 paths with maximum absolute error
2.49e-14; new and legacy 448-row shards replayed byte-identically.

Seven ensemble and five weighted Rust tests passed, including 96 generated
property cases across three properties. Two new Python unit tests, Clippy,
formatting/lint and release build passed. No VM tests, dependency changes or
full previous campaign reruns were needed. [verification.json](verification.json)
records evidence and checksums.

## Remaining questions

This tests marginal variances and one fixed competition score—not joint edge
occupancy, covariance, or the distribution of the maximum. Those remain possible
explanations, not established missing variables. Before adding another predictor,
a useful bounded diagnostic would compare actual hash-seed load distributions
with this ideal independent-choice model on a few fixed cases. That study is not
implemented or scheduled here. These held-out assignments are now inspected;
future feature testing requires a newly frozen split.

Follow-up completed: [realization-gap diagnostic](../realization-gap-v1/README.md)
compares actual hashing with joint whole-path reference sampling on a frozen deep
panel. It preserves large peak-inflation witnesses without fitting another model.

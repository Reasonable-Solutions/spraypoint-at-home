# Edge-local demand-contribution concentration

Completed 2026-09-08. Follow-up to the
[crossed pair/flow-skew study](../demand-cross-v1/README.md).

## Finding

Local concentration is informative, but this experiment does not establish it
as the missing predictor. On fresh demand assignments, the local-only correction
nearly ties global effective-flow count against ECMP at h=2. Combining local and
global features improves numeric error, but still loses winner agreement against
the unadjusted expected-load ratio. The error/decision tradeoff persists.

All six models were declared before this campaign. Held-out h=2 versus ECMP:

| Correction to expected peak ratio | Mean absolute log error | Win/tie/loss agreement |
|---|---:|---:|
| None | 0.13705 | 86.25% |
| Constant | 0.14431 | 87.08% |
| Global effective-flow count | 0.12748 | 87.08% |
| Global effective count + expected concentration | 0.11789 | 77.08% |
| Edge-local concentration | 0.12717 | 87.08% |
| Global + local | 0.11745 | 84.58% |

The combined model reduces log error 14.3% relative to no correction, but only
0.38% relative to the global count/concentration model. Its decision agreement
recovers 7.5 percentage points versus that global model, yet remains 1.67 points
below no correction. Local-only versus global count is essentially a tie in this
sample, not a demonstrated superiority claim.

The bridge control is important: h=2/ECMP unadjusted error is 0.01355 with 100%
agreement. Local-only gives 0.04475/87.5%; global+local gives 0.04330/75%. Better
aggregate error does not imply improvement on each family, especially near parity.

The other configurations prevent an overly general reading:

- At h=1/ECMP, local-only worsens error (0.12596 to 0.12976) and agreement
  (95.83% to 85%). Global+local lowers error to 0.11478 but agreement to 90%.
- At h=2/SPF-single, local-only lowers error from 0.13383 to 0.10908 while retaining
  85% agreement. Global+local has similar error, 0.10925, but 74.17% agreement.
- At h=1/SPF-single, local-only lowers error from 0.10873 to 0.10133, while
  agreement declines from 91.25% to 84.58%.

Every h/baseline/model/family result is retained in [report.json](report.json).
No winning model is selected for deployment or used to retune this test set.

## Definition and interpretation

For flow f and directed edge e, let q_fe be the existing FIB ensemble's expected
**traversal count**, d_f its normalized demand, and C_e the link capacity:

```
u_fe = d_f q_fe / C_e
U_e  = sum_f u_fe
S_e  = sum_f u_fe²
HHI_e = S_e / U_e²
effective_flows_e = U_e² / S_e
root_HHI_e = sqrt(S_e) / U_e
```

Flows sharing an endpoint pair share q_fe. The implementation aggregates their
demand and squared demand once, then reuses the existing memoized FIB traversal.
It does not invent new paths or alter routing decisions.

The fitted local features are SprayPoint and baseline root_HHI at each one's
**expected** busiest directed edge. Measured peak utilization never selects that
edge. Equal floating-point expected loads use the smallest `(link, from, to)`
tuple; mathematical near-ties can differ due to floating-point accumulation.
The recorded but unfitted load-weighted statistic is
`sqrt(sum_e S_e / sum_e U_e²)`, the square root of the U_e²-weighted mean HHI.
Both link directions are separate; zero-load edges contribute zero to these sums.

This is concentration of **expected contributions**, not routing-choice variance.
q_fe² is not E[traversal_count²]. Deterministic single-path forwarding can have
positive HHI while its routing-choice variance is zero. Nor does this statistic
measure flow independence, queueing, packet loss, or achievable throughput.
Uniform demand scaling preserves HHI; splitting a flow changes concentration
without changing expected load. The hand-verifiable Rust test checks both.

## Frozen design and scope

Same eight 16/32-router physical fixtures, FIBs, traffic settings and construction
policy as the preceding study: grids, Clos, bridged regular and connected-random;
`bounded-small-v1`, p=2, ℓ=1, h=1/2; SPF-single and ECMP baselines. Routing seed 42,
matrix seed 909, flow counts 4/16, hash seeds 271828/271829, elephant seed 12345.
The 80%-heavy pair assignment and equal/80%-elephant within-pair treatments keep
total offered demand at n. Uniform-pair controls are separate from fitting/scoring.

Fresh training pair seeds: **3001–3003**. Fresh held-out seeds: **10001–10003**.
These do not reuse the preceding study's now-inspected calibration/test assignments.
This is an **assignment holdout on the same graphs and hashes**, not graph/family
holdout. Five supported graphs supply 240 held-out comparisons per h/baseline,
out of 384 requested on eight graphs. These are repeated measurements, not 240
independent graph samples; no confidence interval or population claim is made.

There are **3,584 observations**, 2,912 supported and 672 explicitly unsupported.
Both Clos fixtures and the 16-router bridge remain unsupported for SprayPoint;
both baselines support all eight. All supported observations deliver all demand.

Models predict `ln(actual SprayPoint/baseline peak ratio / expected peak ratio)`.
Separate h/baseline fits use graph-balanced training squared loss, training-only
standardization, ridge 1e-6 on slopes, and an unpenalized intercept. Features are
global inverse-sqrt effective count, ln expected SprayPoint/baseline peak-to-mean
concentration, and the two local root-HHIs. [selection.json](selection.json)
records each model's feature indices. Held-out scoring first averages within each
graph, then weights graphs equally. Winner labels use ratio 1 and relative tie
tolerance 1e-12. Lower peak ratio favors SprayPoint; lower error is better.

## Reproduction and archive

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/edge_local.py plan target/edge-local-replay
nix develop -c python analysis/edge_local.py run target/edge-local-replay
nix develop -c python analysis/edge_local.py analyze target/edge-local-replay \
  --result target/edge-local-replay/report.json
nix develop -c python analysis/check_local_reference.py target/edge-local-replay
```

Use a fresh directory; plans pin the source identities, executable and exact
requests. A new JJ revision/binary can change plan/report metadata, so compare
observation and prediction bytes as well as provenance when reproducing later.
The weighted request's opt-in `edge_local: true` adds these metrics; absent/false
leaves the legacy output shape and calculation unchanged.

[plan.json](plan.json), [panel.json](panel.json), [requests.json](requests.json)
and [selection.json](selection.json) preserve all inputs. `observations/` contains
eight exact 448-row JSONL outputs, including unsupported outcomes. The report
keeps aggregate/family surfaces inline and maps graph surfaces to `surfaces/`.
To reconstruct the full surface list, append those shards and sort by
`(cohort,h,baseline,traffic,flow_ids,sizes,fold)`, then remove
`graph_surface_shards` and `prediction_shards`. The latter list gives the exact
concatenation order of all 24 prediction shards (240 rows each). Full local output
hashes and archive checksums are in [verification.json](verification.json).
`analysis/check_local_archive.py DIRECTORY` verifies reconstruction, every
prediction's source features, and every fitted model against training-only rows;
it expects a byte-identical `replay-report.json`/prediction analysis beside the
original local report.

Focused ensemble/weighted Rust tests (10 tests including 64 property cases),
five Python unit tests, Clippy, formatting and release build passed. Exact
Fraction enumeration checked eight full cases and 6,074 paths, with maximum
absolute discrepancy 1.43e-13 across local fields. One new and one legacy
448-row shard replayed byte-for-byte. Analysis/prediction replay and old-analysis
numerical regression passed. No VM tests or broad campaign reruns were needed.

## What remains open

This rules out treating this particular two-scalar local correction as a reliable
solution across all tested conditions; it does not rule out richer edge-local
models. A distinct next hypothesis would distinguish stochastic traversal
variance from deterministic contribution concentration, and inspect how close
several edges are to the expected maximum. That is not implemented or validated
here. Any such test needs another frozen split; these test assignments are now
inspected. Graph/family transfer, broader parameters and controlled size effects
remain separate open research questions.

Follow-up completed: [routing-choice variance and competition](../routing-variance-v1/README.md)
uses another fresh assignment split and retains all six models above. Results are
configuration-dependent; marginal variance does not supply a universal correction.

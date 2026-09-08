# Hop-work regularization with peak slack, v1

A less flat allocation does **not** recover the realization loss of the installed
optimum. Minimizing hop work among the min-max optima (slack 0) lowers the mean
peak by about 1.6% relative to the archived min-max vertex, and relaxing the peak
bound by 2%, 5% or 10% lowers the realization factor further but costs more in
expected peak than it returns. Across the 24 non-bridge SprayPoint cases, actual
hash, geometric means:

| Weights, equal flows | R/E at 4 IDs | R/P at 4 IDs | R/E at 16 IDs | R/P at 16 IDs |
| --- | ---: | ---: | ---: | ---: |
| Calculated (original) | 1.192 | 1.999 | 1.066 | 1.788 |
| Min-max vertex (allocation-weights-v1) | 1.349 | 1.474 | 1.188 | 1.297 |
| Hop-minimal, slack 0 | 1.328 | **1.451** | 1.177 | **1.286** |
| Hop-minimal, slack 2% | 1.317 | 1.462 | 1.170 | 1.299 |
| Hop-minimal, slack 5% | 1.294 | 1.472 | 1.158 | 1.317 |
| Hop-minimal, slack 10% | 1.273 | 1.500 | 1.147 | 1.352 |

Every percent of slack buys less than a percent of realization. The elephant
rows behave the same way (slack 0: R/P 1.605 at 4 IDs versus 1.646 for the
min-max vertex and 2.275 for the calculated weights; slack 10%: 1.642). All
regularized weightings beat the calculated weights in 32/32 SprayPoint cases at
4 IDs. Slack 0 beats the min-max vertex in 21/32 at 4 IDs and 24/32 at 16;
slack 10% beats it in only 12/32 and 11/32.

The realization penalty of LP weights is therefore not a property of which
optimal vertex was installed, and it is not bought back by concentrating flow
on shorter paths. Any allocation that drives many edges to a common bound
inflates the finite-flow maximum. This is a fixed-panel diagnostic; it is not a
weight design for deployment or a throughput measurement.

## Frozen inputs and the two-stage LP

The 48 reweightable cases of the frozen panel (SprayPoint h=1/h=2 and SPF-ECMP
on grid16, irregular16, bridge32 and degree-6 regular16; SPF-single has one
path per entry) reuse the archived FIBs, pair demands, and both the four-ID and
sixteen-ID flow sets and sampling schedules from
[realization-gap-v1](../realization-gap-v1/README.md) and
[allocation-weights-count-v1](../allocation-weights-count-v1/README.md).

Stage one is the archived [allocation-bound-v1](../allocation-bound-v1/README.md)
min-max optimum z*. Stage two minimizes total hop work, the sum of all
state-transition flows, subject to the same state-flow model and the constraint
z ≤ (1+s) z* (1+1e-9), for s ∈ {0, 0.02, 0.05, 0.10}. This is 24 permitted
models × 4 slacks = **96 LP solves**, each with an independently recomputed
primal/dual certificate; the largest residual is 5.3e-10 against the 1e-7
threshold. Every nonzero slack is used in full: the expected peak sits at
(1+s) times the permitted optimum to within the 1.5e-4 quantization error.
For ECMP, hop work is constant over shortest paths, so slack only changes which
vertex the solver reports.

Weights are the same largest-remainder integers as before, checked by the runner
as a pure reweighting. There are 48 cases × 4 slacks × 2 flow counts =
**384 requests and 393,216 realizations**. The independent whole-path sampler
agrees with the actual hash within 3.1% on every realization factor.

## The degree-6 witness

SprayPoint h=2, permutation, equal flows, actual hash:

| Weights | R/E, 4 IDs | R/P, 4 IDs | R/E, 16 IDs | R/P, 16 IDs | Mean hops |
| --- | ---: | ---: | ---: | ---: | ---: |
| Calculated | 2.001 | 3.799 | 1.414 | 2.685 | 2.67 |
| Min-max vertex | 2.850 | 3.167 | 1.916 | 2.129 | 2.52 |
| Slack 0 | 2.793 | 3.104 | 1.873 | 2.082 | 2.31 |
| Slack 5% | 2.655 | 3.098 | 1.808 | 2.110 | 2.25 |
| Slack 10% | 2.583 | 3.157 | 1.786 | 2.183 | 2.20 |

Hop minimization cuts mean path length from 2.67 to 2.31 with the peak bound
intact. The realization factor moves only from 2.85 to 2.79. The all-pairs equal
case follows the same pattern: slack 0 gives R/P 1.558 at 4 IDs and 1.271 at 16,
against 1.585 and 1.287 for the min-max vertex, with mean hops 1.71 versus 2.63
for the calculated weights. On irregular16, slack 0 slightly loses to the
min-max vertex (1.045 versus 1.000), because the vertex already sat on a
single-cut optimum and the hop-minimal solution splits it.

## Against ECMP

Paired mean ratios of SprayPoint h=2 to ECMP, actual hash, win fractions in
parentheses. "Same slack" reweights ECMP with its own regularized certificate.

| Family, traffic, sizes, IDs | Slack 0 vs original ECMP | Slack 0 vs ECMP same slack | Slack 5% vs ECMP same slack |
| --- | ---: | ---: | ---: |
| Regular16, all-pairs, equal, 16 | 0.647 (1.00) | 0.765 (1.00) | 0.746 (1.00) |
| Regular16, all-pairs, elephant, 16 | 0.747 (0.98) | 1.050 (0.55) | 0.947 (0.77) |
| Regular16, permutation, equal, 16 | 0.416 (1.00) | 0.416 (1.00) | 0.422 (1.00) |
| Regular16, permutation, elephant, 16 | 0.886 (0.99) | 0.886 (0.99) | 0.882 (0.99) |
| Grid16, all-pairs, equal, 16 | 0.826 (1.00) | 1.001 (0.49) | 0.986 (0.64) |
| Grid16, permutation, equal, 16 | 0.834 (0.96) | 0.829 (0.93) | 0.802 (0.96) |
| Irregular16, all-pairs, equal, 16 | 0.793 (1.00) | 0.865 (1.00) | 0.908 (1.00) |

These match the previous studies' picture: the permutation advantage on regular
fabrics is large under any LP weighting, the all-pairs advantage depends on ECMP
keeping equal splits, and elephants stay near parity once both are reweighted.
Win fractions are over 512 paired draws on one graph; they are not confidence
intervals or population claims.

## What this closes and what it opens

Within this panel the ordering is settled: calculated weights ≫ any LP weighting
in peak, and among LP weightings the hop-minimal zero-slack solution is best by a
small margin. Slack above the bound is not worth its price. The remaining
realization gap between LP weights and calculated weights is structural to
min-max objectives. An objective that penalizes the number and variance of
near-maximal edges directly, such as a sum of squared utilizations or a
mean-plus-deviation bound, is the untested alternative; it is a quadratic or
second-order program, not a change to this LP. Heavier flows remain outside any
weighting fix.

Follow-up completed: the [plateau-energy QP study](../allocation-weights-quadratic-v1/README.md)
installs that objective with Clarabel. It removes a third to two thirds of the
near-maximum edges and leaves the realized peak within 2% of the LP weightings,
because the absolute excess of realized over expected peak is set by the FIB's
routing-choice variance, which no expected-load objective changes.

## Artifacts, reproduction and verification

- [plan.json](plan.json): slacks, tolerance, solve statistics, quantization per
  case and slack, origin hashes for the gap, bound, installed-weight and
  sixteen-ID archives, source/binary identity and revision.
- `solutions/*.json.gz`: 96 regularized certificates, content-addressed by
  permitted model and slack.
- `requests/*.json.gz` and `observations/*.jsonl.gz`: 384 complete requests with
  the installed states, and every realization's raw loads.
- [report.json](report.json): per-case factors by slack, flow count and mode with
  references to the archived calculated and min-max results; paired ECMP
  comparisons; stratum geometric means. [verification.json](verification.json):
  checksums, 96 certificate checks, 384 override reconstructions and
  byte-identical report replay.

```sh
# Read-only replay: re-checks every certificate, rebuilds every override from
# the archived certificates and FIBs, and re-derives the report.
nix develop -c python analysis/allocation_weights_slack.py check docs/sweeps/allocation-weights-slack-v1

# Fresh campaign into a new directory: 96 LP solves, then 393,216 realizations.
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/allocation_weights_slack.py plan target/allocation-weights-slack-replay-v1
nix develop -c python analysis/allocation_weights_slack.py run target/allocation-weights-slack-replay-v1
nix develop -c python analysis/allocation_weights_slack.py analyze target/allocation-weights-slack-replay-v1 \
  --result target/allocation-weights-slack-replay-v1/report.json
nix develop -c python analysis/allocation_weights_slack.py check target/allocation-weights-slack-replay-v1

# Focused hermetic check, including the two-path slack oracle.
nix build .#checks.x86_64-linux.allocation-weights --no-link
```

`allocation_bound.py` gained the regularized stage and its certificate checks;
the original min-max functions are unchanged. A unit test on a two-path graph
confirms that zero slack keeps the 50/50 min-max split at 2.5 mean hops and that
100% slack collapses to the two-hop path, then checks that a corrupted
certificate is rejected. The run was interrupted twice by an external memory
watchdog and resumed from verified checkpoints; no request was rerun or
replaced. No Rust changed. Ruff and the Nix check pass; no VM suite or source
campaign rerun was needed. The uncompressed run is in
`target/allocation-weights-slack-v1/`.

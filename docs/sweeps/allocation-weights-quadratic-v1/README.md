# Plateau-energy (quadratic) allocation weights, v1

Minimizing the sum of squared edge utilizations within a slack of the min-max
peak does **not** lower the realized peak below what the hop-minimal LP already
achieves, and the mechanism bookkeeping shows why. The quadratic objective does
what it was asked to: at zero slack it removes a third of the edges within 5% of
the expected maximum, and at 5% slack two thirds. The realized peak barely
moves, because the excess of realized over expected peak is set by the absolute
routing-choice variance of the installed FIB, which every expected-load objective
leaves almost unchanged. Across the 24 non-bridge SprayPoint cases, actual hash,
geometric means:

| Weights, equal flows | R/E at 4 IDs | R/P at 4 IDs | R/E at 16 IDs | R/P at 16 IDs | Edges within 5% of max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Calculated (original) | 1.192 | 1.999 | 1.066 | 1.788 | 1.8 |
| Min-max vertex | 1.349 | 1.474 | 1.188 | 1.297 | 22.8 |
| Hop-minimal, slack 0 | 1.328 | 1.451 | 1.177 | 1.286 | — |
| Quadratic, slack 0 | 1.331 | 1.454 | 1.174 | 1.282 | 15.1 |
| Quadratic, slack 5% | 1.299 | 1.460 | 1.152 | 1.295 | 9.0 |

The hop weight α (0.001 versus 1) changes nothing beyond the third decimal. The
elephant rows are the same story: R/P 1.635 at zero slack versus 1.646 for the
min-max vertex and 1.605 hop-minimal. The quadratic solution beats the min-max
vertex in 17/32 SprayPoint cases at 4 IDs and 20/32 at 16, beats the hop-minimal
solution in only 13/32 and 8/32, and beats the calculated weights in 32/32.

This is a fixed-panel diagnostic on already inspected fixtures. It is not a
deployable weight design or a throughput measurement.

## The mechanism: the absolute excess is nearly invariant

Let (R − E)/P be the mean realized peak minus the expected peak, in units of the
physical optimum. On the degree-6 permutation witness with equal flows at 4 IDs:

| Weights | E/A | R/E | R/P | (R − E)/P | Edges within 5% | Σ ideal variance / E² | Mean hops |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Calculated | 1.709 | 2.001 | 3.799 | 1.900 | 2 | 11.6 | 2.67 |
| Min-max vertex | 1.000 | 2.850 | 3.167 | 2.056 | 29 | 30.8 | 2.52 |
| Hop-minimal | 1.000 | 2.793 | 3.104 | 1.993 | 30 | 29.3 | 2.31 |
| Quadratic, slack 0 | 1.000 | 2.790 | 3.100 | 1.989 | 21 | 30.2 | 2.39 |
| Quadratic, slack 5% | 1.050 | 2.723 | 3.177 | 2.011 | 15 | 27.1 | 2.35 |

The LP and QP weightings lower the expected peak by 41% and leave the absolute
excess within 5% of the calculated weights' value. Their variance relative to
the peak looks 2.6× larger only because the peak fell; the summed absolute ideal
variance is 3.05e-5 with the calculated weights and 2.77e-5 with the min-max
vertex. Ideal and empirical edge moments agree within a few percent under every
weighting, so this is the ideal model's own prediction, not a hash artifact.

Panel-wide, the stratum means of (R − E)/P for equal flows are 0.43 (calculated),
0.52 (min-max), 0.49 (hop-minimal), 0.49 (quadratic) and 0.47 (quadratic, 5%
slack) at 4 IDs, and 0.14, 0.26, 0.24, 0.24 and 0.22 at 16 IDs. For elephants
they are 0.82, 0.82, 0.77, 0.80 and 0.77. Every LP or QP objective keeps roughly
the same number of split states (about 120 active transitions and 350 split
groups on the witness), so the per-flow binomial noise that produces the excess
is the same. Lowering E by ΔE lowers R by about ΔE; that is the whole benefit of
optimizing expected loads on this panel.

The quadratic objective at 5% slack is the one setting where the excess itself
drops measurably (0.467 versus 0.491 at 4 IDs for equal flows), because it moves
load off the plateau and reduces summed variance by about 10%. It pays 2.9% in
expected peak for that, so the net is flat.

## Frozen inputs and the QP

The 48 reweightable cases, archived four- and sixteen-ID flow sets, sampling
schedules and references are those of
[allocation-weights-slack-v1](../allocation-weights-slack-v1/README.md).
Stage two minimizes Σ_e (z_e / z*)² + α · hop work subject to the state-flow
model, x ≥ 0 and z_e ≤ (1+ε) z* (1+1e-7), for ε ∈ {0, 0.05} and α ∈ {0.001, 1}.
z* is the archived min-max optimum. Clarabel 0.11.1 solves the convex QP with a
single thread and 1e-10 tolerances; four of the 96 solves report AlmostSolved,
and acceptance rests on independently recomputed KKT residuals (worst 2.2e-8
against the 1e-6 threshold). Unlike the hop-work LP, the QP does not use the
full slack: at ε = 5% the expected peak sits at 1.029 of the permitted optimum.

Weights are the same largest-remainder integers, checked by the runner as a pure
reweighting. There are 96 QP solves, 384 requests and **393,216 realizations**.
The independent sampler agrees with the actual hash within 3.4% on every
realization factor. Per solution and per reference the report records edges
within 5% and 10% of the expected maximum, summed ideal variance, active
transitions and hop work.

## Against ECMP at sixteen IDs

Paired mean ratios of SprayPoint h=2 to ECMP, actual hash, zero slack, win
fractions in parentheses. "Same objective" reweights ECMP with its own QP.

| Family, traffic, sizes | vs original ECMP | vs ECMP, same objective |
| --- | ---: | ---: |
| Regular16, all-pairs, equal | 0.655 (1.00) | 0.810 (1.00) |
| Regular16, all-pairs, elephant | 0.794 (0.95) | 1.090 (0.29) |
| Regular16, permutation, equal | 0.418 (1.00) | 0.418 (1.00) |
| Regular16, permutation, elephant | 0.894 (0.97) | 0.894 (0.97) |
| Grid16, all-pairs, equal | 0.847 (1.00) | 1.020 (0.28) |
| Grid16, permutation, equal | 0.807 (0.98) | 0.819 (0.95) |
| Irregular16, all-pairs, equal | 0.793 (1.00) | 0.865 (1.00) |

These match the LP weightings within a few percent. Win fractions are over 512
paired draws on one graph; they are not confidence intervals or population claims.

## What this closes

Four objectives on expected loads have now been installed on this panel: the
min-max vertex, hop-minimal within slack, and plateau energy with and without
slack. They agree on the realized peak within about 2%, and all sit at a fixed
absolute excess above their expected peak. No objective that sees only expected
loads can move that excess, because it is a property of how many independent
per-flow choices the FIB makes and how large each flow is. The practical
allocator on this panel is min-max with a hop-work tie-break; the quadratic term
buys shape, not load.

Reducing the excess means reducing choice variance: fewer split states at the
same expected loads, which is a combinatorial rather than convex objective, or
finer flows, or pinning heavy flows deterministically. The last two are the
elephant and flowlet questions the earlier studies left open.

Follow-up completed: the [unsplittable-flow oracle](../unsplittable-oracle-v1/README.md)
shows the excess is placement, not discreteness. The best per-flow assignment
over the permitted paths is within 5.5% of the fractional optimum for equal
flows, while hash realizations sit 26 to 28% above it under LP weights.

Follow-up completed: [variance-aware weights](../allocation-variance-v1/README.md)
install the combinatorial lever named above. Coarsening the split ratios drives
this study's invariant absolute excess from 0.52 to 0.00 on the same stratum,
at an expected-peak cost that makes the realized peak lowest strictly between
flat and near-deterministic weights. Elephant cases gain most, which is where
finer flows cannot help.

## Artifacts, reproduction and verification

- [plan.json](plan.json): objectives, tolerance, solve statistics with KKT
  residuals and solver status, quantization per case and objective, origin
  hashes for all four source archives, source/binary identity and revision.
- `solutions/*.json.gz`: 96 QP certificates (primal, duals, checks).
- `requests/*.json.gz` and `observations/*.jsonl.gz`: 384 complete requests with
  installed states, and every realization's raw loads.
- [report.json](report.json): per-case factors by objective, flow count and mode,
  with references to the calculated, min-max and hop-minimal archives, profile
  statistics, the absolute-excess statistic, paired ECMP comparisons and stratum
  means. [verification.json](verification.json): checksums, 96 certificate
  checks, 384 override reconstructions and byte-identical report replay.

```sh
# Read-only replay: re-checks every KKT certificate, rebuilds every override
# and re-derives the report from the archive.
nix develop -c python analysis/allocation_weights_quadratic.py check docs/sweeps/allocation-weights-quadratic-v1

# Fresh campaign into a new directory: 96 QP solves, then 393,216 realizations.
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/allocation_weights_quadratic.py plan target/allocation-weights-quadratic-replay-v1
nix develop -c python analysis/allocation_weights_quadratic.py run target/allocation-weights-quadratic-replay-v1
nix develop -c python analysis/allocation_weights_quadratic.py analyze target/allocation-weights-quadratic-replay-v1 \
  --result target/allocation-weights-quadratic-replay-v1/report.json
nix develop -c python analysis/allocation_weights_quadratic.py check target/allocation-weights-quadratic-replay-v1

# Focused hermetic check, including the quadratic oracles.
nix build .#checks.x86_64-linux.allocation-weights --no-link
```

Clarabel was added to the pinned development shell and to the Nix check.
`allocation_bound.py` gained the quadratic stage; its LP functions are unchanged.
Two unit tests recover a 9:1 split on an unequal-capacity diamond at 100% slack
and a 12:4 split at zero slack, show a 60/40 balance collapsing to one path
under a large hop weight, and reject a corrupted certificate. The run was
interrupted three times by an external memory watchdog and resumed from verified
checkpoints; one empty partial shard from a kill was set aside and regenerated,
never merged. No Rust changed. Ruff and the Nix check pass. The uncompressed run
is in `target/allocation-weights-quadratic-v1/`.

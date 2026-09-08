# Variance-aware allocation weights, v1

Coarsening the min-max split ratios **removes the realization excess that four
expected-load objectives could not move**. On the 24 non-bridge SprayPoint cases
with equal flows at four IDs per pair, the absolute excess `(R − E)/P` falls from
0.521 under the min-max vertex to **0.000**. The four expected-load objectives
installed across [allocation-weights-v1](../allocation-weights-v1/README.md),
[allocation-weights-slack-v1](../allocation-weights-slack-v1/README.md) and
[allocation-weights-quadratic-v1](../allocation-weights-quadratic-v1/README.md)
— the min-max vertex, hop-minimal within slack, and plateau energy with and
without slack — all sat between 0.47 and 0.52 on that stratum. Removing the
excess is not free: full coarsening costs 47% in expected peak, so the realized
peak is minimized strictly between flat and near-deterministic weights.

Geometric means over the 24 non-bridge cases, actual hash, four IDs per pair:

| Weights, equal + elephant | E/A | R/E | R/P | Σvariance vs control | Cases below control |
| --- | ---: | ---: | ---: | ---: | ---: |
| Calculated (original) | — | — | 2.1322 | — | — |
| Min-max vertex (control) | 1.0000 | 1.4258 | 1.5572 | 1.000 | 0/24 |
| Resolve, τ=0.10 | 1.0312 | 1.3533 | **1.5241** | 0.295 | 16/24 |
| Resolve, τ=0.20 | 1.0801 | 1.2990 | 1.5323 | 0.227 | 14/24 |
| Resolve, τ=0.30 | 1.3075 | 1.0926 | 1.5601 | 0.023 | 11/24 |
| Resolve, τ=0.50 | 1.4728 | 1.0001 | 1.6087 | 0.003 | 7/24 |
| Per-case best of the grid | — | — | 1.4875 | — | 18/24 |

`P` is the unrestricted physical fractional optimum, `A` the optimum over the
permitted paths, `E` the installed allocation's maximum expected edge
utilization and `R` its mean realized peak over 512 hash draws, following the
[allocation-bound](../allocation-bound-v1/README.md) decomposition.

This is a fixed-panel diagnostic on already inspected fixtures. It is not a
deployable weight design, a routing-algorithm change, or a throughput
measurement. No graph, seed, demand matrix, FIB or sampling schedule changed.

## The mechanism: flat weights maximize placement variance

The runner's independent-choice model gives each flow of a pair an independent
loop-free walk, so its traversal of edge `e` is a Bernoulli indicator with
probability `q` and the edge's load variance carries a factor

```
Var_e = (Σ_f d_f²) · q(1 − q) / capacity²
```

`q(1 − q)` is maximized at `q = 1/2`. The min-max optimum is flat by
construction, so it sits at or near the variance-maximizing point of the
allocation polytope. That explains three results the earlier studies recorded
separately: LP weights match the permitted bound to 0.02% yet worsen the
realization factor in 19/32 cases; the quadratic objective flattens further and
the realized peak barely moves; and the unsplittable-flow oracle — a
zero-variance deterministic assignment — sits within 5.5% of the fractional
optimum. The quadratic study named the remaining lever as "fewer split states at
the same expected loads, which is a combinatorial rather than convex objective."
This study installs that lever.

Absolute excess `(R − E)/P`, arithmetic means over the non-bridge stratum, so
the rows are directly comparable to the quadratic study's table:

| Weights | Equal, 4 IDs | Equal, 16 IDs | Elephant, 4 IDs | Elephant, 16 IDs |
| --- | ---: | ---: | ---: | ---: |
| Min-max vertex | 0.521 | 0.256 | 0.819 | 0.800 |
| Resolve, τ=0.10 | 0.463 | 0.227 | 0.729 | 0.703 |
| Resolve, τ=0.20 | 0.440 | 0.218 | 0.668 | 0.642 |
| Resolve, τ=0.30 | 0.182 | 0.092 | 0.251 | 0.234 |
| Resolve, τ=0.40 | 0.000 | 0.000 | 0.000 | 0.000 |

The control's 0.521 reproduces the quadratic study's 0.52 for the same stratum
and treatment. The excess is now a controlled quantity, not an invariant.

## Frozen panel and weighting grid

The 32 SprayPoint cases of [allocation-bound-v1](../allocation-bound-v1/README.md):
four graph fixtures (grid16, irregular16, bridge32, regular16 degree 6), h=1 and
h=2 at p=2, ℓ=1 under `bounded-small-v1`, all-pairs and permutation traffic, and
equal or 80%-elephant within-pair flow sizes. The 24 non-bridge cases are the
headline stratum, matching the earlier weighting studies; bridge32 is reported
separately. Four and sixteen flow IDs per pair are regenerated exactly as in
[allocation-weights-count-v1](../allocation-weights-count-v1/README.md); the
four-ID case must reproduce the archived case byte-for-byte as a reconstruction
control, and the sixteen-ID case must keep the same pair demands.

Two families coarsen the archived min-max certificate at thresholds
τ ∈ {0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50}. Within each split state carrying
flow, shares strictly below τ are dropped and the largest share is always kept,
so the coarsened routing stays a feasible flow.

- **keep**: renormalize the surviving shares.
- **resolve**: re-solve the min-max LP on the surviving arc set.

With the control that is 15 weightings per case, 960 requests and **983,040
realizations** (512 actual-hash and 512 independent whole-path draws each), plus
**224 restricted LP solves**. Weights are the same largest-remainder integers at
resolution 65536, with a minimum weight of one, so **no nexthop is ever removed**:
nexthop sets, actions, groups and ingress are unchanged and the runner checks
that each request is a pure reweighting of the archived FIB. Full coarsening is
therefore near-deterministic (residual share 1/65536), not deterministic.

`resolve` beats `keep` on R/P, E/A and summed variance at every threshold below
0.50, so re-optimizing on the coarsened support is worth its LP solve. At
τ=0.50 the families converge to within 2e-6, because at most one share per state
can clear that threshold and the restricted solve has nothing left to choose.

## Where the gain is: elephants, not thin flows

Splitting a pair into more flows and coarsening its weights attack the same
`Σ_f d_f²` factor from opposite ends, and they are complementary rather than
redundant:

| Stratum | Weights | Equal flows R/P | Elephant R/P |
| --- | --- | ---: | ---: |
| 4 IDs | Min-max (control) | 1.4736 | 1.6456 |
| 4 IDs | Resolve, τ=0.10 | **1.4531** (7/12 win) | 1.5986 (9/12) |
| 4 IDs | Resolve, τ=0.30 | 1.5423 (5/12) | **1.5782** (6/12) |
| 4 IDs | Per-case best | 1.4402 | 1.5363 |
| 16 IDs | Min-max (control) | 1.2970 | 1.6340 |
| 16 IDs | Resolve, τ=0.10 | 1.3012 (4/12) | 1.5833 (9/12) |
| 16 IDs | Resolve, τ=0.30 | 1.4906 (1/12) | **1.5685** (6/12) |
| 16 IDs | Per-case best | 1.2923 | 1.5307 |

**At sixteen IDs with equal flows, coarsening no longer helps**: finer flows have
already removed most of the variance, the per-case oracle is only 0.4% below the
control, and the fixed τ=0.10 weighting is slightly worse. **Elephants are the
opposite.** Their 80% flow cannot be split, so flow count barely moves them —
the count study recorded exactly that — while coarsening lowers their mean peak
by 4.0% at a fixed threshold and 6.3% at the per-case best, essentially
independent of flow count. Coarser weights are the lever that finer flows are
not, and they act on the case the earlier studies could not reach.

Largest per-case improvements at four IDs. All four carry an 80% elephant,
which is what the mechanism predicts:

| Case | Weighting | Control R/P | Coarsened R/P |
| --- | --- | ---: | ---: |
| regular16, h=1, all-pairs, elephant80 | resolve-30 | 1.9997 | 1.6312 (−18.4%) |
| regular16, h=2, all-pairs, elephant80 | resolve-30 | 1.9425 | 1.6186 (−16.7%) |
| grid16, h=2, permutation, elephant80 | keep-40 | 1.8110 | 1.5865 (−12.4%) |
| grid16, h=1, all-pairs, elephant80 | resolve-30 | 1.2466 | 1.1247 (−9.8%) |

## An analytic rule picks the coarseness

Choosing τ per case by its realized peak is fitting. The surrogate
`S_k = max_e(mean_e + k · sd_e)` uses only the analytic profile the runner
already emits, so it selects a weighting **before any realization is observed**.
Selecting `argmin_w S_k(w)` per case, with one panel-wide `k`:

| k | R/P, non-bridge, 4 IDs | Cases below control | Fraction of oracle gain |
| ---: | ---: | ---: | ---: |
| 0.25 | 1.5484 | 4/24 | 0.13 |
| 1.00 | 1.5230 | 10/24 | 0.49 |
| **1.50** | **1.5033** | 13/24 | **0.77** |
| 2.00 | 1.5065 | 14/24 | 0.73 |
| 3.00 | 1.5417 | 12/24 | 0.22 |

`k` is one fitted scalar, so it gets a held-out check. **Leave-one-case-out**
refits `k` on the other 23 cases and applies it to the held-out case: R/P
**1.5086** against the control's 1.5572, a 3.1% reduction with 11/24 cases
improved. 22 of the 24 folds select k=1.5, so the fit is stable rather than
balanced on one case.

`k` fitted at four IDs also **transfers to sixteen without refitting**: it gives
1.4152 there, against 1.4140 for the separately optimal k=1.25 and 1.4558 for the
control — 82% of the available oracle gain. The selection responds to flow count
in the predicted direction, because `sd_e` carries the `Σ_f d_f²` factor: the
mean selected threshold falls from 0.152 at four IDs to 0.102 at sixteen, and the
flat control is selected for 10/24 cases at four IDs and 13/24 at sixteen.

The surrogate is a ranking heuristic over a fixed candidate grid. It is not a
bound, a confidence statement, or an optimizer of the mean-plus-sigma objective,
which is concave in the split ratios and therefore not convex to minimize.

## The bridge stops being a counterexample

bridge32 has been the standing exception in the predictor studies —
[routing-variance-v1](../routing-variance-v1/README.md) records its
feature-fitted agreement collapsing to 33% while the unadjusted expectation
reaches 92%. Here it is the cleanest result on the panel: `resolve` at **any**
threshold from 0.10 upward drives R/P from 1.0245 to exactly **1.0000** at four
IDs and from 1.0191 to 1.0000 at sixteen, at no expected-load cost (E/A stays
1.0000) and with 23% of the control's variance. Its cut admits a zero-variance
allocation that is simultaneously expected-load optimal, and the surrogate finds
it at every `k` tested. Six of its eight cases were already at 1.0000, so this is
two improved cases out of eight, not a population claim.

## Hypotheses as recorded, and what actually held

The plan preregistered four hypotheses.

- **H1, mechanism.** Summed variance is non-increasing in τ for all 64 `keep`
  series and 48/64 `resolve` series; the expected peak is non-decreasing in
  60/64 and 56/64. Re-solving can find a different vertex at a larger threshold,
  so `resolve` is not monotone by construction, and renormalizing can move load
  off a bottleneck in four `keep` series. The trend holds; strict monotonicity
  does not, and the exceptions are retained rather than smoothed.
- **H2, interior optimum.** Confirmed. The best fixed weighting is resolve-10 at
  1.5241, below both the flat control (1.5572) and full coarsening (1.6087).
- **H3, surrogate.** Confirmed, with the leave-one-out figure above as the
  honest number: 1.5086, not the fitted 1.5033.
- **H4, flow count.** Confirmed in direction and transfer, as described above.

## Bounds

- Four graph fixtures, one routing seed, one traffic seed and one pair
  assignment. Twenty-four cases are four graphs crossed with h, traffic and flow
  sizes, not 24 independent topologies. Geometric means over such a panel are
  descriptive; no confidence interval or population claim is made.
- The threshold grid is a coarse, hand-chosen family. A better allocation almost
  certainly exists inside it; the per-case oracle (1.4875) bounds only what this
  grid contains, not what the permitted path set admits.
- Everything is expected and realized **directional link utilization** under a
  model with no queues, no congestion control and equal capacities. Utilization
  is placement of offered demand, not throughput or loss.
- `mean_effective_nexthops` in the plan's group profiles averages over every
  multi-nexthop group, including the many the LP never routes through and that
  keep their calculated weights. It therefore understates coarsening badly
  (2.496 → 2.464 across the whole sweep) and the summed-variance ratio is the
  measurement to read instead.
- Worst quantization error across all 480 installed overrides is 1.22e-4; worst
  restricted-LP certificate residual is 2.22e-16 against the 1e-7 tolerance.
- No VM, Linux, VPP or Holo behavior was exercised, and no routing decision
  changed. A per-destination weighted FIB is the only object installed.

## Artifacts, reproduction and verification

Raw requests and observations are about 750 MiB uncompressed for this grid and
stay in the run directory at `target/allocation-variance-v1/`. Their SHA-256
digests are in [verification.json](verification.json), and `check` rebuilds every
request from the frozen origins, so a rerun is verifiable byte-for-byte without
shipping the bytes. This follows the precedent of the
[obstruction audit](../small-v1/obstruction/README.md); preserve the local run
before cleaning `target`.

- [plan.json](plan.json): the weighting grid, preregistered hypotheses, per-case
  quantization and group profiles, restricted-LP certificate residuals, origin
  hashes for all four source archives, source/binary identity and revision.
- `solutions/*.json.gz`: the 224 restricted min-max certificates.
- [report.json](report.json): per case, weighting, flow count and mode, the
  expected peak, summed variance, near-maximum edge counts and realized peak
  quantiles; monotonicity counts; fixed-weighting and surrogate tables per
  stratum; the fitted `k`, its leave-one-out folds and the selected coarseness.
- [verification.json](verification.json): 960 request reconstructions, 224
  certificate re-checks, 960 observation digests and a byte-identical report
  replay.

```sh
# Read-only replay: rebuilds every override and certificate from the archives
# and re-derives the report. Requires the local run directory.
nix develop -c python3 analysis/allocation_variance.py check target/allocation-variance-v1

# Fresh campaign: 224 LP solves, then 983,040 realizations.
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python3 analysis/allocation_variance.py plan target/allocation-variance-replay-v1
nix develop -c python3 analysis/allocation_variance.py run target/allocation-variance-replay-v1
nix develop -c python3 analysis/allocation_variance.py analyze target/allocation-variance-replay-v1
nix develop -c python3 analysis/allocation_variance.py check target/allocation-variance-replay-v1

# Focused hermetic check of the coarsening, restriction and surrogate logic.
nix build .#checks.x86_64-linux.allocation-variance --no-link
```

Eleven unit tests cover the threshold semantics on a synthetic model, the
restriction/lift round trip, an unequal-capacity diamond where the min-max split
is 3:1 and dropping the thin branch provably costs expected peak, an independent
per-path recomputation of the `q(1 − q)` variance model, the group profile and
the surrogate. No Rust changed. Ruff, the unit tests and the new Nix check pass.

## What this opens

The realized peak is now a quantity two installable levers move in opposite
directions, with an analytic rule to trade them off. Three follow-ups are
distinct from anything the existing studies cover:

1. Optimize the mean-plus-sigma surrogate directly instead of selecting from a
   threshold grid. The objective is concave in the split ratios, so a
   convex-concave or Frank-Wolfe iteration would reach a stationary point —
   a vertex, which is exactly the coarse solution this grid approximates.
2. Coarsen selectively. A uniform threshold pays expected-load cost at states
   whose edges carry no variance risk. Targeting only states feeding edges near
   the expected peak should dominate the frontier measured here.
   **Tested and refuted** by
   [allocation-selective-v1](../allocation-selective-v1/README.md): gating never
   beats the best uniform threshold, because the expected-load cost is already
   concentrated in exactly the states a gate would keep — excluding two thirds
   of the edges saves only 2–7% of it. Gating does repair over-coarsening at
   aggressive thresholds, by up to 11%, but a repaired aggressive threshold
   still loses to a gentle uniform one.
3. Test the elephant result against flowlets. Coarsening and gap-delimited
   steering both act on `Σ_f d_f²`, and this panel says coarsening is what
   reaches indivisible flows. Whether a flowlet dataplane changes that is a VM
   question, not a simulator one.

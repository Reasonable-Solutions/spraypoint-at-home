# Selective coarsening: gating variance reduction to peak-risk states, v1

**The hypothesis this study was built to test is refuted.**
[allocation-variance-v1](../allocation-variance-v1/README.md) proposed that
targeting coarsening at the states feeding near-peak edges "should dominate the
frontier measured here". It does not. Restricting coarsening to peak-risk states
never beats the best uniform threshold, at either flow count:

| Stratum, flow IDs | Control (flat min-max) | Best uniform | Best selective | Selective dominates |
| --- | ---: | --- | --- | :---: |
| Non-bridge, 4 | 1.5572 | `mean-100-10` **1.5241** | `mean-025-10` 1.5257 | no |
| Non-bridge, 16 | 1.4558 | `mean-100-10` **1.4353** | `mean-025-10` 1.4355 | no |
| Bridge, 4 | 1.0245 | `mean-100-10` 1.0000 | `mean-000-10` **1.0000** | tie at the optimum |
| Bridge, 16 | 1.0191 | `mean-100-10` 1.0000 | `mean-000-10` **1.0000** | tie at the optimum |

Geometric means of realized peak over the physical optimum, actual hash, 512
draws. The two selective results are 0.10% and 0.01% behind their uniform
counterparts — ties in substance, but in the wrong direction for the hypothesis.

The mechanism behind the refutation is the useful part: **the expected-load cost
of coarsening is already concentrated in exactly the states the gate would keep.**
Excluding two thirds of the edges from the risk set saves only a few percent of
the cost it was supposed to avoid.

| Threshold τ | Uniform E/A | Selective E/A | Risk edges excluded | Cost above 1.0 saved |
| ---: | ---: | ---: | ---: | ---: |
| 0.10 | 1.0312 | 1.0303 | 59.3% | 3.0% |
| 0.20 | 1.0801 | 1.0743 | 65.5% | 7.2% |
| 0.30 | 1.3075 | 1.3005 | 65.5% | 2.3% |

Gating therefore spares states that carry little cost *and* little benefit. There
is no free lunch to collect, because coarsening a state only matters — for cost
or for variance — when that state feeds an edge that can set the peak.

This is a fixed-panel diagnostic on already inspected fixtures, not a deployable
weight design, a routing-algorithm change, or a throughput measurement.

## What selective coarsening is actually good for

The negative headline hides a real and reproducible effect: **gating repairs
over-coarsening.** At matched thresholds, selective beats uniform whenever the
threshold is aggressive enough to be costly:

| Flow IDs | τ | Best uniform | Best selective | Selective wins |
| ---: | ---: | ---: | ---: | :---: |
| 4 | 0.10 | 1.5241 | 1.5257 | no |
| 4 | 0.20 | 1.5323 | **1.5266** | yes |
| 4 | 0.30 | 1.5601 | **1.5540** | yes |
| 16 | 0.10 | 1.4353 | 1.4355 | no |
| 16 | 0.20 | 1.4527 | **1.4474** | yes |
| 16 | 0.30 | 1.5290 | **1.4707** | yes |

The largest repair is 3.8% (16 IDs, τ=0.30, `sigma-000-30`). But a repaired
aggressive threshold still loses to an unrepaired gentle one: 1.4707 against
1.4353. Selective coarsening is damage control, not a better optimum.

Split by within-pair flow sizes, the repair is concentrated entirely on **equal
flows at sixteen IDs**, which is precisely where uniform coarsening has the least
to gain and therefore the most to waste:

| Flow IDs | Sizes | τ | Uniform | Selective | Repair | Cases repaired |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 4 | equal | 0.30 | 1.5423 | 1.4879 | +3.5% | 4/12 |
| 16 | equal | 0.20 | 1.3373 | 1.2946 | +3.2% | 8/12 |
| 16 | equal | 0.30 | 1.4906 | **1.3237** | **+11.2%** | 8/12 |
| 4 | elephant80 | 0.30 | 1.5782 | 1.5727 | +0.4% | 3/12 |
| 16 | elephant80 | 0.30 | 1.5685 | 1.5629 | +0.4% | 3/12 |

Elephants gain 0.3–0.4% from gating anywhere in the grid. The variance study
showed coarsening is *their* lever; this one shows gating adds nothing to it,
because for an indivisible 80% flow nearly every state it traverses is a
peak-risk state.

## The gate contrast: expected load versus the one-sigma envelope

[realization-gap-v1](../realization-gap-v1/README.md) found the realized maximum
lands outside the near-tied expected-peak edges in 76–79% of runs, which suggests
targeting by `mean + k·sd` rather than by expected load. Tested directly, the
envelope gate wins **6 of 18 cells at each flow count** — so the mean gate is
better or equal in two thirds of them, and H2 is refuted as stated.

The win pattern is sharp, though, and vindicates the realization-gap lesson in
the regime where it bites. The envelope gate wins decisively **only at the
tightest margin**, where the risk set is a single edge and the question is
genuinely "which one edge matters":

| Flow IDs | Cell | Mean gate | Sigma gate | Risk edges (mean, sigma) |
| ---: | --- | ---: | ---: | --- |
| 4 | margin 0.00, τ=0.20 | 1.5594 | **1.5455** | 1.0, 1.1 |
| 4 | margin 0.00, τ=0.30 | 1.5902 | **1.5638** | 1.0, 1.1 |
| 16 | margin 0.00, τ=0.20 | 1.4647 | **1.4483** | 1.0, 1.1 |
| 16 | margin 0.00, τ=0.30 | 1.5146 | **1.4707** | 1.0, 1.1 |

At margin 0.05–0.25 the mean gate is generally ahead, and by margin 0.50 the two
risk sets have converged (34.0 against 33.9 edges) and the gates agree to within
0.1%. So: pick the single most peak-relevant edge with the envelope; beyond that
the two criteria describe the same set.

A related caution about summed variance as a proxy. At margin 0.00 the summed
ideal variance **rises above the control** — 1.23× for the mean gate and 1.31×
for the sigma gate at τ=0.10 — while the realized peak still falls slightly
(1.5530 and 1.5537 against 1.5572, each improving 10/24 cases). Coarsening one
state concentrates its flow and the re-solve pushes variance elsewhere. Only
variance on peak-competitive edges is worth anything; the panel total is a crude
summary and can move the wrong way.

## Where selective coarsening is the best weighting: the bridge

On bridge32 the tightest possible gate is enough. `mean-000-10` — a risk set of
**one edge** — reaches R/P exactly **1.0000** from the control's 1.0245 at four
IDs and 1.0191 at sixteen, matching both the per-case oracle and what the
uniform sweep needed all 130 directed edges to achieve. Six of the eight bridge
cases were already at 1.0000, so this is two improved cases out of eight, not a
population claim. It is nonetheless the one place in the panel where targeting
buys the full result at minimal intervention.

## Frozen panel and grid

Exactly the [allocation-variance-v1](../allocation-variance-v1/README.md) panel:
the 32 SprayPoint cases of [allocation-bound-v1](../allocation-bound-v1/README.md),
at four and sixteen flow IDs per pair, with the same graphs, pair demands,
routing seed, FIBs and sampling schedules. Only the choice of which split states
are coarsened changes. The 24 non-bridge cases are the headline stratum.

A **risk set** is the edges scoring within a margin of the top score under the
control's analytic profile at that flow count, by one of two gates:

- `mean`: expected load alone, which does not depend on flow count.
- `sigma`: `mean + k·sd` with **k = 1.5 transferred unchanged** from the variance
  study's fitted value, not refit here. This gate follows `Σ_f d_f²` and so
  tightens as flows get finer.

A state is coarsened iff one of its transitions lands on a risk edge; every other
state keeps its full support. The min-max LP is then re-solved on the surviving
arcs — the `resolve` family only, since the variance study showed it dominates
pure renormalization below τ = 0.5.

Grid: 2 gates × τ ∈ {0.10, 0.20, 0.30} × margin ∈ {0.00, 0.05, 0.10, 0.25, 0.50,
1.00}, plus the flat control. That is 37 weightings per case per flow count,
**2,368 requests**, **2,304 restricted LP solves** and **2,424,832 realizations**
(512 actual-hash and 512 independent whole-path draws each).

Four identities are asserted by the planner rather than assumed:

- **Margin 1.00 admits every edge, so it must reproduce the variance study's
  `resolve-τ` override byte-for-byte.** It does, for all 32 cases at both counts.
- Every uniform certificate re-solved here matches its archived counterpart.
- The control's analytic profile matches the variance study's recorded expected
  peak to a relative 1e-12.
- The `mean` gate's overrides are identical across flow counts, as a gate reading
  only expected loads must be.

Weights remain largest-remainder integers at resolution 65536 with a minimum of
one, so no nexthop is ever removed and every request is a pure reweighting of the
archived FIB, checked by the runner.

## Hypotheses as recorded, and what actually held

- **H1 dominance — refuted.** Selective never beats the best uniform threshold;
  it trails by 0.10% at four IDs and 0.01% at sixteen.
- **H2 gate — refuted as stated, with structure.** The envelope gate wins 6/18
  cells at each count, decisively only at margin 0.00 where the risk set is one
  edge.
- **H3 mechanism — confirmed, and it explains H1.** Gating does lower the
  ideal-allocation factor more than it gives back in realization factor, but both
  movements are tiny: excluding ~2/3 of edges saves 2.3–7.2% of the expected-load
  cost, because that cost lives in the gated states anyway.
- **H4 flow count — refuted, in the opposite direction.** Gating helps *more* at
  sixteen IDs (+11.2% repair at τ=0.30) than at four (+3.5%), because sixteen
  equal flows leave little variance to reclaim, so aggressive uniform coarsening
  there is nearly pure cost and gating recovers it.

## Bounds

- Four graph fixtures, one routing seed, one traffic seed, one pair assignment.
  Twenty-four cases are four graphs crossed with h, traffic and flow sizes, not
  24 independent topologies. No confidence interval or population claim is made.
- The gate is a single-pass rule: risk sets come from the **control's** profile
  and are not recomputed after coarsening shifts the load. A converged version
  could behave differently, and is the obvious next variant.
- A state is gated if *any* of its transitions touches a risk edge. Finer rules
  exist — gate per transition, or gate on the edge that concentration would push
  toward probability one — and are untested here.
- Both `τ` and `margin` are coarse hand-chosen grids. The per-case oracle over
  this grid (1.4887 at four IDs, 1.4027 at sixteen) bounds what the grid contains,
  not what the permitted path set admits.
- Everything is expected and realized **directional link utilization** under a
  model with no queues, no congestion control and equal capacities. Utilization
  is placement of offered demand, not throughput or loss.
- Worst restricted-LP certificate residual across 2,304 solves is 3.33e-16
  against the 1e-7 tolerance; worst quantization error is 1.22e-4.
- No VM, Linux, VPP or Holo behavior was exercised and no routing decision
  changed. A per-destination weighted FIB is the only object installed.

## Artifacts, reproduction and verification

Raw requests and observations are 1.8 GiB and 78 MiB for this grid and stay in the
run directory at `target/allocation-selective-v1/`. Their SHA-256 digests are in
`verification.json.gz`, and `check` rebuilds every request from the frozen
origins, so a rerun is verifiable byte-for-byte without shipping the bytes.
Preserve the local run before cleaning `target`.

This grid is 74 weightings per case, so `plan.json` and `report.json` are
multi-megabyte plain JSON and are archived gzipped. `gunzip -c` prints them and
`allocation_oracle.read` decompresses them transparently.

- `plan.json.gz`: the gate/threshold/margin grid, preregistered hypotheses,
  per-weighting quantization, group profiles, risk-set sizes and restricted-LP
  certificate residuals, origin hashes, source/binary identity and revision.
- `solutions/*.json.gz`: the 2,304 restricted min-max certificates.
- `report.json.gz`: per case, weighting, flow count and mode, the expected peak,
  summed variance, near-maximum edge counts and realized peak quantiles; the
  fixed-weighting tables per stratum; and the H1–H4 verdicts with the
  per-threshold and gate-contrast breakdowns.
- `verification.json.gz`: 2,368 request reconstructions, 2,304 certificate
  re-checks, 2,368 observation digests and a byte-identical report replay.

```sh
# Read-only replay. Requires the local run directory.
nix develop -c python3 analysis/allocation_selective.py check target/allocation-selective-v1

# Fresh campaign: 2,304 LP solves, then 2,424,832 realizations.
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python3 analysis/allocation_selective.py plan target/allocation-selective-replay-v1
nix develop -c python3 analysis/allocation_selective.py run target/allocation-selective-replay-v1
nix develop -c python3 analysis/allocation_selective.py analyze target/allocation-selective-replay-v1
nix develop -c python3 analysis/allocation_selective.py check target/allocation-selective-replay-v1

# Focused hermetic check of the risk-set and gating logic.
nix build .#checks.x86_64-linux.allocation-selective --no-link
```

Twelve unit tests cover both gates on hand-computed profiles — including the
light-but-noisy edge the mean gate misses and the envelope catches — state
gating, the reduction of a full risk set to the uniform threshold, the empty
risk set leaving the support untouched, and an unequal-capacity diamond where
gating the harmless branch provably leaves the optimum intact. No Rust changed.
Ruff, the unit tests and the new Nix check pass.

## What this closes, and what it leaves

The "target the peak" idea is closed on this panel, and closed for a
generalizable reason: coarsening only has consequences — good or bad — at states
feeding peak-competitive edges, so selecting for those states cannot buy much.
Combined with the variance study, the practical recipe on this panel remains a
single gentle uniform threshold chosen by the analytic surrogate.

Three variants remain genuinely untested, in decreasing order of promise:

1. **Iterate the gate.** Risk sets here are computed once from the control's
   profile. Recomputing after each coarsening pass targets the peak the
   allocation actually ends up with, not the one it started from.
   **Tested and confirmed** by
   [allocation-iterated-v1](../allocation-iterated-v1/README.md), which reverses
   this study's refutation at four flow IDs: all twelve chains improve on their
   own first pass, the best iterated weighting reaches 1.5076 against the uniform
   1.5241, and leave-one-case-out selection gives 1.5007 against the variance
   study's 1.5086. At sixteen IDs iteration still does not help. Pass one there
   reproduces this study's overrides exactly, for all 768 chains.
2. **Optimize the surrogate directly** rather than selecting from a grid, via a
   convex-concave or Frank-Wolfe iteration on `max_e(mean_e + k·sd_e)`. The
   grid's per-case oracle already sits 2.3% below its best fixed weighting at
   four IDs, so there is headroom a real optimizer could reach.
3. **Gate by concentration target** instead of by current load: coarsen a state
   when the edge its concentration would push toward probability one is *not* a
   peak-risk edge, steering load away from the maximum rather than merely
   de-randomizing near it.

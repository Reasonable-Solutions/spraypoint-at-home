# Iterated gating: recomputing the risk set every pass, v1

Recomputing the risk set after each coarsening pass **turns the single-pass
refutation into a win at four flow IDs, and leaves it a refutation at sixteen.**
[allocation-selective-v1](../allocation-selective-v1/README.md) gated on the
control's profile once and never cleared the uniform threshold of
[allocation-variance-v1](../allocation-variance-v1/README.md). Iterating clears
it at four IDs by 1.08% on the fitted best and, more importantly, survives the
same leave-one-case-out selection test the variance study used:

| Non-bridge stratum, four IDs | Realized peak / physical optimum |
| --- | ---: |
| Flat min-max control | 1.5572 |
| Best uniform threshold (allocation-variance-v1) | 1.5241 |
| Best single-pass gate (allocation-selective-v1) | 1.5257 |
| **Best iterated gate** (`mean-005-20-p6`) | **1.5076** |
| Surrogate-selected, k = 1.5 transferred | 1.5005 |
| **Surrogate-selected, leave-one-case-out** | **1.5007** (18/24 cases improved) |
| Per-case oracle over this grid | 1.4880 |

The honest headline is the leave-one-out row: **1.5007 against the variance
study's 1.5086** on the identical panel, protocol and validation — a 0.52%
further reduction, and 3.63% below the flat control. Every earlier study in this
chain moved this number by refining *what* to coarsen; this one moves it by
refining *when to stop looking*.

At sixteen IDs, under the declared transferred-k protocol, iteration does not
help: 1.4177 against the variance study's 1.4152. This is a fixed-panel
diagnostic on already inspected fixtures, not a deployable weight design, a
routing-algorithm change, or a throughput measurement.

## Why iterating changes the answer

A pass coarsens, the re-solve concentrates flow, and the peak moves to an edge
the starting profile never flagged. A gate fixed on the control's profile then
keeps spending expected load at the old peak's states while the new peak goes
untouched — which is exactly what the single-pass study measured. Recomputing
the risk set aims each pass at the allocation the previous pass actually
produced.

The mechanism shows up as travel further along the same frontier, not a different
frontier. Against the uniform optimum, the best iterated weighting trades more
expected load for a much lower realization factor:

| Weighting, four IDs | E/A | R/E | R/P | Cases below control |
| --- | ---: | ---: | ---: | ---: |
| Flat min-max control | 1.0000 | 1.4258 | 1.5572 | 0/24 |
| Uniform best, `resolve-10` | 1.0312 | 1.3533 | 1.5241 | 16/24 |
| Single-pass best, `mean-025-10-p1` | 1.0303 | 1.3560 | 1.5257 | 15/24 |
| Iterated, `mean-010-20-p4` | 1.1005 | 1.2585 | 1.5125 | 18/24 |
| Iterated best, `mean-005-20-p6` | 1.1130 | **1.2403** | **1.5076** | 18/24 |

A single pass could not reach R/E = 1.24 at any threshold without paying far more
in expected load: the uniform family needed E/A = 1.31 to get R/E down to 1.09,
and that cost more than it returned. Iteration finds the same variance reduction
at a cheaper support because each pass only removes shares that are still
peak-relevant *given what the previous pass did*.

## Every chain improves on its own first pass, at four IDs

| Chain | p1 | p2 | p4 | p6 | Best pass |
| --- | ---: | ---: | ---: | ---: | ---: |
| `mean-005-10` | 1.5416 | 1.5291 | 1.5194 | **1.5187** | 6 |
| `mean-005-20` | 1.5311 | 1.5165 | 1.5102 | **1.5076** | 6 |
| `mean-010-10` | 1.5283 | 1.5257 | 1.5222 | **1.5215** | 6 |
| `mean-010-20` | 1.5266 | 1.5178 | **1.5125** | 1.5125 | 4 |
| `mean-025-10` | 1.5257 | 1.5233 | **1.5218** | 1.5228 | 4 |
| `mean-025-20` | 1.5319 | 1.5205 | 1.5212 | **1.5178** | 6 |
| `sigma-005-10` | 1.5393 | 1.5309 | 1.5255 | **1.5249** | 6 |
| `sigma-005-20` | 1.5434 | 1.5342 | 1.5268 | **1.5221** | 6 |
| `sigma-010-10` | 1.5354 | 1.5288 | 1.5226 | **1.5207** | 6 |
| `sigma-010-20` | 1.5360 | 1.5204 | **1.5178** | 1.5181 | 4 |
| `sigma-025-10` | 1.5270 | 1.5234 | **1.5197** | 1.5197 | 4 |
| `sigma-025-20` | 1.5328 | 1.5197 | 1.5201 | **1.5176** | 6 |

**12 of 12 chains improve on their first pass**, and eight of them are still
improving at pass six — the realized-pass budget, not a plateau. The optimum is
at the boundary, so a longer budget would plausibly do better; this study does
not measure how much.

At sixteen IDs, 11 of 12 chains still improve on their own first pass, but the
chain whose *first* pass was already best (`mean-025-10`, 1.4355) gets steadily
worse with iteration (1.4359 / 1.4377 / 1.4400). Iteration lifts the weak chains
and erodes the strong one, so the stratum best does not move. With sixteen equal
flows there is little realization loss left to reclaim, and the extra expected
load each pass buys is no longer repaid.

## Selection, validated rather than fitted

The 1.5076 above is a fitted maximum over 48 weightings. The claim that matters
uses the variance study's rule unchanged: pick one weighting per case by
`argmin_w max_e(mean_e + k·sd_e)`, computed from the analytic profile alone with
no realization observed.

| k | R/P, four IDs | Cases below control |
| ---: | ---: | ---: |
| 0.75 | 1.5151 | 15/24 |
| 1.25 | 1.5050 | 17/24 |
| **1.5** (transferred) | **1.5005** | 18/24 |
| 1.75–2.25 | 1.4986 | 18/24 |
| **2.5** (fitted here) | **1.4981** | 18/24 |
| 3.0 | 1.4991 | 18/24 |

The curve is flat from k = 1.5 to 3.0, spanning 0.16%, so the result does not
depend on the choice. **Leave-one-case-out** refits k on the other 23 cases and
applies it to the held-out case: **1.5007**, 18/24 improved, with 23 of 24 folds
selecting k = 2.5. Transferring the variance study's k = 1.5 without refitting
gives 1.5005 — statistically the same answer by a stricter route.

The selection is also sensibly conservative: it picks the flat control for
**6 of 24 cases**, i.e. for a quarter of the panel the analytic profile says not
to coarsen at all. The remaining picks spread across ten different iterated
weightings, mostly at margin 0.05 and passes 1–4.

At sixteen IDs the transferred k gives 1.4177 against the uniform family's 1.4152
— iteration loses. A refit to k = 1.75–2.0 would give 1.4103 and beat it, but
that is a fitted number on this stratum with no held-out validation, and the
declared protocol is transfer. Recorded, not claimed.

The bridge stratum reaches R/P exactly **1.0000** from 1.0245 (four IDs) and
1.0191 (sixteen) under surrogate selection at the transferred k, matching the
per-case oracle, as in both predecessor studies.

## Convergence: monotone, but not always finished in six passes

Support is monotonically non-increasing by construction, and the planner asserts
it: **384 of 384 chains at each flow count are monotone.** Termination is
therefore guaranteed. Reaching it inside the declared budget is not:

| Flow IDs | Chains | Monotone | Fixpoint by pass 6 | 2 | 3 | 4 | 5 | none |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 384 | 384 | 319 | 152 | 70 | 68 | 29 | 65 |
| 16 | 384 | 384 | 318 | 150 | 68 | 70 | 30 | 66 |

About 83% settle by pass six; the remaining 17% are still shrinking when the
budget ends. Combined with eight chains whose best realized pass is six, this is
the study's clearest limitation: the frontier is measured up to a budget, not to
convergence.

## Frozen panel and grid

Exactly the panel of the two predecessor studies: the 32 SprayPoint cases of
[allocation-bound-v1](../allocation-bound-v1/README.md) at four and sixteen flow
IDs per pair, same graphs, pair demands, routing seed, FIBs and sampling
schedules. Only the number of gating passes and the profile each gate reads
change. The 24 non-bridge cases are the headline stratum.

Each pass computes the risk set from the previous allocation's analytic profile,
applies the threshold to gated states **restricted to the surviving support**, and
re-solves the min-max LP on what remains. Ungated states keep their current
support rather than the model's whole arc set, which is what makes the sequence
monotone.

Grid: 2 gates (`mean`, `sigma` at k = 1.5 transferred unchanged) × margin
∈ {0.05, 0.10, 0.25} × τ ∈ {0.10, 0.20} = **12 chains**, each iterated to
**6 passes**, with realizations at passes {1, 2, 4, 6}. With the flat control
that is 49 weightings per case per flow count: **3,136 requests**, **4,608 LP
solves** and **3,211,264 realizations** (512 actual-hash and 512 independent
whole-path draws each). Thresholds 0.30 and margins 0.00/0.50/1.00 were dropped
because the single-pass study showed they never win; that is a declared
restriction of the search, not a measurement.

Four identities are asserted by the planner rather than assumed:

- **Pass one reproduces the single-pass study exactly** — the same surviving
  support *and* the same installed override — for all 768 chains. The iteration
  is a strict extension of that archive, not a reimplementation that agrees.
- Every pass's support is a subset of the previous pass's.
- The control's analytic profile matches the variance study's recorded expected
  peak to a relative 1e-12.
- The envelope k equals the variance study's fitted k and the single-pass
  study's declared k.

Weights remain largest-remainder integers at resolution 65536 with a minimum of
one, so no nexthop is ever removed and every request is a pure reweighting of
the archived FIB, checked by the runner.

## Hypotheses as recorded, and what actually held

- **H1 iteration — confirmed.** 12/12 chains improve on their own pass one at
  four IDs, 11/12 at sixteen.
- **H2 dominance — confirmed at four IDs, refuted at sixteen.** 1.5076 against
  the uniform 1.5241; but at sixteen the stratum best stays at pass one and does
  not clear 1.4353.
- **H3 convergence — partially confirmed.** Monotone in 768/768 chains, so
  termination is guaranteed, but only ~83% reach a fixpoint within six passes.
- **H4 selection — confirmed.** Leave-one-out gives 1.5007 against the variance
  study's 1.5086 on the same protocol, and the transferred k gives 1.5005.

## Bounds

- Four graph fixtures, one routing seed, one traffic seed, one pair assignment.
  Twenty-four cases are four graphs crossed with h, traffic and flow sizes, not
  24 independent topologies. No confidence interval or population claim is made.
- The pass budget binds. Seven of twelve chains are best at pass six and 17% of
  chains have not reached a fixpoint there, so the measured frontier is a lower
  bound on what iterating further would give.
- The grid was narrowed using the single-pass study's outcomes (dropping τ=0.30
  and the extreme margins). That is reuse of prior measurements to bound a search,
  and it means this grid is not an independent exploration of the same space.
- Gains are small in absolute terms: 3.63% below the flat control under
  leave-one-out, of which iteration contributes 0.52 points over the uniform
  rule. The per-case oracle over this grid sits a further 0.85% below.
- Everything is expected and realized **directional link utilization** under a
  model with no queues, no congestion control and equal capacities. Utilization
  is placement of offered demand, not throughput or loss.
- Worst restricted-LP certificate residual across 4,608 solves is 4.44e-16 against the 1e-7
  tolerance, recorded per weighting in the plan.
- No VM, Linux, VPP or Holo behavior was exercised and no routing decision
  changed. A per-destination weighted FIB is the only object installed.

## Artifacts, reproduction and verification

Raw requests and observations stay in the run directory at
`target/allocation-iterated-v1/`; their SHA-256 digests are in
`verification.json.gz`, and `check` rebuilds every request from the frozen
origins, so a rerun is verifiable byte-for-byte without shipping the bytes.
Preserve the local run before cleaning `target`.

This grid is 98 weightings per case, so `plan.json` and `report.json` are
multi-megabyte plain JSON and are archived gzipped. `gunzip -c` prints them and
`allocation_oracle.read` decompresses them transparently.

- `plan.json.gz`: the chain grid, preregistered hypotheses, per-weighting
  quantization and group profiles, per-chain support trajectories and fixpoint
  passes, certificate residuals, origin hashes, source/binary identity, revision.
- `solutions/*.json.gz`: the 3,072 restricted min-max certificates for the
  realized passes.
- `report.json.gz`: per case, weighting, flow count and mode, the expected peak,
  summed variance, near-maximum edge counts and realized peak quantiles; the
  fixed-weighting tables per stratum; convergence counts; per-chain pass
  trajectories; the surrogate sweep, fitted k and leave-one-out folds.
- `verification.json.gz`: 3,136 request reconstructions, 3,072 certificate
  re-checks, 3,136 observation digests, support-trajectory monotonicity checks
  and a byte-identical report replay.

```sh
# Read-only replay. Requires the local run directory.
nix develop -c python3 analysis/allocation_iterated.py check target/allocation-iterated-v1

# Fresh campaign: 4,608 LP solves, then 3,211,264 realizations.
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python3 analysis/allocation_iterated.py plan target/allocation-iterated-replay-v1
nix develop -c python3 analysis/allocation_iterated.py run target/allocation-iterated-replay-v1
nix develop -c python3 analysis/allocation_iterated.py analyze target/allocation-iterated-replay-v1
nix develop -c python3 analysis/allocation_iterated.py check target/allocation-iterated-replay-v1

# Focused hermetic check of the iteration logic.
nix build .#checks.x86_64-linux.allocation-iterated --no-link
```

Ten unit tests cover the reduction of the first pass to the single-pass rule
across every threshold and risk set, the reduction of a full risk set and full
support to the uniform threshold, the requirement that ungated states keep only
their current support, that support never grows for any risk set, that a gated
state keeps its largest *live* share rather than its largest overall, and that
iterating reaches a fixpoint. No Rust changed. Ruff, the unit tests and the new
Nix check pass.

## What this closes, and what remains

The coarsening line now has a validated best recipe on this panel: iterate a
gentle, narrowly gated threshold, and select per case by the analytic
`mean + k·sd` surrogate with k anywhere in 1.5–3.0. That recipe is worth 3.6%
below the flat min-max optimum at four flow IDs under leave-one-out, and nothing
at sixteen equal flows, where the realization loss it attacks has already been
removed by flow granularity.

Two variants remain, and the first is now clearly the cheapest:

1. **Raise the pass budget to convergence.** Eight chains are best at the budget
   edge and 17% never settle. This is a re-run of the existing grid with a larger
   `MAX_PASSES`, no new design, and it directly bounds what iteration is worth.
2. **Optimize the surrogate directly** rather than selecting from a grid, via a
   convex-concave or Frank-Wolfe iteration on `max_e(mean_e + k·sd_e)`. The
   per-case oracle still sits 0.85% below the validated rule, so a real optimizer
   has room — and the iterated gate is now a good initialization for one.

The third variant proposed by the single-pass study — gating by concentration
target rather than by current load — is untouched and unranked.

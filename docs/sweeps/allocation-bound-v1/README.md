# Permitted-path allocation bound, v1

The degree-6 witness now separates **path-set quality from allocation quality**.
For its all-pairs demand, SprayPoint h=2 permits a fractional allocation that
matches the unrestricted physical optimum, even though current hashing gives a
27% higher mean peak than ECMP with equal flows. For permutation demand, ECMP's
shortest-path restriction costs 5× the physical optimum; SprayPoint h=2 costs
1.11×. Neither result implies the current dataplane implements optimal allocation.

## Fixed panel, no new traffic campaign

Reuse all 64 cases from [realization-gap-v1](../realization-gap-v1/README.md):
four graphs (grid16, irregular16, bridge32, regular16 degree6), two demand matrices,
SprayPoint h=1/h=2 with p=2, ℓ=1 and bounded-small-v1, SPF-ECMP/SPF-single, and
equal/80%-elephant flow sizes. Pair demand is skewed by the original frozen
assignment; “equal” means equal-sized flows within a pair, not equal pair demand.
Routing seed 42, matrix seed 909, pair seed 11001 and four flow IDs per pair are
unchanged. The original 512 hash and 512 independent-choice samples per case are
read from their archived integer load vectors, not rerun.

Equal and elephant cases have identical aggregate pair demands and FIBs, so they
share bounds. There are **8 physical LPs + 32 permitted-path LPs = 40 solves**,
not 64 independent topologies. Sixteen zero-traffic calculator replays recover
FIBs and match their original domain-separated BLAKE3 digests. Original Rust
source and executable hashes are checked before freezing the new inputs.

This is a diagnostic on an already inspected panel, not a new held-out validation,
construction-success study, or estimate for an entire topology population.

## What is optimized

Minimize peak full-duplex **directional** utilization. Each direction has the
edge's full capacity; opposite directions do not share a half-duplex budget.
Every pair's aggregate demand must be delivered, but can be split fractionally.
There is no path-length objective, hop bound, queue, or unsplittable-flow constraint.

- **Physical optimum P:** all physical directed edges are available. Routing cost
  does not limit paths in this capacity bound.
- **Permitted optimum A:** only positive-weight choices from the actual FIB are
  available. Preserve `(router, spray|pointing, destination)` states. Traffic starts
  in spray; every fabric transition enters pointing. Never optimize over just a
  union of physical edges, which would admit invalid context recombinations.
  Invalid edges, failed nexthops, missing entries, wrong delivery, and reachable
  state loops are rejected, not quietly removed to improve the optimum.
- **Expected peak E:** maximum expected edge utilization under the existing
  weighted routing choices, from the archived analytic ensemble.
- **Realized mean peak R:** sample mean of the maximum directional utilization,
  separately for actual hashing and the independent whole-path reference.

The multiplicative decomposition is:

```text
R / P = (A / P) × (E / A) × (R / E)
        path-set   ideal     finite-flow
        restriction allocation realization
```

`R/E` is not forced to be ≥1: R is a finite sample, and actual hashing need not
have exactly the ideal marginal means. `P ≤ A ≤ E` and `A ≤ every observed peak`
are checked with a relative numerical tolerance. These are fractional analytical
oracles, not deployable group weights, an unsplittable optimum, or a throughput
claim for packets/TCP. A lower optimum does not imply any finer-grained scheduler
can attain it under a reordering budget.

### Compact LP and numerical semantics

Use one commodity per destination. Each source injects its fixed pair demand;
conservation holds at every non-sink state. This aggregation is equivalent to
per-pair fractional path allocation because the remaining permitted choices
depend only on destination and context: a feasible flow can be decomposed back
into source-to-destination paths. Physical circulations may be removed without
increasing any load. Restricted state graphs must be acyclic. No path enumeration
or path-budget truncation is used by the production oracle.

Variables are fractions of total remote demand D, with objective variable
`z = utilization × Cmin / D`. Conservation right-hand sides sum to one; capacity
constraints use `capacity / Cmin`. Convert back with `U = z × D / Cmin`.

The pinned Nix environment supplies SciPy 1.18.0 and its bundled HiGHS dual
simplex solver. Ordered matrices, a fixed pivot strategy, seed zero and one solver
thread are recorded in the plan. HiGHS-specific controls are forwarded by SciPy;
the LP uses its documented primal/dual tolerances and marginal outputs.
See [SciPy's solver documentation](https://docs.scipy.org/doc/scipy/reference/optimize.linprog-highs-ds.html).

Each solution retains all primal transition flows, objective, equality duals,
capacity duals, and lower-bound duals. Independent reconstruction checks
conservation, capacities, nonnegativity, dual signs/stationarity, complementarity,
and the primal-dual gap. Solver feasibility tolerances are 1e-9; certificate
acceptance is 1e-7 in normalized units. This is a **numerical LP optimum with
checked residuals**, not an exact rational proof. Maximum observed certificate
residual across the 40 solves: **2.22e-16**.

## Results on the degree-6 witness

Factors below use equal-sized flows. Lower is better, except that the finite
sample realization factor is descriptive rather than a guaranteed lower bound.

| Demand | Routing | A/P: path-set restriction | E/A: ideal allocation | R/E: realization | R/P: total |
| --- | --- | ---: | ---: | ---: | ---: |
| All-pairs | SprayPoint h=2 | 1.000 | 2.022 | 1.363 | 2.756 |
| All-pairs | ECMP | 1.581 | 1.204 | 1.139 | 2.167 |
| Permutation | SprayPoint h=2 | 1.111 | 1.709 | 2.001 | 3.799 |
| Permutation | ECMP | 5.000 | 1.000 | 1.001 | 5.005 |

On all-pairs, SprayPoint's permitted optimum is **0.633× ECMP's**, but its current
mean peak is **1.272× ECMP's**. The path set can support better allocation for this
objective; the current weighted choices and their finite-flow realization do
not recover it. This does not say detours are free: total hop work is not the LP
objective, and optimal allocation can select a very different mixture of paths.

On permutation, SprayPoint's permitted optimum is **0.222× ECMP's** and its equal-
flow mean peak is **0.759× ECMP's**. With elephant flows, the *same* FIB, pair
demands and bounds give SprayPoint a mean peak **1.026× ECMP's**: the advantage
flips sign. SprayPoint's realization factor changes from **2.001 to 2.703**, while
its 1.111 path-set and 1.709 ideal-allocation factors stay fixed. The joint sampler
has a similar effect; this is not evidence that a hash-specific defect caused it.

Across the eight unique graph/matrix combinations, h=2's permitted optimum matches
the physical bound in **7/8** cases, h=1 in **5/8**, ECMP in **4/8**, and SPF-single
in **2/8** (relative tolerance 1e-7). These selected-case counts are not population
success rates. The bridge is a useful negative control: all strategies reach the
same unavoidable physical bottleneck bound. Path diversity cannot remove it.

## Artifacts and verification

- `plan.json`: frozen case metadata, pair demands, original-input checksums,
  implementation revision/source hashes, solver configuration and model mapping.
- `fibs/*.json.gz`: original-order FIB JSON, matching the archived BLAKE3 digests.
- `models/*.json.gz`: canonical state transitions, directed capacities, rational
  supplies and normalization. SHA-256-addressed; gzip timestamp zero.
- `solutions/*.json.gz`: complete numerical primal/dual certificates per model.
- `report.json`: machine-readable per-case bounds, factors, and both realization
  summaries, joining cases to model IDs.
- `verification.json`: checksums, 128 case/scope model reconstructions, 40 checked
  certificates, 65,536 archived sample checks, byte-identical report reconstruction.

The original requests and samples remain in `../realization-gap-v1/`; their bytes
are checksummed, not duplicated. No Rust, Linux, VPP, or routing behavior changed.

```sh
# Read-only replay of archived inputs/certificates/report; no LP or traffic rerun.
nix develop -c python analysis/allocation_oracle.py check docs/sweeps/allocation-bound-v1

# Fresh numerical replication into a new directory, if deliberately desired.
# Uses the calculator executable identified by the original realization plan.
nix develop -c python analysis/allocation_oracle.py plan target/allocation-bound-replay-v1
nix develop -c python analysis/allocation_oracle.py run target/allocation-bound-replay-v1
nix develop -c python analysis/allocation_oracle.py check target/allocation-bound-replay-v1

# Focused hermetic check, independent of the archived panel and calculator.
nix build .#checks.x86_64-linux.allocation-oracle --no-link
```

Seven unit tests include 24 independently enumerated per-pair path-LP comparisons
on seeded tiny graphs, hand-verifiable line/diamond/bottleneck cases, asymmetric
capacity splitting, context preservation, failure versus routing-error handling,
scaling, ordering, byte-identical solver replay, and rejection of a corrupted
certificate. The dedicated Nix check passed. No VM suite or broader traffic sweep
was run: those would not validate a new boundary here.

## Next question

The [roadmap](../small-v1/next-research.md) now explicitly includes the **joint
edge-load distribution and distribution of its maximum**. Use the existing
whole-vector samples to distinguish dependence from marginal-only peak models,
then predeclare validation graphs before claiming predictive or tail calibration.
Optimal path-set capacity is now separated from realization losses; it does not
resolve how to predict the latter or realize the oracle in a real dataplane.

Follow-up completed: the [installed-optimum study](../allocation-weights-v1/README.md)
installs these certificates as integer group weights on the same panel. The
ideal-allocation factor goes to one and mean peaks fall in 30/32 SprayPoint
cases, but the finite-flow realization factor grows where the optimum is flat.

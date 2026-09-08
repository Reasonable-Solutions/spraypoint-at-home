# Unsplittable-flow oracle over the permitted path set, v1

The excess of realized over expected peak is a **placement** problem, not a
discreteness problem. For equal flows, the best deterministic assignment of
each flow to one permitted path, D, sits within 5.5% of the fractional permitted
optimum A at four IDs per pair and within 2.2% at sixteen. The hash realizations
sit far above D: 73% above with the calculated weights and 26 to 28% above with
any LP or QP weighting at four IDs. Elephants are the exception: the 80% flow
cannot be split, so D/A is 1.22 to 1.26 across the panel and 3.6 on the degree-6
permutation witness. Across the 24 non-bridge SprayPoint cases, geometric means:

| Flows | IDs | D/A, best placement | Pair-level D/A | R/D, calculated | R/D, min-max | R/D, hop-minimal | R/D, quadratic |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Equal | 4 | 1.055–1.057 | 1.39 | 1.732 | 1.277 | 1.257 | 1.259 |
| Equal | 16 | 1.022 | 1.39 | 1.601 | 1.162 | 1.151 | 1.148 |
| Elephant | 4 | 1.215–1.257 | 1.39 | 1.657 | 1.198 | 1.169 | 1.191 |
| Elephant | 16 | 1.215–1.257 | 1.39 | 1.653 | 1.190 | 1.162 | 1.181 |

D/A ranges bracket the true optimum between the solver's dual bound and its
incumbent where a solve hit the time limit. Pair-level assignment routes each
pair's whole demand on one path and does not depend on flow count. R is the
archived mean realized peak of the named weighting under actual hashing.

The best of 512 hash draws is a useful second number: with the min-max weights
it lands within 6% of the oracle (geometric mean 1.065 at four IDs, 1.060 at
sixteen), with the calculated weights within 28%. Random placement finds
near-optimal assignments occasionally; it just does not find them on average.

This is an analytical bound on already inspected fixtures. A per-flow assignment
is not installable in the per-destination FIB, and no routing or traffic ran.

## The degree-6 witness

SprayPoint h=2, permutation, actual hash. A/P = 1.111; 168 permitted paths.

| Flows, IDs | D/A | R/D calculated | R/D min-max | R/D hop-minimal | Best draw / D, min-max |
| --- | ---: | ---: | ---: | ---: | ---: |
| Equal, 4 | 1.125 | 3.039 | 2.534 | 2.483 | 1.231 |
| Equal, 16 | 1.125 | 2.148 | 1.703 | 1.665 | 1.250 |
| Elephant, 4 | 3.600 | 1.283 | 1.141 | 1.124 | 1.000 |
| Elephant, 16 | 3.600 | 1.270 | 1.122 | 1.107 | 1.033 |

Pair-level D/A is 4.5: a heavy pair carrying 27% of all demand on one path. For
the equal-flow case the LP weightings' mean realization is 2.5 times the best
achievable placement, and even the best of 512 draws is 23% above it. For the
elephant case the discrete floor is 3.6 times the fractional bound and the hash
already lands within 12 to 14% of that floor; the best draw hits it exactly.
On all-pairs (A/P = 1, 2,562 paths) equal flows have D = A at sixteen IDs and
the realizations sit 1.27 to 2.27 times above it.

## What was solved

The 64 frozen cases at four and sixteen IDs, on the archived FIBs and pair
demands. For each case the permitted path set is enumerated exactly from the
FIB (16 to 8,012 complete paths per case, no truncation). Flows of one pair with
equal demand are interchangeable, so the MILP has one integer count per class
and permitted path, one continuous peak variable, class-count equalities and a
capacity row per directed edge; pair-level assignment uses one class per pair.
There are **192 solves**: flow-level at both counts and pair-level once.
HiGHS branch-and-bound through the pinned SciPy, 60 s or a 0.1% relative gap per
solve. 178 solves are exact; 14 stopped at the time limit, all grid or degree-6
all-pairs instances, with gaps up to 0.7% at flow level and 33% at pair level.
Every incumbent is recomputed exactly in rational arithmetic; dual bounds are
the solver's and are not independently certified. ECMP's discrete optimum equals
its fractional optimum in every case, and SPF-single is deterministic with
D = E = R.

## What this closes and what it opens

With this study the allocation line is decomposed end to end on this panel:
the permitted path set costs almost nothing (A/P near 1 for h=2), weights
recover the fractional optimum (E/A to 1), discreteness costs a few percent for
equal flows, and random hash placement costs 15 to 30% above the best placement
under LP weights and 60 to 75% under the calculated weights. Optimizing expected
loads was worth about 25% of peak; deliberate placement would be worth another
15 to 30%; nothing except splitting the elephant moves the elephant cases.

Two placement mechanisms are now testable without changing the forwarding model:

- **Hash-seed selection.** The archived draws already show the best of 512 seeds
  within 6% of the oracle. The order statistics of those draws give the expected
  best-of-k for any k, so the question of how many candidate seeds a controller
  would need is answerable from the archive alone.
- **Per-flow placement** is the oracle itself and needs per-flow forwarding state,
  which the FIB does not have; it is the model extension the elephant question
  also needs.

## Artifacts, reproduction and verification

- [plan.json](plan.json): solver settings, per-solve status, gap, seconds, path
  and column counts, optimum and dual bound, origin hashes for all five source
  archives, source identity and revision.
- `solutions/*.json.gz`: 192 incumbents with assignments, classes, columns and
  per-pair path counts.
- [report.json](report.json): per-case discrete gaps with brackets, pair-level
  gaps, placement gaps and best-draw ratios for each archived weighting, and
  stratum geometric means. [verification.json](verification.json): checksums,
  192 exact incumbent recomputations and byte-identical report replay.

```sh
# Read-only replay: re-enumerates every permitted path set, recomputes every
# incumbent exactly, and re-derives the report from the archives.
nix develop -c python analysis/unsplittable_oracle.py check docs/sweeps/unsplittable-oracle-v1

# Fresh solve into a new directory; resumable, no traffic simulation.
nix develop -c python analysis/unsplittable_oracle.py plan target/unsplittable-oracle-replay-v1
nix develop -c python analysis/unsplittable_oracle.py analyze target/unsplittable-oracle-replay-v1 \
  --result target/unsplittable-oracle-replay-v1/report.json
nix develop -c python analysis/unsplittable_oracle.py check target/unsplittable-oracle-replay-v1

# Focused hermetic check, including the diamond oracle test.
nix build .#checks.x86_64-linux.allocation-weights --no-link
```

A unit test on a diamond recovers fractional 1.5, unsplittable 2 and pair-level
3 for three unit flows, closes the gap with four flows, pins a 12-unit elephant,
and rejects a corrupted assignment. Branch-and-bound is not guaranteed to
reproduce byte-identically across HiGHS builds; the check recomputes incumbents
rather than re-solving. No Rust changed, no VM suite ran, and no source campaign
was rerun. The plan was driven in resumable chunks after external watchdog
interruptions; every solution file is verified before reuse.

# Explaining the expected-to-realized peak gap

Completed 2026-09-08. A fixed-panel diagnostic following the
[routing-variance study](../routing-variance-v1/README.md), not another fitted
predictor or a new routing policy.

## Main finding

Large peak inflation appears under **both the actual hash and a separate ideal
whole-path sampler**. On this panel, a large gap need not indicate a defect in
the hash: taking the maximum across random, correlated edge loads can create it
even when marginal means and variances are modeled well.

The clearest matched case is the 16-router degree-6 regular graph, SprayPoint
h=2, permutation traffic, four flow IDs per pair:

| Within-pair flow sizes | Actual mean peak / max expected load | Ideal-sampler mean peak / max expected load | Actual maximum excludes expected peak edge |
|---|---:|---:|---:|
| Equal | 2.0007 | 2.0057 | 85.55% |
| One 80%-elephant | 2.7034 | 2.7332 | 88.67% |

These cases have the same FIB, flow identities and **exact normalized pair
demands**. Expected edge means agree to floating-point precision. The top-two
expected gap is 1.266%, with two edges within 95% of the maximum in both cases.
Changing flow sizes multiplies summed ideal routing variance by 2.6133 while
leaving the expected profile unchanged. Therefore peak flatness alone cannot
explain their different realization gaps.

Moreover, the realized tied-max set lies entirely **outside those two 95% edges**
in 75.78% of equal-flow runs and 78.71% of elephant runs. Looking only at a few
nearly tied expected peaks can miss less-loaded but sufficiently noisy competitors.
The full joint sampler still includes every edge. This is a selected diagnostic
example, not an independently held-out discovery claim.

The normalized elephant-case decomposition is:

```
total mean-peak gap       +170.34%
empirical mean shift       -2.07%
maximum-taking effect    +172.41%
```

The corresponding ideal-sampler maximum-taking effect is +174.22%. The small
negative mean shift is a finite-sample observation, not proof of systematic
underloading by the hash. The matched evidence is saved in
[matched-witness.json](matched-witness.json), with both complete case summaries
and replay requests in the archive.

## How broadly does this hold here?

All 64 cases constructed successfully and delivered all demand in all **65,536
network realizations**. Across the 48 cases with nonzero analytic edge variance:

- Actual summed empirical variance / summed ideal variance ranges from 0.9374
  to 1.0287, with median 0.9976.
- Wasserstein distance between actual and ideal-sampler peak distributions,
  divided by the maximum expected load, has median 0.00635 and maximum 0.04685.
- No analytic zero-variance edge varied in either sampling mode.

These are descriptive checks, not evidence that every edge's distribution is
identical. Individual normalized edge-mean errors reach 0.0887; all edge-level
statistics are retained. Finite sampling affects both sets of estimates.

The bridge control behaves very differently. With h=2/all-pairs/equal flows,
the mean actual peak is 1.00041 times the expected peak, the busiest edge never
changes, and the observed maximum-taking effect is zero. The ideal sampler gives
0.99987 times expectation and the same zero maximum-taking effect. Both directions
of every physical link remain in the measurements.

No universal relationship between graph family, flatness and realization error
is inferred. This study intentionally investigates fixed cases deeply instead of
claiming generalization across graphs. SPF-ECMP and SPF-single results, h=1/2,
both matrices and both size treatments are all retained in [report.json](report.json).

## Models and metric definitions

The actual mode uses the simulator's unchanged flow hash. The independent mode
uses versioned BLAKE3 counter draws, domain-separated by master seed, replicate,
source/destination/flow ID, router, context and rejection counter. Unbiased
weighted tickets use rejection sampling; the counter does not include demand.
The sampler is reproducible Monte Carlo, not true nondeterministic randomness
or the exact distribution of the current flow hash.

Both modes traverse the **same declarative FIB through the same simulator
walker**, including ingress contexts, weight selection, delivery, failure and
loop checks. Whole-path sampling preserves dependence among edges on a flow's
path. It does not independently draw an unrelated load for each edge. Each
request calculates its FIB once and reuses it for both modes and all replicates.
No allowed-path enumeration is done in the campaign runner.

Let U_e and V_e be the analytic utilization mean and independent-flow variance
already established by the traversal-moment implementation. Define M=max_e U_e.
The expected profile is sorted by decreasing U_e, with stable edge-index ties.

- Rank-k gaps are `(M-U_k)/M` for k=2,4,8; nonexistent ranks are null.
- Near-max sets use U_e >= t M for t=0.99,0.95,0.90. Within each set, probabilities
  are its normalized expected loads; entropy is `-sum p ln p`, effective count
  is `exp(entropy)`. Counts are always reported alongside entropy.
- Empirical edge variances and top-eight covariance use denominator N−1. The
  eight covariance edges are selected from expected loads before sampling.
- Median and p95 use nearest-rank quantiles over 512 realizations.
- Actual ties use exact integer-load/capacity cross-products. The lowest stable
  edge index represents a tie for winner counts/entropy, but every tied-max set
  and its frequency are also retained.
- Expected ties use equality of the analytic floating values. A separate
  relative-1e-12 tie-set sensitivity result avoids hiding rounding sensitivity.
- Peak-set exclusion means the two tied-max sets have **no common edge**. It
  does not count a shared maximum as a peak switch.
- Wasserstein distance is the mean absolute difference between sorted peaks
  from the two equally sized samples, divided by M.

For each mode, the reported normalized identity is:

```
(mean_r max_e L_re - M)/M
  = (max_e mean_r L_re - M)/M
  + (mean_r max_e L_re - max_e mean_r L_re)/M
```

The last term is the finite-sample maximum-taking effect and is nonnegative up
to roundoff. The first includes sampling noise and possible mean mismatch; it
must not automatically be called hash bias. Paired SprayPoint/baseline ratios
use matching replicate indices, with winner/tie tolerance 1e-12 around ratio 1.
These ratios measure capacity-normalized load, not TCP throughput or queue loss.

## Frozen panel

Exact archived graphs are reused and their full digests verified:

- Grid16 `fe5a5cbf…`, irregular16 `ef1db65c…`, bridge32 `29c2f878…` from
  `routing-variance-v1`.
- Degree-6 regular16 `56720461…` from `ensemble-holdout-v1`.

Every graph runs all-pairs/permutation × equal/80%-elephant × SprayPoint h=1/2,
SPF-ECMP and SPF-single. Four IDs per pair; routing seed 42, matrix seed 909,
pair assignment 11001, size seed 12345. SprayPoint remains `bounded-small-v1`,
p=2 and ℓ=1. Capacities and costs remain uniform; graphs are intact. The pair
assignment was previously inspected and is intentionally reused for diagnosis.

Hash seeds are 2000000–2000511. Independent master seed is 424242 and replicate
indices are 0–511. There are no fitted models, adaptive sample counts, replacement
fixtures or post-result feature selection. Seeds are repeated measurements within
cases, not independent graph samples. Unsupported construction would remain an
explicit header with no fabricated load samples; none occurred in this panel.

## Interfaces, reproduction and archive

`spraypoint-experiments realization REQUEST.json` takes version 1, an existing
replayable `case`, and a `sampling` list. Each sampling entry contains `mode`
(`hash` or `independent`), `master_seed` (zero in hash mode), and explicit `seeds`
(hash seeds or replicate indices). Flow and schedule order is canonicalized.
Duplicate modes/seeds, empty traffic and failed physical state are rejected.

JSONL output begins with a header containing case/graph/FIB identities, analytic
edge moments, integer offered demand, rational normalization and any unsupported
construction error. Each sample contains its mode/seed, integer directed-edge
loads, delivered demand and hop-demand work. Unexpected forwarding failures
include the case digest, mode, seed, flow and trace in the error.

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/realization_gap.py plan target/gap-replay
nix develop -c python analysis/realization_gap.py run target/gap-replay
nix develop -c python analysis/realization_gap.py analyze target/gap-replay \
  --result target/gap-replay/report.json
nix develop -c python analysis/check_realization_reference.py target/gap-replay
```

Use a fresh directory. `run` resumes checksum-verified checkpoints without tracing
again. Existing incomplete output is not silently overwritten. Plans pin all
requests, source and binary identities; later revisions can change provenance
metadata even when the measurement bytes reproduce.

The archive contains 64 compressed requests and 64 compressed observation shards,
with deterministic gzip timestamps, 64 case summaries and four comparison shards.
Every observation vector follows its header's `(link,from,to)` edge order and
uses raw integer demand; the rational scale is stored once. [report.json](report.json)
indexes the shards. Reconstruct comparisons in the listed order and restore
winner-count keys to integers before canonical serialization to recover the
original report bytes. `analysis/archive_realization.py export|verify SOURCE OUTPUT`
implements this and checks all inputs, compression and outputs; verification
expects a second analysis saved as `replay-report.json` in SOURCE.

The full local study is in `target/realization-gap-v1/`. [verification.json](verification.json)
records checksums and evidence. The matched witness refers to archived request
and summary names; it requires no external database.

## Verification and boundaries

- Four new realization tests cover exhaustive four-flow diamond combinations,
  exact moments/negative covariance/maxima, the shared bottleneck, unequal
  weights, invalid selectors, default-hash parity, finite-sample moment checks,
  schedule/input ordering and counter-sampler determinism.
- Tiny sampler checks use a predeclared six-standard-error mean band and 25%
  variance band; campaign discrepancies are retained as findings, not discarded.
- Seven ensemble and five weighted tests passed, as did the simulator suite,
  including its unchanged golden digest, loop/failure and property tests.
- Three Python tests check shape, exact capacity ties, covariance/decomposition
  and deterministic compression. Formatting, Clippy and release build passed.
- Independent Fraction enumeration of 2,474 paths checks four case profiles;
  maximum absolute error is 1.09e-18. Eight full-case hash replays reproduce every
  integer edge load. One complete 1,024-realization request replays byte-for-byte.
- The previous 448-row variance shard is byte-identical. Analysis replay,
  checkpoint resume and reconstruction of all 65,536 realizations passed.

Only a direct dependency on the already-pinned BLAKE3 crate was added; no dependency
versions were refreshed. No VM tests, policy changes, allocation optimizer,
flowlets, failures or capacity/metric experiments were introduced.

The next distinct question remains the allocation bound: how much loss is inherent
to the permitted path set versus this finite-flow realization? This study does
not compute that optimum, nor establish a universal peak-inflation predictor.

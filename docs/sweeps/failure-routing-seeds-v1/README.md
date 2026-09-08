# Routing-seed replication after failures

Cross routing seeds with the exact graph/failure/traffic panel from
[failure-replication-v1](../failure-replication-v1/README.md). Only the SprayPoint
construction seed changes. There is no new graph selection, parameter tuning,
traffic generation or allocation policy.

## Frozen protocol and reuse

Routing seeds: **620001 (archived anchor), 13000001, 13000002, 13000003**.
All eight graphs and 32 connectivity-preserving failures remain unchanged.
Keep p=2, h=1/h=2, ℓ=1, bounded-small-v1 and intact design degree; retain both
traffic matrices, equal/elephant within-pair sizes and exact surviving demands.
Every new Case must equal its archived source with only `routing_seed` replaced.

Each supported state uses the same 128 actual-hash seeds and 128 independent
whole-path reference indices as the source campaign. This common schedule holds
finite-flow realization inputs fixed as well as possible while changing the FIB.
No routing seed is selected or replaced using outcomes. Four fixed seeds are a
bounded sensitivity panel, not an estimate of universal construction probability
or a search for the best seed.

The archive reuses:

- All 512 source matched pairs, including the anchor SprayPoint cases and both
  SPF baselines, with their 262,144 recorded realizations.
- All 560 previously certified LP models/solutions, copied into a private cache.
  Identical models are not solved again, including physical models that cannot
  depend on the routing seed.

SPF routes do not use the SprayPoint construction seed: the Rust calculator
dispatches SPF directly to the shortest-path workspace. SPF rows are therefore
reused, not rerun or cloned for every routing seed. Each new SprayPoint row maps
explicitly to its original matched SPF-ECMP baseline. SPF-single remains in the
combined result for further comparisons.

The new work is **768 SprayPoint matched pairs**, at most **393,216 new
realizations**. Including reuse, the result contains 1,280 matched pairs; the
SprayPoint seed crossing itself contains 1,024 pairs: 256 fixed-input cells ×
four seeds. These repeated configurations are not 1,024 independent graphs.

The source archive is checked against its verified manifest and remains read-only.
The new archive references its anchor FIB/load artifacts instead of duplicating
them; inherited rows carry `reused: true` and an explicit repository-relative
`artifact_root`. Reproduction therefore requires both archives. The source
manifest and its hash are part of the new provenance chain.

## Scores and denominators

For each fixed graph × h × matrix × size × physical-failure cell, preserve each
seed's construction status and before/after:

- Expected peak / ECMP expected peak.
- Actual-hash mean peak / matched ECMP actual-hash mean peak.
- Reference-sampler mean peak / matched ECMP reference mean peak.
- Permitted-path fractional optimum / unrestricted physical optimum.

The full per-state cost/concentration decomposition, raw loads, FIBs and
allocation certificates remain available through the reports and source archive.
`summary.json.gz` reports the mean, minimum, maximum and population-denominator
standard deviation across the finite seed panel. It keeps before/after and
actual/reference modes separate.

A **robust win within this seed panel** requires every requested seed to construct
successfully and beat ECMP. It is not a theorem about every possible seed.
Mixed outcomes mean some supported seeds win and others do not. An unsupported
seed cannot become a robust win, is not imputed as zero utilization, and is not
silently removed from requested-support denominators.

Family × h × matrix × size × failure-kind × selection-rule strata give each
graph equal weight. Means of seed means and mean seed SDs use complete graphs,
with the number of complete graphs explicit. Partially supported cells still
retain their conditional per-seed statistics; no cross-stratum pooling masks
missing support. Hash draws are not extra graph or routing-seed replicates.

Construction counts are deduplicated independently of performance cells. Traffic
matrix and flow sizes do not change a calculation; the two intact edge-failure
comparators also have identical inputs. Different node-failure comparators omit
different host prefixes and remain distinct. The default crossing has **448
distinct construction-input configurations**, each required to yield consistent
status and FIB digest across its repeated measurements. This is whole-calculation
support, not per-destination attachment probability.

Numeric ratio comparisons inherit a relative 1e-9 tie tolerance, not a statistical
equivalence margin. Seed SD of analytic expected ratios is exact for these
selected deterministic constructions, up to floating arithmetic. Seed SD of
sampled realized means also contains finite-sampling effects; the shared hash/
reference schedule does not make it an unbiased estimate of latent seed variance.
No tail calibration, significance or family/size causal claim is made.

## Results

All **448 distinct construction-input configurations** succeeded. All 768 new
matched pairs constructed before and after failure and delivered every offered
flow, completing **393,216 new realizations**. The 262,144 anchor/control
realizations were reused, not rerun. This gives 655,360 observations in the
combined dataset, with the reuse distinction explicit.

### H=2 equal-flow permutation benefit survives all four seeds

On the four regular graphs, all **16 graph/failure cells** beat ECMP before and
after failure under every routing seed, in both actual-hash and independent
reference modes. That is 64 failed graph/failure/seed comparisons, not 64
independent graphs. Failed-state actual-hash ratios span **0.690–0.971**; the
largest reference ratio is 0.992. The winning result was not peculiar to the
original anchor seed within this four-seed panel.

For h=2/permutation/equal, the graph-balanced failed-state means and within-cell
seed SDs are:

| Failure stratum | Mean actual-hash ratio to ECMP | Mean within-graph seed SD of that ratio | Graphs winning under all four seeds |
|---|---:|---:|---:|
| High-betweenness edge | 0.8283 | 0.01346 | 4/4 |
| Pseudorandom edge | 0.8367 | 0.00930 | 4/4 |
| High-betweenness router | 0.7881 | 0.01705 | 4/4 |
| Pseudorandom router | 0.7824 | 0.01032 | 4/4 |

These SDs describe four sampled realized means under a common draw schedule;
they are not uncertainty bounds for an unseen routing seed. The corresponding
mean seed SDs of analytic expected ratios are 0.05761, 0.04862, 0.02560 and
0.03841 respectively. Variation in expected peak and variation in the realized
maximum remain different quantities.

### Other wins depend on the construction seed

Counts below are failed regular-graph cells. Each row contains the same 16
graph/failure combinations across four graphs. A mixed cell has winning and
non-winning seeds; numerical comparisons are descriptive, not significance tests.

| Routing / traffic / flow sizes | Wins for seeds 620001 / 13000001 / 13000002 / 13000003 | Cells winning under every seed | Mixed cells |
|---|---|---:|---:|
| h=2 / permutation / equal | 16 / 16 / 16 / 16 | 16 | 0 |
| h=2 / permutation / elephant | 5 / 5 / 5 / 6 | 4 | 2 |
| h=2 / all-pairs / equal | 3 / 0 / 2 / 1 | 0 | 3 |
| h=2 / all-pairs / elephant | 0 / 0 / 0 / 0 | 0 | 0 |
| h=1 / permutation / equal | 13 / 15 / 13 / 16 | 13 | 3 |

A post-hoc illustrative witness is regular-3, edge 26 removed, h=2/all-pairs/equal.
Its actual-hash ratio is **0.968** for the anchor seed but **1.049, 1.010 and
1.012** for the new seeds. All four expected ratios still favor SprayPoint,
and all four permitted-path LPs match the physical optimum. Changing the seed
therefore changes the realized verdict without requiring either construction
failure or an inferior permitted-path bound. The reference mode does not agree
with every near-threshold actual-hash verdict; the archive keeps both.

### The allocation-bound witness is itself seed-sensitive

Revisit regular-0, router 5 removed, h=2/permutation/equal. Its matched physical
optimum remains 0.000853333 before and after, for all seeds. However:

| Routing seed | Permitted / physical optimum, before → after | Change in permitted optimum | Actual-hash / ECMP, before → after |
|---|---:|---:|---:|
| 620001 | 1.1111 → 1.2500 | +12.5% | 0.7135 → 0.7318 |
| 13000001 | 1.2500 → 1.6667 | +33.3% | 0.6852 → 0.7467 |
| 13000002 | 1.2500 → 1.2500 | 0% | 0.6958 → 0.7266 |
| 13000003 | 1.2500 → 1.2500 | 0% | 0.7106 → 0.7370 |

Thus the exact same physical failure causes no extra path-set restriction under
two seeds, but a larger penalty than the anchor's under another. All four still
beat ECMP in realized mean peak. The earlier 12.5% counterexample remains valid;
its magnitude is not a seed-independent property of that topology/failure alone.

### Bottleneck controls stay tied or slightly worse

The bridged-family cases produce no actual-hash SprayPoint wins under any of
these seeds. Equal-flow permutation ratios remain at or very close to 1; h=2's
maximum is 1.00134. Equal-flow all-pairs ratios span 1.02646–1.03368. These are
survivable internal failures with the single bridge retained, not arbitrary
failures of the bottleneck itself.

### Validation and interpretation

All **1,232 numerical LP certificates** passed recomputed primal/dual checks:
560 reused models plus 672 new permitted-path models. The maximum normalized
residual is 1.56e-15, rounded upward, versus the existing 1e-7 threshold. Every
new sample passes delivery, hop-work and node-conservation accounting, with
forwarding choices checked against surviving topology. All 768 new matched
intact calculator replays restore the same output.

The combined report and seed summaries reconstruct byte-identically. All
25 focused unit tests and the Nix check passed, and the prior graph/failure
archive still reconstructs identically after the shared-runner extension.
No Rust algorithm changes, full Rust tests, VM suites, live network operations
or database writes were needed.

The result strengthens the narrow equal-flow permutation finding, while showing
that allocation-bound damage and marginal wins can depend on construction seed.
It does not establish robustness over all seeds or traffic placements. A useful
next independent axis is **traffic-placement replication**, with the routing
seed panel fixed rather than selecting a favorable seed. That study remains
unperformed.

## Reproduction

The [routing-seed runner](../../../analysis/failure_routing_seeds.py) uses the
existing [failure-transfer runner](../../../analysis/failure_transfer.py) for
calculation, flow measurement, calculator restoration and LP verification.
The shared runner now accepts inherited baseline rows; existing campaign
semantics remain unchanged.

`protocol.json` and `selection.json` freeze the crossing before measurement.
`plan.json` records exact source/local inputs, requests, code, binary and JJ
revision hashes. `sources/` contains the reseeded unfailed Cases; `requests/`
contains matched before/after inputs. `observations/` and `fibs/` retain only new
measurements, while `models/` and `solutions/` also contain the copied numerical
cache. `report.json.gz` joins new and reused rows; `summary.json.gz` contains
the seed response and graph-weighted statistics.

`check` reconstructs new results and seed summaries, rechecks every local LP
certificate, and verifies the source archive's checksums. It neither simulates
flows nor solves LPs. All JSON ordering is canonical and gzip mtime is zero.
Calculator restoration is stateless replay of matched intact input, not Linux/
VPP reconciliation, outage timing or distributed control-plane convergence.

```sh
nix develop -c python analysis/failure_routing_seeds.py check docs/sweeps/failure-routing-seeds-v1

# New directory required; --config may specify another explicit seed panel.
nix develop -c python analysis/failure_routing_seeds.py plan target/failure-routing-seeds-replay-v1
nix develop -c python analysis/failure_routing_seeds.py run target/failure-routing-seeds-replay-v1
nix develop -c python analysis/failure_routing_seeds.py check target/failure-routing-seeds-replay-v1

nix build .#checks.x86_64-linux.failure-transfer --no-link
```

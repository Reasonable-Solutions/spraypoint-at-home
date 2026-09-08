# Graph and failure-location replication

Replication of [failure-transfer-v1](../failure-transfer-v1/README.md), using the
same Rust calculators, flow tracer, matched-demand semantics and checked
fractional allocation bounds. This expands topology and failure-location
coverage; it does not tune routing or fit a new performance predictor.

## Frozen design

Eight generated graphs:

- Four 16-router degree-6 regular graphs, seeds 11000000/10/20/30.
- Four 32-router bridged-regular graphs, seeds 11000100/110/120/130. Each graph
  joins two seeded degree-4, 16-router halves by one link. The existing
  generator uses seeds s and s+1 for the halves; the ten-seed spacing avoids
  reusing a half's seed between fixtures. Bridge endpoints have degree 5.

All graphs are non-isomorphic within this panel and to the eight distinct
fixtures in maximum-holdout-v1 and realization-gap-v1. This novelty check is not
a census of every graph ever used in the project. Grids are not randomized by
changing a generator seed; the original grid witness remains a reference case,
not a new independent replicate. The prior physically disconnected controls are
also retained in the old archive without rerunning them.

For **each graph and each failure kind** (edge, router):

1. Enumerate targets whose removal preserves whole-graph connectedness.
2. Select the eligible target with highest unweighted undirected betweenness,
   using 12-decimal tie buckets then minimum stable ID.
3. Select another eligible target by minimum domain-separated SHA256 rank of
   `[failure_seed, kind, ID]`, with stable-ID tie breaking.

The second selection is deterministic pseudorandom sampling among the remaining
eligible targets, not another maximum-centrality target. Preserve the complete
eligibility lists, betweenness scores and excluded disconnecting IDs. Too few
eligible targets or an isomorphic generated fixture aborts planning; neither
silently triggers replacement. Selection is based only on physical topology.

This is **32 connectivity-preserving physical failures**, with high-centrality
and pseudorandom strata kept separate. It does not estimate the prevalence of
disconnection under arbitrary failures. In particular, the bridge and its two
endpoint routers are excluded from the bottleneck performance stratum.

Every graph/failure crosses four routing configurations (SPF-single, SPF-ECMP,
SprayPoint h=1 and h=2), two traffic matrices (all-pairs, permutation), and two
within-pair flow-size treatments (equal, 80%-elephant), for **512 before/after
pairs and 1,024 state rows**. SprayPoint remains p=2, ℓ=1, bounded-small-v1.
Design degree is the intact graph's maximum degree and is not retuned after
failure. There are four flow IDs per pair, with the established skewed pair-demand
treatment. Equal sizes do not mean equal demand between endpoint pairs.

Routing seed 620001, traffic seed 630001, pair seed 640001 and size seed 650001
are fixed throughout. The Rust weighted-case generator produces the traffic;
Python does not recreate routing or flow decisions. Size treatments must retain
identical flow identities and normalized aggregate pair demands. Router failures
remove failed-endpoint flows and host prefixes from both cases, without changing
surviving flows or normalization; the intact router remains available for transit.

Each supported state receives 128 actual-hash and 128 independent whole-path
reference draws: **at most 262,144 realizations**. Hash seeds are
12100000–12100127; reference indices 12200000–12200127 use master 12300001.
Schedules are common across cases and matched states, not independent graph
replicates. No parameters, seeds, failure targets or budgets are selected from
performance outcomes.

## Questions and measurements

Keep distinct:

- Expected peak `max E[edge utilization]` and sample mean realized peak
  `E[max edge utilization]`, the latter estimated separately in each mode.
- Absolute failed/intact peak ratio and relative-to-ECMP failed/intact ratio.
- Expected capacity cost (sum of directional expected utilizations), peak share
  (peak divided by that sum), and conventional peak/mean concentration. The
  direction-count correction is retained when edges disappear.
- Physical fractional optimum, permitted-FIB fractional optimum, expected
  allocation, and finite-flow realization. The permitted LP preserves the
  source-spray/fabric-pointing contexts; it is not unconstrained physical routing.

Primary diagnostic questions:

1. Does the permutation advantage survive the selected failures?
2. Does the permitted/physical optimum ratio worsen—path-set damage beyond
   physical capacity loss?
3. Does expected relative improvement fail to become realized relative
   improvement, or does an expected win fail to become a realized win?

Report per-graph values, arithmetic means and ranges **within each family ×
routing × h × matrix × size × failure-kind × selection-rule stratum**. Every
stratum has four graphs, each receiving equal weight. Never count hashes, flows
or repeated traffic treatments as independent topology evidence. Conditional
performance denominators and before/after construction support remain explicit;
unsupported rows are not replaced or scored as a zero load.

Ratio comparisons use relative 1e-9 numerical tie tolerance. This is not a
statistical equivalence margin. With four graphs per family and one routing and
traffic configuration, no population confidence, universal failure-resilience or
extreme-tail claim is made. Family and size differ together in this panel, so it
does not independently identify a network-size effect.

## Results

All **512 matched pairs / 1,024 states** constructed and delivered every offered
flow. The full budget of **262,144 realizations** completed. There were no
unsupported constructions in this panel; that is not a construction-probability
estimate over routing seeds. Every pair reproduced the matched intact calculator
output after the failed case, with the stateless-restoration limitation above.

### Equal-flow permutation benefit replicates; elephant benefit does not uniformly

For regular graphs and h=2, all four graphs win against ECMP before and after
each of the four failure selections, in both actual-hash and reference modes.
Thus all **16 graph/failure combinations** retain the equal-flow advantage—not
16 independent graphs. After-failure actual-hash ratios span 0.713–0.954.

The table gives arithmetic means of per-graph SprayPoint/ECMP realized peak
ratios over four graphs, using actual hashing. Below 1 favors SprayPoint. These
are means of ratios, not ratios of pooled loads; each failure stratum stays
separate. Router rows use their own matched surviving-demand comparator.

| Regular h=2, permutation | Equal: before → after | Elephant: before → after | Elephant after-failure wins |
|---|---:|---:|---:|
| High-betweenness edge | 0.821 → 0.826 | 1.043 → 1.051 | 1/4 |
| Pseudorandom edge | 0.821 → 0.830 | 1.043 → 1.070 | 1/4 |
| High-betweenness router | 0.833 → 0.777 | 1.026 → 1.000 | 2/4 |
| Pseudorandom router | 0.816 → 0.787 | 1.039 → 1.033 | 1/4 |

The near-1 elephant mean in the high-router stratum is 0.9995 before rounding,
not evidence of statistical equivalence or a reliable win. Expected permutation
ratios favor h=2 for all these graph/failure combinations and both size treatments;
realization is what removes the advantage in most elephant cases. The earlier
single regular witness's elephant losses therefore generalize only partially:
some new graph/failure combinations do win.

The h=1 baseline retains equal-flow realized permutation wins in 13/16 failed
graph/failure combinations, versus h=2's 16/16. Both were predeclared treatments;
this is not a parameter-selection experiment.

### Path-set damage replicates beyond the grid witness

For regular/h=2/permutation, the permitted/physical LP ratio worsens for five
of 16 graph/failure combinations: 0/4 high edges, 1/4 pseudorandom edges, 2/4
high routers, and 2/4 pseudorandom routers. The largest relative increase is
13.64% (regular-2, router 2), smaller than the original grid's 50% counterexample.

A particularly useful new witness is
`regular-0-spraypoint-h2-permutation-equal-node5`:

| Quantity | Matched intact | Router 5 removed |
|---|---:|---:|
| Physical fractional optimum | 0.000853333 | 0.000853333 |
| Permitted-FIB fractional optimum | 0.000948148 | 0.001066667 |
| Permitted / physical optimum | 1.111111 | 1.250000 |
| Actual-hash mean peak / ECMP | 0.713475 | 0.731821 |

The physical optimum for this demand matrix is unchanged, yet the permitted-path
optimum worsens **12.5%**. Moreover, expected capacity cost falls **1.35%** while
peak-share concentration rises **20.96%**, increasing expected peak **19.33%**.
The actual-hash mean peak rises only **2.57%**; SprayPoint still beats ECMP.
This separates path-set damage, expected allocation and finite-flow realization
without equating any one of them with loss of all routing benefit.

### Expected wins and realized wins remain different

On regular/h=2/all-pairs/equal, 13/16 failed graph/failure combinations favor
SprayPoint in expectation, but only 3/16 favor it under actual-hash mean peaks.
Ten expected wins are not realized wins. With elephants, all 13 expected wins
fail to become actual-hash wins. These counts repeat four graphs and are
descriptive, not independent significance tests.

This also qualifies the earlier all-pairs story: expected loss to ECMP is not
universal across regular graph instances, although realized all-pairs losses
remain common in this panel. The machine-readable strata separately count
expected relative improvements that fail to become realized relative
improvements, which is a different question from crossing the ECMP win threshold.

### Bottleneck controls mostly tie or slightly lose

For bridged graphs, h=2's permitted-path LP matches the physical optimum before
and after every selected failure, for both matrices. These failures preserve
the single bridge. With equal permutation flows, actual-hash ratios are
1.000–1.00134 before and after: essentially tied on this descriptive scale,
not genuine SprayPoint wins. For equal all-pairs traffic, failed-state ratios
are 1.026–1.034: small SprayPoint losses. No permitted/physical ratio worsens
beyond numerical tolerance in these bottleneck cases.

The surviving bottleneck constrains the offered traffic in ways the regular
graphs do not. This does not establish that internal failures or path changes
are irrelevant; it says the min-max allocation measure did not acquire an extra
path-set penalty in these selected cases.

### Verification and scope

All **560 distinct LP models** (112 physical, 448 permitted) pass independently
recomputed primal/dual certificate checks. The maximum normalized residual is
8.89e-16, rounded upward, versus the existing 1e-7 threshold. Simulated samples
pass delivered-demand, hop-work and per-router conservation checks; FIB choices
must refer to valid surviving topology edges. Stored integer vectors and exact
demand scales remain available for independent reanalysis.

The full report and graph-weighted summaries reproduce byte-identically from
the archive, without rerunning traffic or solving LPs. All 17 focused unit tests
and the hermetic Nix check passed. The original failure-transfer-v1 archive also
still reconstructs identically after the shared-runner extension. No Rust
algorithm changes, full Rust suite, VM tests, live networking or database writes
were needed.

The strongest replicated statement is narrow: **equal-flow permutation benefit
survives these regular-graph failures, while path-set damage and allocation/
realization penalties remain separable**. Routing-seed replication, wider graph
populations and traffic-placement replication remain open. Capacity/metric
asymmetry and flowlet scheduling are still separate, unperformed experiments.

## Reproduction and artifacts

The shared [failure-transfer runner](../../../analysis/failure_transfer.py) owns
state measurement and certificate checking. The configurable
[replication runner](../../../analysis/failure_replication.py) adds graph generation,
selection and graph-weighted summaries. Its checked-in default panel is
[failure-replication-v1.json](../../../analysis/failure-replication-v1.json).

`protocol.json` is written before generation, and `selection.json` and `plan.json`
freeze all sources, failure IDs, eligibility, schedules and implementation hashes
before measurement. `graphs/` preserves Rust generator metadata; `sources/` holds
unfailed Cases; `requests/` holds every matched Rust request. `observations/`
retains integer load vectors and analytic edge moments. `fibs/`, `models/` and
`solutions/` contain content-addressed FIBs and numerical LP certificates.
`report.json.gz` is the complete per-case result and `summary.json` the
graph-weighted analysis. Gzip uses mtime=0; JSON ordering is canonical.

`verification.json` checksums the numerical archive and records deterministic
analysis replay. Checking rebuilds selection, matched cases, summaries and LP
models and validates the stored primal/dual certificates. It does not rerun
traffic or solve LPs. Calculator restoration replays the matched intact input;
this is not live dataplane reconciliation or distributed convergence timing.

```sh
# Reconstruct/verify the archived result without running a campaign.
nix develop -c python analysis/failure_replication.py check docs/sweeps/failure-replication-v1

# New directory required. Optional --config supplies another explicit panel.
nix develop -c python analysis/failure_replication.py plan target/failure-replication-replay-v1
nix develop -c python analysis/failure_replication.py run target/failure-replication-replay-v1
nix develop -c python analysis/failure_replication.py check target/failure-replication-replay-v1

# Focused unit check, not the VM or broad Rust suite.
nix build .#checks.x86_64-linux.failure-transfer --no-link
```

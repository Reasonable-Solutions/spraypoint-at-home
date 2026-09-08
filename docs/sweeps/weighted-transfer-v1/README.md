# Topology-family transfer with unequal flow sizes

Completed 2026-09-08, following the
[degree-6 held-out/count study](../ensemble-holdout-v1/README.md).

## Main findings

Neither the permutation advantage nor the benefit of having 16 flow IDs
transfers automatically. With one flow carrying 80% of each pair's demand,
the grids' small average permutation win becomes a loss:

| Family | Supported graphs | Expected permutation peak ratio | Measured: 16 equal flows | Measured: 16 flows, one 80% elephant |
|---|---:|---:|---:|---:|
| Grid | 2/2 | 0.929 | 0.974 | 1.232 |
| Irregular connected-random | 2/2 | 1.049 | 1.086 | 1.270 |
| Bridged regular | 1/2 | 1.058 | 1.058 | 1.068 |
| Clos | 0/2 | — | — | — |

Ratios are SprayPoint / ECMP with `(p,h,ℓ)=(2,2,1)`, `bounded-small-v1`.
Below one favors SprayPoint. Means are conditional on successful construction:
average matched seed/matrix/hash cases within each graph, then equal-weight
supported graphs. Equal-flow rows use one size-seed label; elephant rows average
two independent deterministic assignments of the heavy flow. The expected
profile is identical between size treatments because pair totals are fixed.

Across the five supported graphs, permutation's measured peak ratio changes
from 1.036 to 1.214. Paired absolute peak multipliers are 1.302 for SprayPoint
and 1.121 for ECMP: both get worse, SprayPoint more in these cases. Model error
`abs(ln(measured_ratio / expected_ratio))` rises from 0.074 to 0.242.

This is not a blanket elephant penalty. Bridged topology constrains routing
through its cut, so its relative result changes little. Under all-pairs, the
aggregate relative ratio actually improves slightly, 1.231→1.208, despite
absolute peak multipliers 1.027 for SprayPoint and 1.046 for ECMP. Do not confuse
a better relative ratio with a reduction in absolute load.

All sampled path counts remain unchanged between equal/elephant treatments of
the same graph/FIB/matrix/hash/count. Thus a path-count-only metric cannot detect
the observed size-induced changes in load. This says nothing about optimal
allocation or a size-aware dataplane: neither was implemented.

## A replayable win-to-loss witness

One 4×4-grid case changes from peak ratio **0.652 to 1.193** when only the flow
sizes change. Full replay confirms the SprayPoint calculation and all 256
individual flow paths are identical. The load difference is their weighting,
not a routing or path-set change.

- [Equal-flow Case](witness-equal-case.json)
- [Elephant-flow Case](witness-elephant-case.json)
- [Paired observations and construction outcomes](witness-and-support.json)

This is explicitly an **outcome-selected diagnostic**: the largest relative
ratio increase among tested 16-ID h=2/ECMP grid permutation cases that flip from
a win to a loss. It is not an additional representative sample. Original row
indices for both strategies and both size treatments are retained.

```sh
nix develop -c target/release/spraypoint-experiments replay docs/sweeps/weighted-transfer-v1/witness-equal-case.json
nix develop -c target/release/spraypoint-experiments replay docs/sweeps/weighted-transfer-v1/witness-elephant-case.json
```

## Construction support is a separate result

The complete schedule has 6,912 rows: 5,616 supported and 1,296 unsupported.
All successful measurements deliver all offered demand. Both baselines succeed
on all eight physical graphs. SprayPoint h=1 and h=2 succeed on five graphs
for both recorded routing seeds, but fail on:

- Both Clos fixtures: destination 0 has an outer ring with no inner-ring target.
- The 16-router bridged fixture: the same rejection at destination 3 or 5,
  depending on routing seed.

Failures are retained as calculator errors, not dropped traffic, fabricated
load metrics, or zero performance. These statements concern this fixed policy,
parameterization, labeling and two routing seeds, not impossibility for a whole
topology family. Every distinct construction outcome is in the witness/support
artifact. The 32-router bridge supplies the bridged performance row above.

## Predeclared design and flow semantics

[selection.json](selection.json) was written before generation or routing. The
panel is eight fixtures at n=16/32:

- Grids 4×4 and 4×8.
- Small Clos graphs with 12/28 leaves and four spines; hosts on every router,
  including spines, consistent with the existing graph experiment adapter.
- Bridged degree-4 halves, generator seed 104729. Bridge endpoints have one
  additional edge; the whole graph is not regular.
- Connected-random graphs with target mean degree 4, seed 104729.

These families are outside the degree-6 regular cohort that motivated the
prediction. They are **not globally untouched families**: grid/Clos fixtures
already appeared in the earlier exploratory scale panel. This is a declared
family-transfer experiment, not a claim of a pristine statistical holdout.

Routing seeds are 42/72555; hash seeds 271828–271831. Traffic is all-pairs
(seed 909) and cyclic permutation (909/910), with 1/4/16 flows per pair.
Both SprayPoint h=1/2 and SPF-single/ECMP remain in the raw data and report.
No topology, seed or parameter was replaced based on construction or load.

For k>1, the elephant treatment assigns integer weights `4(k−1)` to one flow
and 1 to each of the other k−1 flows. Exact rational normalization makes the
elephant share 80%, preserves every endpoint-pair total, and keeps total offered
demand at n. The equal treatment has weight 1 on every flow. At k=1 the treatments
are deliberately identical, including flow digests and measured outcomes.

The heavy flow is chosen deterministically from size seed, endpoints and flow
ID using the existing integer mixer and stable tie breaking. Size seeds
12345/67890 are independent inputs from routing, matrix and forwarding-hash
seeds. Hashing itself ignores demand; flow sizes do not select new paths.

For flow shares sᵢ within a pair, the reported effective flow count is
`1 / Σᵢ sᵢ²`. Equal flows give k; one 80% elephant gives
`1 / (0.64 + 0.04/(k−1))`: 1.531 at k=4 and 1.556 at k=16, tending to 1.5625.
This is a demand-concentration measure, **not** a physical path count, independent
sample count, or proven predictor of peak load. At k=16, 6.25% of flows carry
80% of demand within each pair; this is a controlled two-class model, not an
empirically fitted heavy-tail distribution.

## Implementation boundary and measurements

The new `weighted-allocation REQUEST` runner reuses the existing routing
calculator, flow tracer, allowed-path cache and independent-weighted FIB ensemble.
It calculates one FIB per graph/routing strategy/seed, then reuses it across all
counts, hash seeds and flow-size assignments. Expected profiles are cached by
the canonical **exact normalized pair-demand digest**, independent of flow
count and size assignment. There are 64 calculation attempts in the campaign.

Actual loads count directed demand-weighted traversals. Weighted mean hops is
total link demand / delivered demand; the old unweighted flow hop histogram is
not mislabeled as demand-weighted. Observations include actual/expected peak and
capacity work, concentration, pair/flow/FIB/case digests, effective flow count,
sampled path counts and explicit construction errors. The analyzer checks
schedule completeness, exact pair-total identity, fixed forwarding state,
unchanged expected profiles and sampled path counts, delivery and degeneracy.

The expected model remains independent weighted next-hop choice, not an exact
expectation over the actual deterministic hash. Peak expected edge load is not
expected maximum realized load. Paired contrasts report mean per-case ratios
and error differences; separately averaged factors need not multiply. Existing
geometric summaries retain the per-case cost × concentration × realization
identity. No fitted predictor, allocation optimizer or dataplane change is hidden
inside this analysis.

## Reproduction, artifacts and verification

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/weighted_transfer.py plan target/new-weighted
nix develop -c python analysis/weighted_transfer.py run target/new-weighted
nix develop -c python analysis/weighted_transfer.py analyze target/new-weighted --result target/new-weighted/report.json
nix develop -c python analysis/check_weighted_reference.py target/new-weighted
```

Use fresh planning/report paths. Run resumes completed hash-verified checkpoints
only with matching source/binary/input fingerprints. Partial/error files remain
for inspection rather than being overwritten. Analysis reads recorded results
without rerunning traffic.

The complete dataset is retained here: eight exact `observations/*.jsonl` shards,
[requests.json](requests.json), full [panel.json](panel.json), source/input
[plan.json](plan.json), and [report.json](report.json). The report is compact JSON
with identical parsed content to the pretty local report; raw shards are
byte-identical. Local `target/weighted-transfer-v1/` also contains completion
markers and the analysis replay. `weighted-case REQUEST INDEX` reconstructs a
self-contained Case directly from any recorded observation index.

Three focused Rust tests cover exact pair totals/80% share/effective counts,
cached versus full replay, unchanged sampled paths, deterministic output and
invalid size seeds. Two Python tests cover scheduling and conditional graph
weighting. Clippy with warnings denied and Python lint/format checks pass.
The independent reference checks four equal/elephant cases against full replay
and exact Fraction complete-path enumeration (402 paths, zero numerical error
in the compared work and peak). One complete 864-row shard replays byte-identically;
the full analysis replay is also byte-identical. The preserved witness additionally
has identical full flow-path results across its two sizes. See
[verification.json](verification.json) for evidence and artifact hashes.

No VM tests, previous campaign reruns, dependency changes or production routing
changes were needed. This is a bounded family/demand experiment, not measured
packet throughput, failure convergence or a full p×h×ℓ response surface.

## What remains open

Unequal **pair totals** were intentionally held out to isolate within-pair flow
granularity. A next bounded experiment can cross pair-demand skew with flow-size
skew, then test whether effective flow count plus expected concentration predicts
the realization gap on held-out demand assignments. It should retain the bridge
controls and sparse-flow counterexamples, not assume either metric is sufficient.

The [crossed pair/flow-skew study](../demand-cross-v1/README.md) is now complete.
It uses held-out pair assignments and shows that improved average numeric fit
does not imply improved win/loss prediction.

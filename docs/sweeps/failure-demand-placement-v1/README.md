# Demand-placement replication after failures

This is **endpoint-pair demand placement**, not assignment of flows to paths.
It complements the allocation-weight, quadratic and unsplittable-oracle studies:
those hold endpoint demands fixed while changing allocation or bounding its
possibilities. Here the calculated FIB and its weights stay fixed, while the
existing Rust traffic generator changes which endpoint pairs carry heavy demand.
No forwarding override, weight optimization or best-hash-seed selection is used.

## Bounded protocol

The pilot retains all eight graphs and 32 selected connectivity-preserving
failures from [graph/failure replication](../failure-replication-v1/README.md),
and all four routing seeds from
[routing-seed replication](../failure-routing-seeds-v1/README.md).
It tests h=2, p=2, ℓ=1 permutation traffic, with equal and elephant80 flow sizes,
four flow IDs per endpoint pair, and both SPF-ECMP and SPF-single controls.

Pair-assignment seeds are **640001 (archived), 14000001 and 14000002**.
The permutation mapping, endpoint set, flow IDs, within-pair elephant identity,
intact demand multiset, normalization, routing parameters and sampling schedules
do not change. The existing `weighted-case` generator assigns 80% of demand to
`max(floor(pair_count/5), 1)` heavy pairs. Only its `pair_seed` changes.
The archive records the complete generator inputs and generated cases.

For a router failure, demands touching that endpoint are removed from **both**
matched states, without renormalization. Surviving offered demand can therefore
differ between placements. Each placement has freshly measured SPF controls
using exactly the same surviving demands. SPF is not cloned per routing seed.

The planned budget is **768 new matched pairs / 393,216 new realizations**:
128 actual-hash draws and 128 independent whole-path draws per state. Another
384 anchor pairs / 196,608 realizations are reused, explicitly labeled and linked
to their source archive. Compatibility-audit draws are counted separately.

The first question is whether the prior regular-graph h2/equal/permutation benefit
survives relocation of the heavy demands. Elephant traffic and bridged graphs
remain controls. h1, all-pairs, changing permutation mappings, heterogeneous
links and new allocation policies are deferred, not silently covered by this pilot.

## Compatibility and provenance

The intervening work added optional forwarding-weight overrides to the Rust
realization API and additional LP/QP helpers. The old and current binary/source
identities differ. We do not weaken the old campaign drivers' identity checks.
Source review also confirmed that all eight preexisting top-level function/class
definitions in `allocation_bound.py` have unchanged Python ASTs relative to
`c3fa3e3df458d9222a21bc30fa810154e92a49d3`; the seven added LP/QP helpers are not
called by this campaign. The Rust change chooses the original calculated FIB
when the optional `forwarding` field is absent; its `reweighted_from` header
field is then omitted. The dynamic audit below checks that ordinary path.

Before measuring new placements, the new driver verifies both source archives
against their manifests, rejects unreviewed source changes, and compares the
current ordinary (no override) path against every selected archived before/after
input: full analytic header plus the first recorded sample of each mode.
Identical requests are executed once. `compatibility.json.gz` records old/new
identities, changed source hashes, comparison digests and audit counts.
This is a bounded compatibility check, not proof of universal binary equivalence.

The anchor traffic must also be regenerated exactly by Rust. Every new case is
checked to differ only in demand assignment, preserving per-pair flow proportions.
Each new state's construction outcome and FIB digest must match its anchor.
Physical/permitted min-max LPs are built from the **new demands**; certificates
are reused only for identical model digests in the campaign-local cache. They
remain analytical bounds, not installed allocation policies.

## Reproduction and interpretation

From the repository root, inside the pinned development environment:

```sh
nix develop -c python analysis/failure_demand_placement.py plan /tmp/demand-placement-new
nix develop -c python analysis/failure_demand_placement.py run /tmp/demand-placement-new
nix develop -c python analysis/failure_demand_placement.py check /tmp/demand-placement-new
```

`plan` requires a nonexistent output directory and freezes inputs before new
placement outcomes. `run` resumes completed observation/model artifacts. `check`
rebuilds reports, models and certificate checks from archived observations, with
no traffic reruns or LP solves. Binary and source guards apply when measuring;
the driver itself is also pinned. Exact reproduction needs both source archives.

`report.json.gz` retains per-case measurements, cost/concentration decomposition,
LP bounds, source locations and both controls. `summary.json.gz` reports each
placement separately with graph-balanced strata, then finite robustness across
the crossed pair/routing seeds. Missing support is explicit and never counted as
a robust win. `placement_coverage` reports actual distinct demand assignments and
exact surviving offered demand, including collisions after endpoint removal.
`verification.json.gz` is compressed to avoid oversized plaintext artifact lists.
For reused anchor rows, strip the report key's `-ps640001` suffix to locate
request/observation files beneath `artifact_root`; `source` names the original
unfailed case there directly. New rows' artifact keys are their full report keys
and their paths are relative to this archive. New rows also name `anchor_pair`.

Three pair seeds are a sensitivity panel, not a population estimate. Shared hash
schedules, multiple failures on one graph, repeated FIBs and repeated placements
are not independent graph or construction trials. Robust wins mean all requested
observed mean ratios beat ECMP under the inherited relative 1e-9 tie tolerance;
they are not significance tests or universal guarantees.

## Findings

All **768 new matched pairs** support construction and delivery before and after
failure: **393,216 new realizations**, plus **196,608 reused anchor realizations**.
The compatibility audit used another **1,344 realizations** across 672 unique
requests; those are not counted as new placement replications. Every new FIB
digest and construction outcome equals its anchor, and each matched before-state
recalculation is identical after restoration. This is calculator/simulator
restoration, not distributed or live-dataplane convergence.

The archive contains **784 checked min-max LP models**: 112 physical and 672
permitted-path models. All 64 graph/size/failure
cells contain three distinct surviving demand assignments. In 16 of the 32
node-failure cells, surviving offered demand differs across placements, which is
why matched per-placement baselines matter. The 224 unique SprayPoint
construction configurations are unchanged across placements, not 672 new trials.

The central result is a useful separation:

| Failed topology / traffic | Hash mean-peak wins vs ECMP | Graph/failure cells winning across all 12 seed combinations | Hash ratio range |
| --- | ---: | ---: | ---: |
| Regular / equal | 192 / 192 | 16 / 16 | 0.573–0.971 |
| Regular / elephant80 | 58 / 192 | 0 / 16 | 0.873–1.160 |
| Bridged / equal | 9 / 192 | 0 / 16 | 0.958–1.248 |
| Bridged / elephant80 | 0 / 192 | 0 / 16 | 1.000–1.277 |

Each row crosses four graphs × four selected failures × three pair placements ×
four routing seeds. Lower ratios are better; these are ratios of sampled mean
maximum utilization, not expected-edge peaks or percentile tails.

- **The regular equal-flow benefit survives this demand-placement pilot.**
  All 192 failed combinations win under both hashing and the independent-path
  reference. The reference ratio spans 0.543–0.992. All 192 matched before-state
  combinations also win under both modes. The two new placements contribute
  128 of those 192 failed comparisons; the other 64 were already observed.
- **The elephant result does not transfer uniformly.** The original placement
  had four graph/failure cells winning under every routing seed; each new
  placement has three, but no cell wins across all placements and routing seeds.
  Eleven of 16 cells mix hash wins with non-wins. The independent reference also
  has no all-placement robust cells (63/192 individual wins).
- **Bottleneck-family sensitivity is larger than the anchor suggested.** The
  old near-tie behavior is not stable under moving heavy endpoint demands:
  failed hash ratios reach roughly +25% for equal flows and +28% for elephants.
  This is a demand-placement effect with unchanged FIBs, not evidence that the
  graph or route calculator changed. It does not identify its mechanism yet.

The next focused analysis should inspect which changed pair assignments create
the bridged-graph excess and elephant reversals, using the existing expected
edge-load, realization and physical/permitted-bound decomposition. A separate
permutation-mapping replication would test a genuinely new endpoint-pair set;
this pilot keeps that mapping fixed and does not claim to cover it.

## Verification

Completed on 2026-09-08:

- The pinned release build succeeded; no dependency pins or Rust code changed.
- Ruff formatting/lint passed for the new driver and tests.
- Twenty focused tests passed across `test_failure_demand_placement`,
  `test_failure_routing_seeds` and `test_failure_transfer`.
- The full pilot `run` completed, with all demand, delivery, load-conservation,
  FIB-equivalence, restoration and bound-ordering checks passing.
- The archive-only `check` reproduced both reports identically and rechecked all
  LP models/certificates. Evidence: `verification.json.gz`.

No VM tests, database writes, original-archive mutations or allocation-weight
experiments were needed. The only existing source file edited for this outcome
is the research roadmap; the driver, tests, protocol and dataset are additions.

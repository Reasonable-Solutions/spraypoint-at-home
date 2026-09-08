# Failure-state transfer: matched surviving demands

The regular-graph permutation advantage survives these selected failures with
equal-sized flows, but **failures do not consistently help SprayPoint relative to
ECMP**. The grid exposes a more specific failure mode: an edge removal leaves the
physical allocation optimum unchanged for permutation traffic while worsening
the allocation bound over SprayPoint's permitted paths.

This is a bounded diagnostic on previously inspected fixtures, not an estimate
over arbitrary failures. No routing implementation, allocation policy, Linux,
VPP or Holo behavior changed.

## Frozen experiment

Reuse regular-a (16 routers, degree 6) and grid20 (4×5) from
[maximum-holdout-v1](../maximum-holdout-v1/README.md), and bridge32 (two bridged
16-router fabrics) from [realization-gap-v1](../realization-gap-v1/README.md).
For each graph, select the edge and router with highest unweighted undirected
betweenness, using 12-decimal tie buckets followed by minimum stable ID. Selection
uses the physical graph only and is frozen before any failure measurements.

| Fixture | Selected edge ID | Selected router ID | Surviving graph |
|---|---:|---:|---|
| regular-a | 45 | 8 | Connected after either failure; edge connectivity 6 → 5 |
| grid20 | 11 | 7 | Connected after either failure; edge connectivity remains 2 |
| bridge32 | 4 | 0 | Splits into 16+16 or 15+16 routers |

Each failure crosses SprayPoint h=1/h=2, SPF-ECMP, SPF-single, all-pairs/permutation
traffic, and equal/80%-elephant **within-pair** flow sizes. There are four IDs per
pair and the original skewed pair-demand assignments. Equal does not mean uniform
traffic across pairs. SprayPoint stays p=2, ℓ=1, `bounded-small-v1`; routing seeds,
design degree and all other parameters remain those of the originating cases.

For a router failure, remove flows involving its host from **both** states. Keep
every surviving flow ID, demand and rational normalization unchanged. Remove the
failed host prefix from both calculations, but the intact router can still carry
transit traffic in the comparator. Consequently, the intact edge-failure and
intact router-failure rows are different matched experiments. Neither silently
renormalizes the surviving traffic to its original total.

The failed graph is materialized by removing the selected component and incident
edges, preserving surviving node/edge IDs. The existing Rust calculator and flow
tracer then run directly on this graph. This is a post-recomputation steady-state
experiment, not transient reconciliation; the adapter may assign different
dense interface slots in the materialized graph.

The panel contains **96 before/after pairs, 192 state rows**. All 96 intact rows
and all 64 connected failed rows construct and deliver every offered flow. The
32 disconnected rows retain components, unreachable flow IDs and unreachable
demand; no routing or LP outcome is invented for them. They repeat two physical
disconnections, not 32 independent topology failures. Likewise, the connected
rows repeat four physical failures. Unsupported construction is explicitly
supported by the runner, but none occurred in this panel.

There are **40,960 whole-flow realizations**: 128 actual-hash and 128 independent
whole-path reference draws for each supported state. Hash seeds are
9200000–9200127; reference master is 930001 and replicate indices 9400000–9400127.
Cases and before/after states share schedules. The hash range also reuses a prefix
from the earlier training-uncertainty study; these are not untouched holdouts or
independent graph replicates. Report descriptive means, not extreme-tail claims.

## Selected results

Ratios below are SprayPoint h=2 / SPF-ECMP with equal within-pair flows; below 1
favors SprayPoint. Expected peak is `max E[edge utilization]`; realized peak is
the sample mean of `max edge utilization` over 128 actual-hash draws.

| Graph / traffic | Failure | Expected ratio, intact → failed | Mean realized ratio, intact → failed |
|---|---|---:|---:|
| Regular / all-pairs | Edge | 1.193 → 1.172 | 1.228 → 1.235 |
| Regular / all-pairs | Router | 1.171 → 1.074 | 1.209 → 1.185 |
| Regular / permutation | Edge | 0.502 → 0.587 | 0.804 → 0.841 |
| Regular / permutation | Router | 0.502 → 0.563 | 0.799 → 0.826 |
| Grid / all-pairs | Edge | 1.231 → 0.959 | 1.182 → 1.009 |
| Grid / all-pairs | Router | 1.286 → 1.093 | 1.250 → 1.093 |
| Grid / permutation | Edge | 0.973 → 1.102 | 1.114 → 1.142 |
| Grid / permutation | Router | 0.981 → 1.015 | 1.145 → 1.068 |

Three useful distinctions:

- **Relative improvement is not absolute improvement.** Grid/all-pairs/edge
  improves from 1.231× ECMP to 0.959× in expectation, but SprayPoint's own expected
  peak rises 22.0% and its realized mean rises 24.2%. ECMP deteriorates more. The
  expected advantage also does not become a clear realized win: 1.009× hash and
  1.003× reference are near ties, with no significance claim.
- **Path-set damage can be separated from physical damage.** For
  grid/permutation/edge, the physical fractional optimum remains 0.002667 while
  the permitted-path optimum / physical optimum rises from 1.0 to 1.5 for h=2.
  Expected capacity cost rises only 0.50%, but peak-share concentration rises
  17.18%, giving a 17.77% expected-peak increase. For regular/all-pairs, by
  contrast, h=2's permitted-path bound still matches the physical optimum after
  both failures: the remaining expected allocation penalty is 2.56× after the
  edge failure and 2.42× after the router failure. These are numerical fractional
  bounds, not deployable weighted groups or guaranteed unsplittable throughput.
- **Flow-size sensitivity remains.** Regular/permutation/equal retains a
  realized h=2 advantage after both failures (0.841× and 0.826× ECMP), whereas
  the matched elephant cases lose before and after: 1.071 → 1.100 for the edge
  failure and 1.068 → 1.107 for the router failure. Pair totals and permitted-path
  bounds are unchanged by this within-pair size treatment.

The full h=1, SPF-single and reference-mode results are in [report.json](report.json).
Do not generalize these selected high-betweenness failures into failure prevalence,
or count traffic treatments as independent construction trials.

## Metric definitions and validation

All load is full-duplex directional utilization, using each edge's capacity.
For expected directional loads μ, let C=Σμ, M=max μ, S=M/C, and D be the number
of available directions. C is aggregate capacity cost, S is peak share, and
M=C×S. Conventional peak/mean concentration is D×S. Across graph changes:

```text
M_after / M_before
  = (C_after / C_before) × (S_after / S_before)
  = cost_ratio × peak_to_mean_ratio × (D_before / D_after)
```

Omitting the direction-count factor would misattribute a topology change.
Expected mean hops is Σ(capacity×μ) / offered demand. Physical mean shortest hops
is demand-weighted; for disconnected graphs it is explicitly conditional on
reachable demand, with unreachable demand recorded separately. Disconnected
diameter is null and whole-graph edge connectivity is zero. No component-local
routing performance is measured for disconnected cases in this version.

Allocation analysis reuses the destination/context-expanded flow LP: physical
optimum, permitted-FIB optimum, expected peak and realized mean peak are distinct.
The study checks **100 cached LP models: 20 physical, 80 permitted**. All primal/
dual certificates pass the existing normalized 1e-7 threshold; the largest
observed residual is 8.89e-16 (rounded upward). Permitted nexthops must refer to
surviving physical edges and valid contexts; reachable loops or bad delivery
are fatal. Every simulated sample passes delivered-demand, total hop-work and
per-router flow-conservation checks.

All 96 pairs also reproduce byte-identical zero-traffic calculator output on
returning to the matched intact input. This is stateless **calculator restoration**,
not evidence about Linux/VPP generation changes, host reinsertion, outage duration
or distributed convergence. Those remain responsibilities of the existing suites.

Seven focused unit tests and the Nix `failure-transfer` check passed. Archive
verification reconstructs matched cases, profiles, reports, LP models and all
certificates without running traffic or solving LPs again. The reconstructed report
is byte-identical. Broad Rust, VM and network tests were not rerun: this change is
an analysis harness using the unchanged, source/binary-checked Rust implementation.

## Artifacts and reproduction

[selection.json](selection.json) freezes selection rules, IDs, schedules and metric
semantics. [plan.json](plan.json) records origin/request/source/binary hashes and
the stable JJ change plus revision. `requests/` contains complete replayable Rust
requests; `observations/` retains raw integer load vectors, analytic headers and
restoration calculations. `fibs/`, `models/` and `solutions/` are content-addressed
shards. Gzip uses mtime=0. [verification.json](verification.json) checksums the
numerical archive; no database or live service was modified.

```sh
# Cheap archival verification; no simulation and no LP solves.
nix develop -c python analysis/failure_transfer.py check docs/sweeps/failure-transfer-v1

# Fresh output directory required; runs the fixed panel, without parameter tuning.
nix develop -c python analysis/failure_transfer.py plan target/failure-transfer-replay-v1
nix develop -c python analysis/failure_transfer.py run target/failure-transfer-replay-v1
nix develop -c python analysis/failure_transfer.py check target/failure-transfer-replay-v1

# Focused unit check only.
nix build .#checks.x86_64-linux.failure-transfer --no-link
```

The next useful extension is graph/failure-seed replication with this same frozen
decomposition, including connected bottleneck failures. Heterogeneous capacity
and metric experiments remain separate, unperformed branches. There is no new
tail-predictor fitting or allocation-policy implementation in this study.

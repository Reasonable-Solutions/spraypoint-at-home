# Fixed-FIB allocation replication v1

The h × flow-count interaction from the [parameter surface](../parameters/README.md)
replicates across additional traffic and flow-hash seeds. This is a bounded
simulator experiment under `bounded-small-v1`, not an allocation optimizer,
packet throughput measurement, or validation of AWS-scale performance.

## Design fixed before measurements

- Original 130-graph panel; no outcome-based graph selection or relabeling.
- Routing seeds `[0,1,42,72555]`; SprayPoint p=2, ℓ=1, h∈{1,2}.
- Retain `spf_ecmp` and `spf_single` baselines.
- All-pairs, hub and permutation traffic; 1 or 16 equal-demand flows per pair.
- Traffic seeds `[909,910,911,912]` crossed independently with flow-hash seeds
  `[271828,271829,271830,271831]`.
- All-pairs ignores traffic seed: schedule it only at 909 with all four hashes.
  Hub and permutation each use the full 4×4 grid.
- Total offered demand is normalized to n, as in the original campaign.
  Increasing flow count subdivides demand rather than multiplying it by sixteen.

There are **1,152 observations per graph, 149,760 total**: 142,992 successful
measurements and 6,768 explicitly unsupported constructions. There are no
routing-correctness failures. These repeat the same construction treatments;
they are not independent construction trials. No failure events are included.

The two-router graph is a separate control: all 1,152 observations deliver over
its sole one-hop path. The primary cohort remains the previous 129 eligible n≥3
graphs, with 516 requested graph/routing-seed cases. Both h treatments succeed
on **469 cases across 125 graphs**, with no h-dependent support transitions.

## Result: the interaction replicates

The table shows matched mean peak-load changes for h=1→2. Average ratios over
routing seeds and replication cells within each graph, then weight supported
graphs equally. Unsupported cases never become zero-load measurements.

“Original” is traffic/hash seeds (909,271828). “Replication” excludes that cell:
three additional hash cells for all-pairs, fifteen traffic/hash cells for hub
and permutation. It includes new hashes of the original matrix as well as new
matrices; it is not fifteen independent new traffic matrices.

| Traffic | Original, 1 ID | Replication, 1 ID | Original, 16 IDs | Replication, 16 IDs |
| --- | ---: | ---: | ---: | ---: |
| All-pairs | −1.84% | −1.73% | −7.96% | −8.02% |
| Hub | −1.58% | −0.51% | −6.92% | −5.17% |
| Permutation | +1.52% | +1.24% | −5.36% | −5.45% |

Sampled-path counts at 16 IDs increase approximately 14.6%, 14.2% and 14.7%,
respectively. At one ID, each pair can expose only one sampled path. Matched
mean delivered-hop ratios remain 1.

Across individual seed cells, graph-averaged peak-load ratios h2/h1 span:

| Traffic | 1 ID | 16 IDs |
| --- | --- | --- |
| All-pairs | 0.9810–0.9846 | 0.9184–0.9212 |
| Hub | 0.9669–1.0169 | 0.9196–0.9632 |
| Permutation | 0.9967–1.0270 | 0.9302–0.9580 |

Every tested seed cell has lower graph-averaged load at 16 IDs. That consistency
does not hold at one ID. This does not mean every graph improves: averaging
additional replication cells within each graph, 69.6%, 71.2% and 76.8% of
supported graphs have strictly lower load at 16 IDs for the respective profiles.

The paired interaction statistic is also recorded: within each graph/routing
seed/traffic seed/hash seed, calculate
`(load_h2/load_h1 at 16 IDs) / (load_h2/load_h1 at 1 ID)`, then average within and
across graphs. For replication cells it is 0.9472, 0.9683 and 0.9638. These are
means of within-case ratios, not ratios of aggregate means from the first table.

## Still not a general ECMP win

At 16 IDs, additional replication cells give these graph-balanced peak-load
ratios for h=2:

| Traffic | SprayPoint / ECMP | SprayPoint / single-path SPF |
| --- | ---: | ---: |
| All-pairs | 1.4942 | 1.1933 |
| Hub | 1.2171 | 1.1057 |
| Permutation | 1.0403 | 1.0023 |

The h improvement persists, but these aggregate ratios exceed 1. Hub traffic is
particularly matrix-sensitive: the original cell was 1.1011× ECMP and 0.9610×
single-path SPF. Its earlier apparent advantage over single-path SPF does not
persist in the added cells' average. The h effect and the baseline comparison
answer different questions.

## Scope and limitations

- Same selected small-graph population; not graph-held-out or n=16–64 validation.
- Four seeds need not give four distinct matrices. Across 130 graphs, hub has
  1/3/4 distinct matrices on 1/81/48 graphs. Permutation has 1/2/3/4 on 1/2/6/121
  graphs. The one-matrix graph is the two-router control. Matrix digests preserve
  these duplicate draws; they remain seed-weighted observations, not independent
  evidence. All-pairs has one matrix per graph by design.
- Seed-cell ranges are descriptive, not confidence intervals. No significance
  or uniform-random graph/traffic sampling claim is made.
- The existing generator assigns flow IDs globally: a 1-ID realization is not
  generally a nested subset of the 16-ID realization. Endpoint pairs and pair
  demand match, but specific hashes can change with ID numbering.
- Peak directional utilization is equal-flow link load divided by capacity.
  No queues, congestion response, flowlets, or optimal allocation are simulated.

The next scale-up should examine selected larger fixtures and requested versus
achieved levels, rather than reopening deeper construction-obstruction work.
That [16–64-router transfer study](../../allocation-scale-v1/README.md) is now
complete, with workload-specific ECMP advantages on regular fixtures and an
explicit bottleneck counterexample to equating more paths with less peak load.

## Implementation and reproduction

The [Rust runner](../../../../crates/spraypoint-experiments/src/allocation.rs)
calculates one FIB per graph/routing-seed/treatment and reuses that immutable
state across traffic/hash seeds: **2,080 calculation attempts**, not 149,760.
Existing `FlowTracer` and measurement semantics perform forwarding; no routing
algorithm is reimplemented. Permitted-path enumeration is cached per fixed FIB
and fixed budgets, and the cache is cleared on each routing-treatment change.

Compact observations retain errors, peak load, mean hops, sampled/permitted path
counts, delivered demand, and graph/matrix/FIB/case digests. Ordinary Case replay
returns full flow paths and directional loads. This experiment is not a
reconciliation or convergence test.

The [Python driver](../../../../analysis/allocation_replication.py) validates
catalog provenance and exact schedule coverage, paired matrices, FIB invariance,
and delivery. It records source/binary/request hashes and checkpoints by graph.
Completed checkpoints are verified before reuse; partial/error evidence is not
silently overwritten. Do not run concurrent writers in one directory.

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/allocation_replication.py run target/new-allocation
nix develop -c python analysis/allocation_replication.py analyze \
  target/new-allocation target/new-allocation/results.json
```

`run --limit-graphs N` limits new checkpoints; repeat `run` with unchanged source
and binary to resume. Changed source/binary identities require a fresh directory.
After an interrupted/failed partial graph, retain evidence and use a fresh
directory rather than replacing it implicitly.

Complete local data is at `target/allocation-replication-v1/` (about 111 MiB):
requests, 130 observation shards/checksums, plan and full analysis with per-graph
summaries. Preserve it before cleaning `target`. Analysis needs no new traffic.

Checked-in artifacts:

- [plan.json](plan.json): original plan, source revision and source/binary hashes,
  dataset provenance, and all request hashes.
- [requests.json](requests.json): every self-contained request, including graph
  identities/metadata and seed axes. Individual replay needs no ClickHouse or
  original census catalog.
- [report.json](report.json): all aggregate/seed-cell surfaces, interactions,
  matrix-count distributions, observation/full-result hashes and verification.
  Per-graph summaries remain in the local full result.

Export a complete ordinary Case by zero-based observation index, or replay an
entire request:

```sh
nix develop -c target/release/spraypoint-experiments allocation-case \
  target/allocation-replication-v1/requests/00cad7249e30daae3f081e710ce765a684ad9583e24263c1a330422c842bf0b6.json 0
nix develop -c target/release/spraypoint-experiments allocation-replicate \
  target/allocation-replication-v1/requests/00cad7249e30daae3f081e710ce765a684ad9583e24263c1a330422c842bf0b6.json
```

The exported Case works with existing `run`/`replay`. Exact replay requires the
recorded implementation/toolchain. The driver was line-wrapped by the formatter
after measurement; its AST was verified identical to the planning revision.
Original hashes were preserved. This benign change still triggers the strict
resume guard for the already-complete original directory, but does not prevent
read-only analysis or individual Rust request replay.

Verification:

- Three new Rust allocation tests: full-case differential measurements, repeated
  deterministic execution, schedule validation and FIB/matrix invariants.
- Six existing experiment tests, including properties and restoration, after
  the shared measurement-cache refactor.
- Four Python analysis tests; Rust clippy with warnings denied; Python lint and
  format checks.
- 12,432 original-seed cases agree with the previous verified cache; all 11,868
  supported cases match load, hops, sampled/permitted path counts within 1e−12.
  The 48 new two-node SprayPoint cells have no old p=2 equivalent.
- One 1,152-observation graph replayed in another process with byte-identical
  output. Full analysis replay is also byte-identical and uses only stored
  observations. All 130 archived requests match their planned hashes.

No VM tests, database writes, or full original campaign reruns.

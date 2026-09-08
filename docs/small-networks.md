# SprayPoint in the small

This is measurement machinery, not evidence that a particular small network is
suitable for SprayPoint. No Holo, Linux, VPP, namespaces, or VM tests are involved.

For the measured outcomes and their limitations, start with the
[consolidated findings](sweeps/findings-v1/README.md) (2026-09-25), including
the verified structural/size campaign and matched n8/d4 traffic experiments.

## Layers

- `spraypoint-graph`: simple undirected graph model, generators, nauty adapters,
  codecs, graph scores, failure transformations and score deltas. No routing
  dependency. The simulator now reuses its **unchanged v1 regular generator**.
- `spraypoint-experiments`: adapters to the existing core calculator,
  all-choices verifier, reconciliation backend, and simulator `FlowTracer`.
  Its path walker enumerates declared actions; it does not calculate routes.
- Existing simulator/static/Holo/Linux/VPP infrastructure remains available.
  Selected graph JSON fixtures can later be adapted into physical lab scenarios.

## Run

Use the pinned environment (nauty 2.9.3 and NetworkX 3.6.1); no global installation:

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c target/release/spraypoint-experiments generate --family cube --n 8
nix develop -c target/release/spraypoint-experiments generate --census 8 --sparse6
nix develop -c target/release/spraypoint-experiments score graphs.s6 --witnesses
nix develop -c target/release/spraypoint-experiments canonicalize graphs.s6 --engine traces
nix develop -c target/release/spraypoint-experiments plan target/small-v1 --max-n 8
nix develop -c target/release/spraypoint-experiments run --campaign target/small-v1
```

The packaged CLI is also available through `nix run .#experiments -- ...`.
`plan` materializes a catalog and exact scheduled case counts before routing.
`run --campaign ... --limit-graphs N` processes at most N *new* graph checkpoints;
running again without the limit resumes. Do not run concurrent writers in one
campaign directory. Planning refuses an initialized output directory. A changed
implementation/source digest requires a new campaign, not mixed-generation rows.

```sh
nix develop -c target/release/spraypoint-experiments export-case target/small-v1 GRAPH_ID TASK_INDEX
nix develop -c target/release/spraypoint-experiments run case.json
nix develop -c target/release/spraypoint-experiments replay case.json
```

Save `export-case` stdout to obtain a complete independent `Case`, including the
graph, hosts-as-endpoint-IDs, traffic, failures, policy, parameters, seeds, and
budgets. `run` and `replay` have identical semantics and output full flow paths
and forwarding state. There is **no implicit conversion of a bounded-policy case
into an existing strict simulator or VM scenario**. Replaying an experiment also
requires its recorded implementation revision/toolchain; changing the algorithm
can legitimately change its result.

The public `Case`/`adapt`/`run` interfaces support larger generated graphs and
arbitrary stable IDs, explicit endpoint subsets (for example Clos leaves only),
and explicit flow matrices. Automatic exhaustive campaign planning is bounded
to n=2–8. Large graphs are sampled with the library/Case API, not `geng` enumeration.

For fixed-forwarding-state traffic/hash replication, see the
[allocation experiment](sweeps/small-v1/allocation/README.md).
`allocation-replicate REQUEST.json` streams compact simulator measurements;
`allocation-case REQUEST.json INDEX` exports an ordinary Case for full-path replay.
The [16–64-router transfer study](sweeps/allocation-scale-v1/README.md) extends
that experiment across predeclared structured and regular fixtures.

## Graphs, identities and interchange

`Network` schema v1 stores stable node/edge IDs, administrative state, positive
capacity and positive cost. Edges are undirected and loop-free; parallel links
are **rejected**, matching core's current limitation. Failures retain provisioning
and identities, changing only administrative state. Restoration uses the original
graph, so it also preserves any originally down components.

Canonical JSON sorts nodes/edges by ID and orders each edge's endpoints. Its
BLAKE3 digest preserves IDs, metadata and state. It is not an isomorphism ID.
Graph6 and sparse6 describe only the **active unweighted shape**, renumbering nodes
in sorted ID order. Import assigns dense IDs, capacity=1000, cost=1, up=true.
They cannot round-trip metadata; retain JSON alongside compact shape fixtures.

The codecs follow [McKay's format specification](https://users.cecs.anu.edu.au/~bdm/data/formats.txt).
Single graphs and line-oriented streams are supported, with optional headers.
Non-incremental sparse6 is supported; incremental `;` records, directed graphs,
loops, multiple edges and encodings above 258047 nodes are rejected. The model
does not pretend sparse6's multigraph support exists in the routing backend.

`geng -cq -l` supplies connected non-isomorphic graphs, never labeled-graph brute
force. `census` supports degree and edge-count bounds. The library `Filter` also
supports n, m, degree ranges, regularity, connectedness and named family. External
geng/other-generator graph6 or sparse6 streams can be scored/canonicalized directly.
`labelg` supports dense nauty, sparse nauty (`-S`) and Traces (`-t`). These engines
can produce **different canonical representatives**: shape IDs belong to an
engine/version namespace. The initial campaign fixes dense nauty 2.9.3 and records
that choice. Merely hashing graph6 without canonical labeling is not sufficient.

Named generator v1 families:

| Family | Meaning |
| --- | --- |
| `two-router`, `path`, `ring`, `complete`, `star` | n vertices; two-router requires n=2, one link |
| `routing-diamond` | C4: two alternate branches |
| `diamond-k4-minus-edge` | Graph-theoretic diamond; five edges |
| `grid` | n rows × degree columns |
| `clos` | n leaves × degree spines, complete bipartite |
| `fat-tree` | even k=n; standard k pods, edge/aggregation/core routers; hosts excluded |
| `regular` | n vertices of degree d; frozen circulant + seeded edge-switch generator |
| `connected-random` | seeded spanning tree plus ranked extra edges to target mean degree |
| `bottleneck` | two cliques joined by one bridge |
| `bridged-regular` | even n, two n/2-node degree-d regular halves at seed and wrapping seed+1; one bridge between their local node-zero endpoints |
| `cube`, `petersen` | recognizable 8- and 10-node cubic reference graphs |

Random generators are deterministic, **not uniform graph samplers**. Provenance
aliases are retained even when a named graph matches a census graph. The initial
census also names the cubic 8-node graph maximizing exact expansion (tie: smallest
canonical encoding). This is an objective-selected reference, not independent
evidence that expansion predicts routing quality.

## Score definitions and budgets

All graph scores concern the active, **unweighted** simple graph, except the
separately named capacity cut. Core routing comparisons reject nonuniform costs;
latency is not misused as a routing metric. Links are full-duplex: each direction
has the declared capacity. Betweenness is fractional shortest-path betweenness.

| Score | Definition |
| --- | --- |
| n, m, degrees | Active counts and degree→node-count histogram |
| Density | 2m / n(n−1) |
| Distances | Hop-distance histogram over unordered distinct reachable pairs; unreachable count separate |
| Mean distance | Sum of finite distances / reachable unordered pairs |
| Diameter | Maximum distance only when connected; component diameters also reported |
| Edge connectivity | Minimum pairwise edge-disjoint path count; unit-capacity max flow |
| Vertex connectivity | Minimum pairwise internally vertex-disjoint count, vertex-split max flow; K_n gives n−1 |
| Capacity cut | Minimum sum of link capacities across a nontrivial partition; not routing cost |
| Edge expansion | min boundary-edge-count(S)/\|S\|, 0<\|S\|≤n/2 |
| Conductance | min boundary-edge-count(S)/min(vol(S),vol(V−S)); volume is sum of degrees |
| Node betweenness | Sum over unordered endpoint pairs of fraction of shortest paths through the node, excluding endpoints |
| Edge betweenness | Analogous unnormalized fraction through the undirected edge |
| Spectrum | Numerically computed normalized-Laplacian λ₂, Jacobi rotations, tolerance 1e−12 and residual reported; isolated rows are zero |

Combinatorial fractions use reduced `u128` rationals. Exact arithmetic overflow
is reported as unavailable, not silently approximated. Floating spectral values
are numerical, not exact; bit identity is required within the pinned execution
environment, not across arbitrary floating-point implementations/architectures.

Default limits: subset enumeration through 20 nodes; pairwise max flow and exact
betweenness through 64; spectra through 64. Exceeded budgets and undefined scores
are explicit. Empty/singleton cuts/density are undefined; disconnected graphs have
zero global connectivity/expansion/conductance and no global diameter. Their
finite-component distance statistics remain useful. Pairwise path witnesses are
opt-in; global minimum-cut witnesses are recorded where budget permits.

Failure scoring records complete post-failure scores and changes in diameter,
expansion, connectivity and surviving-pair disjointness. A delta with an undefined
endpoint is null. Removed endpoints are not treated as zero-diversity surviving
pairs. Singles are exhaustive; double failures are same-kind node-node/edge-edge,
either exhaustive or reproducibly bounded. Mixed node-edge doubles are not in
the initial schedule. Metadata-preserving graph digests key records, not shape
IDs alone, so capacity changes cannot reuse an unweighted cached score.

## Explicit research construction policy

Existing `calculate`, `RoutingInput`, simulator and physical backends retain
**strict** behavior. Only `calculate_with_policy(..., BoundedSmallV1)` opts into
`bounded-small-v1`:

- p is positive and means **up to p** eligible candidates, with unchanged ranking.
- Explicit ℓ=0 is permitted. Existing automatic-level rules remain unchanged.
- Stop before appending an empty waypoint level; preserve the last nonempty level.
- Use the existing waypoint, inner/outer ring, pointing and spraying rules.
- No SPF fallback or artificial completion. A residual impossible pointing
  construction remains `Unsupported`.

Requested and achieved levels, shortened fanouts and exhausted-frontier counts
are recorded. Full replay includes diagnostic warnings and destination levels.
Where strict construction succeeds, the bounded policy must produce the same
forwarding state. Sparse/tiny performance claims from the AWS asymptotic work
are not asserted. This relaxation is an explicitly named research extension,
not a claim that the paper specifies these degenerate cases.

## Routing and traffic measurements

Physical disjoint paths, permitted forwarding paths, and sampled flow paths are
three different measurements. The allowed-path walker tracks `(router, context)`;
a source revisit in Pointing after initial Spray is valid, not a loop. Every
choice is independently verified by core before measurements. Physical resource
overlap uses undirected edge IDs; load counts **every directed traversal**.

Allowed-path enumeration is exact through 100000 paths/pair, and disjoint-path
packing through 1000000 search states. Truncation has `complete=false`; packing
reports a lower bound, not an exact answer. Path overlap is mean pairwise edge-set
Jaccard, with an explicit pair-count/arithmetic budget. Stretch uses hop-shortest
paths and cannot be below one. A zero-hop stretch denominator is undefined.

SPF/ECMP uses the existing calculator. SPF-single selects the stable smallest next
hop from each existing SPF group, then reruns the verifier. No second SPF exists.
Traffic is all-pairs, seeded cyclic permutation, or bidirectional seeded hub,
with 1 or 16 flow IDs per pair. Integer flow demand is multiplied by a recorded
rational factor to normalize intact total demand to endpoint count. The *same*
matrix and factor remain after failures; physically unreachable demand is kept
separate from routing failure. Routing and traffic/flow-hash seeds are independent.

Each successful experiment reconciles from the intact state to failure state,
checks equality with a fresh calculation and idempotence, traces flows, then
reconciles restoration and checks the original state. If intact construction was
unsupported, restoration comparison is unavailable rather than invented.
Invalid forwarding or failure of physically reachable traffic stops the run
with the complete case. Unsupported constructions are research observations,
not delivered traffic and not silently excluded from denominators.

Directional load, utilization, hotspots, path counts and distributions are recorded.
`capacity_limited_scale=1/max_utilization` is an equal-flow capacity bound, **not
measured TCP throughput**. No packets, queues, protocol timing or wall-clock
simulation are introduced.

## Initial staged campaign and artifacts

The connected non-isomorphic census counts n=2…8 are
1, 2, 6, 21, 112, 853, 11117: **12112 graphs**.

1. Score every graph.
2. Construction census: seeds 0,1,42,72555; p=1…maximum degree; ℓ=0…n−1; h=1.
3. Deep panel: up to two graphs per (n,m), selected by fixed shape hash before
   routing, plus named references. Intact p,h∈{1,min(2,Δ),Δ},
   ℓ∈{0,1,min(2,n−1)} with duplicate values removed, all traffic profiles and seeds.
4. Deep failures: every single edge/node, all same-kind doubles for named graphs,
   up to eight edge pairs and eight node pairs for others. Fixed configurations
   (p,h,ℓ)=(1,1,0),(1,1,1),(2,2,1), both baselines, all traffic profiles and seeds.

Files: `config.json`, `plan.json`, `catalog.jsonl`, per-graph `chunks/*.jsonl`,
per-graph `chunks/*.failures.json`, `observations.jsonl` (only when complete), and
`summary.json`. Interrupted merges are `.partial`, not complete datasets. Catalog
and schedule order fix byte ordering; case IDs include configuration/provenance.
The source fingerprint covers crates, Cargo manifests/lock and flake/lock. JJ
change/revision IDs are recorded separately. Runtime timestamps never enter
canonical observations. Campaign rows omit individual flow traces to avoid
redundancy; `export-case` + `replay` restores the full traces and FIB.

Analyze by graph and failure/configuration, pairing routing strategies on the
same traffic. Report construction coverage and success-conditional measurements
separately. Seeds/flow IDs are repeated measurements, not independent graph
samples. Hold out graphs or families, not merely routing seeds. Avoid putting n,
mean degree and density into an unconstrained model and calling their effects
independent: mean degree = density×(n−1). Treat size, expansion, connectivity,
diameter, overlap and family as candidate explanations; do not assume a winner.

## Validation

Focused tests cover known tiny graphs, relabeling, max-flow witnesses, cut
monotonicity, codec boundaries, census uniqueness/counts, strict compatibility,
bounded residual rejection, real flow hashing, failure/restoration, 100 repeated
serialized runs, process replay and checkpoint resume. The independent reference
check covers all connected graphs through n=6:

```sh
nix develop -c cargo test -p spraypoint-graph -p spraypoint-experiments
nix develop -c python scripts/check-graph-reference.py
nix build .#checks.x86_64-linux.graph-reference
```

No VM runs are necessary for this boundary. Existing full Rust/static/VM tests
remain in place rather than being replaced by this suite.

## Construction diagnostics

`spraypoint-experiments trace CASE.json [--seed N]` observes the existing
calculator without changing its decisions. It records candidate ranks,
selections, frontiers, rings and rejection context, including partial traces
when construction fails. This opt-in, unbounded diagnostic is for small cases;
normal calculation retains no trace events. See the
[witness study](sweeps/small-v1/witnesses/README.md) for fixtures and reproduction.

## Traffic-weighted forwarding ensembles

`spraypoint-experiments edge-ensemble REQUEST.json` interprets an existing
allocation request's calculated FIB using independent weighted next-hop choices.
It records expected directed-edge demand, utilization, pair overlap and hotspot
contributors without tracing individual flows. This ideal model is not an exact
expectation over deterministic hash seeds and accepts intact graphs only.
See the [edge-ensemble study](sweeps/edge-ensemble-v1/README.md) for definitions,
the expected-cost/concentration versus actual-realization decomposition, saved
examples, and results using both SPF-single and ECMP baselines.
The subsequent [held-out validation](sweeps/ensemble-holdout-v1/README.md) tests
six new degree-6 graphs and intermediate flow counts while keeping each FIB fixed.
The [family/flow-size transfer](sweeps/weighted-transfer-v1/README.md) adds
`weighted-allocation REQUEST` and `weighted-case REQUEST INDEX`: equal flows or
one 80%-elephant per pair, exact unchanged pair totals, demand-weighted load/hops,
and the same existing calculators and flow tracer.
The [pair/flow-skew cross](sweeps/demand-cross-v1/README.md) adds optional
`pair_seeds` to weighted requests, exact 80%-heavy pair assignments, global
effective-count measurements, and separately calibrated/held-out predictions.
The [edge-local study](sweeps/edge-local-v1/README.md) adds opt-in `edge_local: true`
to weighted requests: expected per-flow contribution concentration at the expected
peak edge and a load-weighted summary. These are not routing-choice variances.
Six frozen global/local predictor comparisons use fresh demand assignments.
The [routing-variance study](sweeps/routing-variance-v1/README.md) adds optional
`routing_variance: true`: traversal-count second moments, independent-flow
variance, and an expected-peak competition score. Nine frozen predictors retain
the concentration baselines; marginal variance is not a joint model of the maximum.
The [realization-gap diagnostic](sweeps/realization-gap-v1/README.md) adds
`realization REQUEST`: the existing hash and a separate deterministic ideal-choice
sampler share the simulator's FIB walker. It retains raw per-edge load vectors,
near-maximum shape, peak distributions, ties and covariance without fitting another
predictor. The default simulator hash and result format are unchanged.
The [installed-optimum study](sweeps/allocation-weights-v1/README.md) adds an
optional `forwarding` override to that request: an installed state the runner
accepts only as a pure reweighting of the calculated FIB (same routers, ingress,
actions and per-entry nexthop sets). The header then records `reweighted_from`.
Requests without the field produce byte-identical output.
Four follow-up studies install LP and QP weightings on the same panel; the
[plateau-energy QP study](sweeps/allocation-weights-quadratic-v1/README.md) adds
Clarabel to the pinned shell and closes the expected-load objective line. The
[variance-aware study](sweeps/allocation-variance-v1/README.md) then leaves that
line, coarsening the min-max split ratios so the installed weights trade
expected-load optimality for lower routing-choice variance. It uses the same
override mechanism and the header's analytic per-edge variance; no runner,
request schema or hash behavior changed.

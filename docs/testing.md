# Property testing

The default checks run three generated properties without filtering scenarios by
whether SprayPoint accepts them:

- Core prefix indexes are compared with linear longest-prefix lookup, including
  invalid lengths and overlapping prefixes. This uses proptest's default case
  count and fixed seed 42.
- The original simulator property covers 1,024 connected path-plus-extra-edge
  inputs, each with SprayPoint and SPF. It checks delivery, accounting, restoration,
  and replay across immediate observation/reconciliation after failures.
- The stateful property adds 256 inputs, each with SprayPoint and SPF. It covers
  branching trees, stars, cycles, arbitrary graphs, disconnected components, and
  clusters of four routers, with generated extra edges. Graphs have 1–64 routers,
  weighted toward smaller cases, 2–24 hosts with arbitrary attachments (including
  multiple hosts on one router), and 0–24 flows. IDs can be sparse and include
  maximum router, host, and flow IDs. Prefix lengths, capacities, and latencies vary.

Stateful SprayPoint parameters vary `p` and `h` from 1 through 4, explicit levels
from 1 through `min(4, n)`, or automatic levels with valid `p >= 2`, and design
degree from 1 through 8. Up to 64 generated events interleave router, link, and
interface failures/restorations, observation, historical supplied views, full or
single-router reconciliation, and starting/stopping individual or all flows. A
final restoration, observation, and reconciliation sequence checks recovery.
Unsupported SprayPoint constructions remain tested outcomes; SPF must succeed.

The reference event interpreter recalculates every desired FIB, applies backend
operations individually, rebuilds the physical graph, uses BFS reachability, and
traces with linear prefix lookup. It compares per-event FIB digests, operation
logs, synchronization flags, flow outcomes and paths, directed loads, accounting,
and diversity against the cached simulator. Each reconciliation also exercises
interruption and retry: every cut for plans of at most 16 operations; otherwise
the start, end, and one seed-selected cut. Replanning must reach the target and
then be a no-op. Mutations must leave shared source FIBs/results unchanged.

Generated scenarios and complete results round-trip through JSON. Results retain
identical canonical bytes and digests, and reversing input collections leaves
the simulation unchanged after normalization. Fixed regressions additionally
cover reader/value deserialization and invalid ingress map keys.

## Reproduction and exploration

Both simulator properties use seeds `0`, `1`, `42`, and `72555`. The normal batch
contains 2,560 strategy/scenario checks across those two properties. Run them with:

```sh
nix develop -c cargo test -p spraypoint-sim --test properties --release -- --nocapture
```

To add a new seed and override the number of cases **per seed and per strategy**
for each simulator property:

```sh
SPRAYPOINT_PROPTEST_SEED=123456789 SPRAYPOINT_PROPTEST_CASES=128 \
  nix develop -c cargo test -p spraypoint-sim --test properties --release -- --nocapture
```

These environment variables affect the simulator's two generated runners only.
The extra seed is added to the fixed seeds, not substituted for them. Defaults are
256 cases per seed/strategy for the original property and 64 for the stateful one.
There is no scheduled fresh-seed CI job; ordinary Nix checks remain deterministic.

Failures shrink with an iteration budget of 4,096 and no wall-clock deadline.
The same constructor builds both the tested scenario and its minimized replay,
preserving the exact routing strategy and parameters. An injected SPF-only failure
regression verifies shrinking, the saved artifact, and the actual CLI replay.
JSON is printed before disk I/O and saved under `target/spraypoint-failures/` when
writable. If simulation returns an error, the reporter emits a plain scenario
instead of trying to unwrap a result digest and losing the reproducer.

```sh
nix run . -- replay target/spraypoint-failures/<scenario-digest>.json
```

The CLI reruns the simulation and checks the artifact's recorded result digest;
it does not execute the failed property assertion. Use the property test/reference
checker to investigate the recorded invariant. Shrinking is bounded, so a saved
case is a reduced counterexample, not necessarily a global minimum.

## Remaining limits

The reference interpreter shares the calculator, graph primitives, and linear
tracer with production code. It detects cache and event-state discrepancies but
is not an independent proof of the routing algorithm. The forwarding verifier,
fixed fault cases, and real-kernel packet observer provide complementary checks.

Generation is deliberately bounded and biased, not uniform over graphs or event
histories. Large regular-graph sweeps and Linux VM tests remain fixed cases rather
than generated, shrinking kernel tests. The generator uses simple graphs; parallel
links, broad malformed-input fuzzing, and arithmetic-overflow campaigns are outside
this property. Scenario v1 keeps physical wiring, host attachments, and capacities
immutable during a run, so it cannot test dynamic rewiring. There is no concurrency,
queueing, or packet-loss timing model in the simulator.

Useful subsequent work is an independent small-graph routing oracle, a bounded
generated kernel differential suite, and a scheduled rotating-seed campaign with
retained counterexamples. These require separate runtime/CI work; increasing the
existing case count alone would not supply them.

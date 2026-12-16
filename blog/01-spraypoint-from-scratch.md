# Part 1: Implementing AWS’s SprayPoint from Scratch (and Proving Every Hop Honest)

*Part 1 of [SprayPoint at Home](./). Next: [Part 2: Same FIB, Real Packets](02-same-fib-real-packets.md).*

In May 2026, AWS published [*RNG: Flat Datacenter Networks at Scale*](https://arxiv.org/html/2604.15261v3) (`arXiv:2604.15261v3`), proposing flat random-expander fabrics routed by an algorithm called **SprayPoint** in place of multi-tier Clos trees.

Clos networks buy uniform bisection bandwidth with spine switches that attach zero servers, impose fixed radix boundaries on cluster expansion, and double the optics count per server uplink. A flat degree-$d$ expander attaches hosts to every switch and wires switches directly to one another. The spare path diversity is already in the physical graph; the hard part is routing over it.

Shortest-path ECMP (`SPF-ECMP`) leaves most of an expander idle when a few rack pairs collide. If two switches have one 2-hop path and four 3-hop paths between them, `SPF-ECMP` sends 100% of their traffic over the 2-hop path. Conversely, forwarding along non-shortest paths without packet state creates forwarding loops.

We wanted to test whether SprayPoint works outside AWS’s 1,000-switch, degree-64 regime: on small and sparse graphs, under link and router faults, and with real kernel packets. First we needed a deterministic reference calculator and an all-choices loop verifier we could trust.

---

## 1. How SprayPoint Routes Without Looping

Valiant load balancing sprays packets to a random intermediate switch and routes shortest-path from there. That doubles path lengths everywhere and requires tunnel headers or packet tags to record whether a packet has already visited its intermediate hop.

Section 5 of the RNG paper avoids packet-header state by splitting each router’s FIB into two ingress contexts:

1. **`Spray` (host ingress):** Packets arriving from a locally attached server hash across all active fabric neighbors.
2. **`Pointing` (fabric ingress):** Once a packet crosses any fabric link, every subsequent router—including the source router itself, if hop 2 bounces back through it—looks up the destination in its `Pointing` table.

For `Pointing` to be loop-free, each destination router $t$’s pointing entries must form a directed acyclic sink graph (DAG) rooted at $t$. SprayPoint constructs that DAG per destination from parameters $(p, h, \ell)$:

```text
Destination t
   ▲
   │ (all direct edges)
  WP0  = active neighbors of t
   ▲
   │ (up to h edges per node)
  WP1  = union of p ranked unassigned neighbors chosen per parent in WP0
   ▲
  ...
   ▲
  WPℓ  = final waypoint level
   ▲
   │ (up to h edges per node into WPℓ)
  IR   = Inner Ring: unassigned neighbors of WPℓ
   ▲
   │ (up to h edges strictly decreasing multi-source BFS distance to IR)
  OR   = Outer Ring: remaining nodes in t's connected component
```

Three details in Section 5 matter when translating the paper into [`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs):

- **Simultaneous level selection, then union:** At waypoint level $i$, each parent in $\text{WP}_{i-1}$ independently ranks its unassigned neighbors and picks up to $p$ of them. Selections are unioned only after the entire level finishes, so two parents may recruit the same node into $\text{WP}_i$.
- **Cross-parent pointing:** When a node in $\text{WP}_i$ selects up to $h$ pointing nexthops into $\text{WP}_{i-1}$, it may pick any neighbor in $\text{WP}_{i-1}$, not only the parent that recruited it.
- **Outer-ring shortcuts:** Nodes in `OR` run unweighted multi-source BFS toward `IR` and pick up to $h$ neighbors that strictly decrease distance to `IR`. If one of those neighbors lies directly inside an earlier waypoint level $\text{WP}_k$, the shortcut is valid: once the packet enters $\text{WP}_k$, strict level descent carries it to $t$.

---

## 2. Refusing Silent Fallbacks on Small Graphs

At hyperscale ($n = 1000, d = 64, p = 4, h = 2$), neighborhoods expand fast enough that the paper’s level rule—the smallest integer $\ell \ge 1$ with $2 d^2 p^\ell \ge n$—rarely runs short of candidates.

On an 8-router cube or a damaged degree-4 graph, boundary cases appear immediately. A parent in $\text{WP}_{i-1}$ can have fewer than $p$ unassigned neighbors, or $\text{WP}_\ell$ can absorb a cut so `IR` is empty while `OR` still holds unattached routers. Falling back to `SPF-ECMP` when construction stalls would contaminate every failure experiment by quietly substituting Dijkstra for SprayPoint.

Version 1 of [`algorithm.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/algorithm.md) enforces two rules:

1. **Typed `Unsupported` rejections, never fallback:** Under the default `Strict` policy, fewer than $p$ waypoint candidates returns `Unsupported { reason: "insufficient waypoint candidates" }`, and a non-empty `OR` with an empty `IR` returns `Unsupported { reason: "outer ring has no inner-ring target" }`. Link failures never silently recompute `design_degree` or retune $\ell$.
2. **Separating `Unsupported` from `InvalidForwarding`:** `Unsupported` is an explicit refusal to emit a FIB. If the calculator does emit a `ForwardingState`, that state must be valid and loop-free across every ECMP choice; any violation is a calculator bug (`InvalidForwarding`), not a topology property.

To bootstrap a small deterministic fixture that passes strict construction across every single-link and single-router fault, we scanned seeds on the 8-node, degree-3 hypercube at $(p, h, \ell) = (1, 1, 1)$. Seed `72555` passed every fault and became [`scenarios/cube.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scenarios/cube.json), documented as a feasibility fixture rather than evidence that arbitrary small seeds succeed.

---

## 3. All-Choices Verification in 18 Lines of Rust

Sampling 256 random flows per host pair only checks the branches a hash function happens to visit. Instead, `spraypoint-core` pairs route calculation with an independent all-choices graph verifier ([`crates/spraypoint-core/src/verify.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/verify.rs)).

The verifier first checks that every installed interface, link, neighbor, ingress context, and host prefix matches the active topology, and that disconnected components receive `Unreachable` entries. For each reachable destination host, it builds the reverse graph of every installed `Pointing` nexthop and peels sinks backward from the destination using Kahn’s algorithm:

```rust
let mut resolved = 0;
while resolved < queue.len() {
    let u = queue[resolved];
    resolved += 1;
    for &p in &reverse[u] {
        let n = &mut remaining[p];
        *n -= 1;
        if *n == 0 {
            queue.push(p);
        }
    }
}
if resolved != reachable {
    return Err(format!(
        "pointing cycle or nonterminating branch for host {}",
        host.id,
    ));
}
```

A router `p` enters `queue` only after every nexthop in its pointing group has been proven to terminate at `host.router`. If one branch of one ECMP group anywhere in the fabric can enter a cycle or dead end, `remaining[p]` never reaches zero and `validate_forwarding` aborts. Because hop 1 in `Context::Spray` always lands on a fabric link that enters `Context::Pointing` at the receiving router, proving termination in `Pointing` bounds every packet’s lifetime by $1 + \text{depth}(\text{Pointing})$ hops, including two-hop bounces back through the source router.

The simulator’s flow tracer mirrors this invariant by tracking `(router, context)` pairs rather than bare router IDs: `(source, Spray) -> (neighbor, Pointing) -> (source, Pointing)` is legal, while any repeated `(router, Pointing)` visit is flagged immediately.

---

## 4. Unfiltered Property Testing and Deterministic Digests

Nothing in `spraypoint-core` uses `DefaultHasher`, `HashMap` iteration order, wall-clock time, or OS randomness:

- Candidate ranking and flow hashing fold integer fields through SplitMix64 (`mix(acc ^ (field + 1))`), breaking ties by numeric `Id`.
- Canonical JSON serializes structs in fixed declaration order with `BTreeMap` keys and sorted sets, streaming through a 64 KiB buffer directly into domain-separated `BLAKE3` without building an intermediate syntax tree.

We ran `proptest` over the calculator and event runner ([`docs/testing.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/testing.md)) without filtering generated topologies by SprayPoint admissibility. Across 1,024 path-plus-extra-edge topologies and 256 stateful 64-event timelines (interleaving router/link/interface faults, stale views, interrupted `ReconcilePlan` prefixes, and restorations):

- Strict SprayPoint succeeded on `160` tiny-graph scenarios and returned typed `Unsupported` on `864`, with zero `InvalidForwarding` errors.
- `SPF-ECMP` succeeded on all `1,280` scenarios.
- Every interrupted reconciliation prefix converged to the target FIB on retry and emitted zero operations on repeat.
- Injecting a deliberate SPF bug confirmed that `proptest` shrinks the failing timeline and writes a standalone replay file to `target/spraypoint-failures/<digest>.json`.

---

## 5. Cutting 1,000-Router Simulation from 25 s to 4.1 s

On the paper-scale benchmark—1,000 routers, degree 64, `p = 4, h = 2`, 16,000 permutation flows ([`docs/performance.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/performance.md))—two tables across 1,000,000 `(router, destination)` pairs serialize to `295,333,146` bytes (~295 MB) of canonical JSON. Our initial implementation (`mqzpypox`) produced result digest `537ec34e5471d1adc3008ad39483bd2a237277efd2b53801d535c2c3878ffdfe` in `24.94 s` at `1,892 MiB` peak RSS.

Using that canonical digest and 120 differential edge-case scenarios as an exact byte oracle, three optimization passes cut runtime by 6× and memory by 4.8×:

| Pass | Key mechanical changes | Calc + Verify (`scale`) | Full 1,000-router CLI | Peak RSS |
| --- | --- | ---: | ---: | ---: |
| **Baseline** (`mqzpypox`) | `BTreeMap` BFS, linear prefix scan, `Vec` JSON hashing | 11.86 s | 24.94 s | 1,892 MiB |
| **Pass 1** (`rkyomyyy`) | Streamed 64 KiB BLAKE3, sorted-array LPM index, reusable BFS scratch, per-router diffing | 4.10 s | 7.52 s | 696 MiB |
| **Pass 2** (`uumxmllv`) | Dense `RoutingWorkspace`, `select_nth_unstable` candidate partitioning, persistent observation caches | **1.04 s** | 4.47 s | 715 MiB |
| **Pass 3** (`tktpuyrk`) | `Shared<RouterFib>` COW + headerless `SharedSlice<Nexthop>` shared across hosts & op logs | 1.04 s | **4.15 s** | **396.5 MiB** |

Four implementation details stood out:

- **Partitioning over sorting:** Ranking ~60 neighbors on a degree-64 parent to pick $p = 4$ does not require sorting all 60 hashes. `ranked.select_nth_unstable(count)` partitions the top $p$ in linear time while preserving deterministic tie-breaking (verified by a modulo-collision unit test).
- **Dropping `Vec` headers across 1M groups:** Replacing `Vec<Nexthop>` with a single-allocation `Arc<[Nexthop]>` wrapper (`SharedSlice<Nexthop>`) shared across co-located hosts cut heap allocations by 68% (`5.65M → 1.81M`).
- **`rkyv 0.8.18` zero-copy archives:** Serializing the 295.3 MB FIB to a validated `rkyv` archive shrank it by 61% (`114.1 MB`) and dropped cold read + validation from `753.8 ms` to `73.0 ms` (10.3×), though full deserialization took `323 ms`—worthwhile only when consumers query archived bytes in place.
- **A `serde_json` map-key trap:** Round-trip deserialization of `SimulationResult` caught a failure in `ForwardingOperation::SetIngress`, an internally tagged `#[serde(tag = "op")]` enum holding a `BTreeMap<u32, Context>`. `serde_json` buffers internally tagged payloads through `serde_json::Value`, coercing integer map keys into strings (`invalid type: string "0", expected u32`). A custom key decoder (`woxlmnyu`) fixed round-tripping without altering the wire format.

Across all three passes, the 1,000-router CLI digest remained `537ec34e5471d1adc3008ad39483bd2a237277efd2b53801d535c2c3878ffdfe`.

Next, [Part 2](02-same-fib-real-packets.md) moves the same `ForwardingState` out of memory and into unmodified Linux kernels, FD.io VPP/DPDK routers, and distributed Holo IS-IS.

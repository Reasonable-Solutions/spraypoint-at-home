# Part 1: Implementing AWS’s SprayPoint from Scratch (and Proving Every Hop Honest)

*Part 1 of [SprayPoint at Home](./). Next: [Part 2: Same FIB, Real Packets](02-same-fib-real-packets.md).*

In May 2026, AWS published [*RNG: Flat Datacenter Networks at Scale*](https://arxiv.org/html/2604.15261v3) (`arXiv:2604.15261v3`), describing how to replace multi-tier Clos trees with flat random-expander fabrics routed by an algorithm called **SprayPoint**.

The pitch is seductive. Clos fabrics buy uniform bisection bandwidth at the price of spine switches that carry traffic without attaching a single server, rigid radix boundaries when you want to expand a cluster, and painful oversubscription cliffs when optics get expensive. A flat degree-$d$ expander connects hosts to every switch, wires switches directly to one another, and has rich path diversity sitting right there in the physical graph.

The catch is **routing**. Shortest-path ECMP (`SPF-ECMP`) barely touches an expander’s spare capacity when a handful of rack pairs collide—if there is one 2-hop path and four 3-hop paths between two switches, `SPF-ECMP` funnels 100% of their traffic onto the single 2-hop path while the 3-hop paths sit idle. Conversely, if you let routers forward along non-shortest paths naively, packets loop forever.

I wanted to know—not asymptotically on a 1,000-switch degree-64 hyperscale fabric, and not on paper, but *mechanically and empirically*—whether SprayPoint actually works on smaller, sparser networks ("SprayPoint at home"), where it breaks, and what happens when real TCP packets hit it.

Before running a single experiment, I needed a reference implementation whose verdicts I could trust completely. Here is how the core calculator, verifier, property shrinker, and performance passes came together.

---

## How SprayPoint routes without looping

Traditional Valiant load balancing sprays packets to a random intermediate switch and routes shortest-path from there—doubling path lengths across the board and requiring tunnel encapsulation or packet-header state to remember whether a packet has already visited its intermediate hop.

Section 5 of the RNG paper avoids per-packet tunnel state on the wire by splitting each router’s FIB into **two ingress contexts**:

1. **`Spray` (host ingress):** When a packet arrives from a locally attached server for a remote destination, the ingress router hashes the flow across **all active fabric neighbors**.
2. **`Pointing` (fabric ingress):** Once a packet traverses *any* fabric link, every subsequent router—**including the source router itself, if hop 2 happens to bounce right back through it**—looks up the destination in its `Pointing` table.

For `Pointing` to be loop-free, the pointing entries for each destination router $t$ have to form a directed acyclic sink graph (DAG) rooted at $t$. SprayPoint builds that DAG one destination at a time using parameters $(p, h, \ell)$:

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

Three subtleties in Section 5 matter enormously when you turn prose into code ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)):

- **Simultaneous level selection, then union:** At waypoint level $i$, every parent in $\text{WP}_{i-1}$ independently ranks its unassigned neighbors and picks up to $p$ of them. Selections are unioned *only after the entire level finishes*, so two parents are allowed to pick the same node in $\text{WP}_i$.
- **Cross-parent pointing:** When a node in $\text{WP}_i$ chooses its up-to-$h$ pointing nexthops into $\text{WP}_{i-1}$, it can pick *any* neighbor in $\text{WP}_{i-1}$, not just the parent(s) that originally recruited it.
- **Outer-ring shortcuts:** Nodes in the Outer Ring (`OR`) run unweighted multi-source BFS toward `IR` and pick up to $h$ neighbors that strictly decrease distance to `IR`. If one of those neighbors happens to land directly inside an earlier waypoint level $\text{WP}_k$, that’s completely legal—once the packet enters $\text{WP}_k$, the strict level-decreasing rule takes over and carries it home to $t$.

---

## Refusing silent fallbacks on small graphs

At hyperscale ($n = 1000, d = 64, p = 4, h = 2$), neighborhoods expand fast enough that the paper’s automatic level formula—the smallest integer $\ell \ge 1$ with $2 d^2 p^\ell \ge n$—almost never runs out of neighbors.

On an 8-router cube or a damaged degree-4 graph, degenerate cases happen constantly. What if a parent in $\text{WP}_{i-1}$ has fewer than $p$ unassigned neighbors? What if $\text{WP}_\ell$ swallows a cut such that `IR` is empty while `OR` still has stranded routers?

A tempting shortcut is to fall back to `SPF-ECMP` whenever SprayPoint gets stuck. **Don’t do that in a research prototype.** Silent fallbacks contaminate every downstream measurement: you think you’re measuring SprayPoint’s failure resilience when you’re actually measuring Dijkstra wearing a fake mustache.

Version 1 of [`algorithm.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/algorithm.md) makes two strict commitments:

1. **Typed `Unsupported` rejections, never fallback:** Under the default `Strict` policy, fewer than $p$ waypoint candidates returns `Unsupported { reason: "insufficient waypoint candidates" }`, and a non-empty `OR` with an empty `IR` returns `Unsupported { reason: "outer ring has no inner-ring target" }`. Failures never silently recompute `design_degree` or retune $\ell$.
2. **A strict boundary between `Unsupported` and `InvalidForwarding`:** An `Unsupported` graph is an honest refusal to construct a FIB. If the calculator *does* emit a `ForwardingState`, that state must be 100% valid and loop-free across *every* possible ECMP choice—otherwise it’s a bug in my code (`InvalidForwarding`), not a property of the topology.

To bootstrap a small deterministic test fixture that *does* pass strict construction under every single-link and single-router failure, I wrote a tiny seed scanner for the 8-node, degree-3 hypercube at $(p, h, \ell) = (1, 1, 1)$. Seed `72555` survived every single fault and became [`scenarios/cube.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scenarios/cube.json)—explicitly documented as a feasibility fixture rather than proof that arbitrary small seeds succeed.

---

## Proving every hop honest in 18 lines of Rust

How do you know a calculated `ForwardingState` has no forwarding loops?

Tracing 256 random flows per host pair only tests the paths your hash function happened to visit. Instead, `spraypoint-core` separates route calculation from an **independent all-choices graph verifier** ([`crates/spraypoint-core/src/verify.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/verify.rs)).

First, the verifier checks that every installed interface, link, neighbor, ingress context, and host prefix matches physical reality, and that physically disconnected components receive explicit `Unreachable` entries. Then, for each reachable destination host, it builds the reverse graph of *every* installed `Pointing` nexthop and strips sinks backward from the destination using Kahn’s algorithm:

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

A router `p` enters `queue` only after **every single nexthop** in its pointing group has been proven to terminate at `host.router`. If even one branch of one ECMP group anywhere in the fabric can enter a cycle or blackhole, `remaining[p]` never hits zero, `resolved != reachable`, and `validate_forwarding` aborts the calculation. And what about the first hop in `Context::Spray`? Because every active fabric link transitions unconditionally into `Context::Pointing` at the receiving router, proving that every reachable router terminates in `Pointing` automatically proves that *any* initial spray choice terminates in at most $1 + \text{depth}(\text{Pointing})$ hops—even when hop 2 visits the source router a second time!

In the simulator’s flow tracer, loop detection mirrors this exact invariant: it tracks `(router, context)` pairs rather than bare `router` IDs, permitting the legitimate `(source, Spray) -> (neighbor, Pointing) -> (source, Pointing)` bounce while flagging any repeated `(router, Pointing)` visit immediately.

---

## Unfiltered property testing and deterministic digests

To make reproducibility non-negotiable, nothing in `spraypoint-core` touches `DefaultHasher`, `HashMap` iteration order, wall-clock time, or OS randomness:

- All ranking and flow selection folds fields through SplitMix64’s exact wrapping finalizer (`mix(acc ^ (field + 1))`), breaking hash ties by numeric `Id`.
- Canonical JSON serializes structs in fixed declaration order with `BTreeMap` keys and sorted semantic sets, streaming through a 64 KiB buffer directly into domain-separated `BLAKE3` so hashing a million-entry FIB never materializes a duplicate JSON syntax tree.

With determinism locked down, I pointed `proptest` at the calculator and event runner ([`docs/testing.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/testing.md)) under one iron rule: **never filter generated topologies by whether SprayPoint likes them.**

Across 1,024 generated path-plus-extra-edge topologies and 256 stateful 64-event timelines (interleaving router/link/interface failures, stale topology views, partial per-router `ReconcilePlan` interruptions at arbitrary operation cuts, and full restorations):

- On the adversarial tiny-graph generator, strict SprayPoint succeeded end-to-end on **160** scenarios and returned typed `Unsupported` on **864**—with **zero** `InvalidForwarding` bugs.
- `SPF-ECMP` succeeded on all 1,280 scenarios as an unconditional baseline.
- Every partial reconciliation cut converged to the exact target FIB on retry and became a zero-op on repeat.
- Injecting a deliberate SPF bug verified that `proptest` shrinks the failing timeline (up to 4,096 iterations) and dumps a standalone replayable JSON file to `target/spraypoint-failures/<digest>.json`.

---

## Making 1,000 routers fast without changing a single output byte

Next came the paper-scale sanity check: **1,000 routers, degree 64, `p = 4, h = 2`, 16,000 permutation flows** ([`docs/performance.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/performance.md)).

A 1,000-router degree-64 fabric has 1,000,000 `(router, destination)` pairs across two tables; its canonical JSON FIB alone is **295,333,146 bytes** (~295 MB). My first straightforward implementation (`mqzpypox`) worked and produced golden result digest `537ec34e5471d1adc3008ad39483bd2a237277efd2b53801d535c2c3878ffdfe`, but it hurt: **24.94 seconds** end-to-end CLI wall time and **1,892 MiB** peak RSS.

Because the canonical JSON digest and 120 differential edge-case scenarios gave me an exact byte-for-byte oracle, I could optimize aggressively across three passes without worrying about silent semantic drift:

| Pass | Key mechanical changes | Calc + Verify (`scale`) | Full 1,000-router CLI | Peak RSS |
| --- | --- | ---: | ---: | ---: |
| **Baseline** (`mqzpypox`) | Naive `BTreeMap` BFS, linear prefix scan, `Vec` JSON hashing | 11.86 s | 24.94 s | 1,892 MiB |
| **Pass 1** (`rkyomyyy`) | Streamed 64 KiB BLAKE3 hashing, borrowed sorted-array LPM index, reusable BFS scratch, per-router diffing | 4.10 s | 7.52 s | 696 MiB |
| **Pass 2** (`uumxmllv`) | Dense `RoutingWorkspace`, `select_nth_unstable` candidate partitioning, persistent observation caches | **1.04 s** | 4.47 s | 715 MiB |
| **Pass 3** (`tktpuyrk`) | `Shared<RouterFib>` COW + headerless `SharedSlice<Nexthop>` shared across hosts & op logs | 1.04 s | **4.15 s** | **396.5 MiB** |

A few details from those passes were fun in their own right:

- **Partitioning beats sorting:** When a degree-64 parent ranks ~60 candidate neighbors to pick $p = 4$, sorting all 60 hashes is wasted work. `ranked.select_nth_unstable(count)` partitions the top $p$ in linear time while preserving deterministic hash-tie behavior (checked by an explicit modulo-collision unit test).
- **Eliminating spare `Vec` headers at 1M groups:** Replacing `Vec<Nexthop>` with a single-allocation `Arc<[Nexthop]>` wrapper (`SharedSlice<Nexthop>`) and sharing slices across hosts attached to the same router cut heap allocation calls by **68%** (`5.65M → 1.81M`) and dropped peak RSS below 400 MiB.
- **Benchmarking `rkyv 0.8.18` zero-copy archives:** Serializing that 295.3 MB JSON FIB into a validated `rkyv` archive shrank it by **61%** (`114.1 MB`) and cut cold read/validation time from `753.8 ms` (JSON decode) to **`73.0 ms`** (~10.3× faster)—though full native deserialization gave back most of the speedup (`323 ms`), proving that binary archives are only worth adopting if consumers query the archived bytes directly.
- **A lurking `serde_json` footgun caught by round-trip probing:** Testing full `SimulationResult` deserialization exposed that `ForwardingOperation::SetIngress`—an internally tagged `#[serde(tag = "op")]` enum containing a `BTreeMap<u32, Context>`—failed to deserialize its own JSON (`invalid type: string "0", expected u32`) because `serde_json` buffers internally tagged enum payloads into `serde_json::Value`, turning map keys into strings! Writing an explicit key decoder (`woxlmnyu`) fixed full result round-tripping without changing a single byte of the v1 wire format.

Across all three passes, the 1,000-router CLI digest stayed `537ec34e5471d1adc3008ad39483bd2a237277efd2b53801d535c2c3878ffdfe`.

---

## Takeaway—and the next question

At this point I had a fast, deterministic SprayPoint engine with an all-choices DAG proof. On paper and in memory, two-context forwarding worked cleanly at both 8 routers and 1,000 routers.

But simulators forgive sins that real network stacks punish. Can you actually install a two-context SprayPoint FIB into unmodified Linux kernels and DPDK/VPP routers without writing custom packet-forwarding code, keep them converged from distributed IS-IS without a shadow database, and survive router-by-router updates?

That’s **[Part 2: Same FIB, Real Packets](02-same-fib-real-packets.md)**.

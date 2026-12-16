# Part 14: Swapping the DAG Underneath — `ShortestPathDag`, `Slack1Dag`, and Where AWS’s Waypoint Rings Actually Earn Their Keep

*Part 14 of [SprayPoint at Home](./). Previous: [Part 13: Loop-Free Multipath à la Carte](13-loop-free-multipath-a-la-carte.md). Next: [Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP](15-dag-zoo-and-wcmp-valleys.md).*

Look back at the Safe-Haskell kernel in [Part 13](13-loop-free-multipath-a-la-carte.md#2-the-1-bit-safety-kernel-in-safe-haskell--gadts):

```haskell
type DagBuilder = Graph -> Router -> Maybe PointingDAG  -- must pass `verifyPointingDAG`
verifyPointingDAG :: Graph -> Router -> Map Router Group -> Maybe PointingDAG
```

`PointingDAG` and `verifyPointingDAG` never mention AWS’s $(p, h, \ell)$ waypoint rings (`WP0 .. WPℓ -> IR -> OR`). Every guarantee in Parts 1–12—reverse-Kahn loop-freedom, asynchronous per-router `AdaptiveHopDecay`, `spray_dedup` invariant `NHA_GROUP` IDs, RCU `PutGroup` updates, and L4-blind coexistence of TCP, MPTCP, and Go-Back-N RoCEv2—requires only that `POINTING_TABLE` be *some* acyclic destination-rooted sink DAG.

That raises a direct ablation question: **if we keep the 1-bit `Spray -> Pointing` transition, hop-1 WCMP decay, and host transport stack unchanged, and replace $(p, h, \ell)$ waypoint rings with 100%-admissible sink DAGs, what happens to admissibility, hop count, peak load, and ECMP fan-out from $n = 2$ to $n = 1{,}000$?**

We made `PointingDag` a pluggable axis in [`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs), ran a multi-scale simulation ablation ([`dag_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/dag_ablation.rs)), and executed 8 Linux 7.3.7 KVM VMs (**Campaign 14**, 185 compared cells; full per-$n$ and per-VM tables in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)).

---

## 1. Three `PointingDag` Constructors

Merging two edge-disjoint spanning trees (2-EDST) into a single `POINTING_TABLE` does not work: the union of two arbitrary spanning trees is generally cyclic ($u \to v$ in Tree 1, $v \to u$ in Tree 2) unless packets carry extra tree-ID bits on the wire. Instead, [`PointingDag`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) provides three single-table acyclic constructors behind `SPRAY_TABLE` (`10000`):

```rust
pub enum PointingDag {
    /// Original AWS SprayPoint `(p, h, l)` multi-level waypoint rings (`WP0..WP_l -> IR -> OR`).
    WaypointRings { params: Params },
    /// Exact BFS shortest-path sink DAG (`dist(v, t) == dist(u, t) - 1`).
    /// Optional `max_fanout` caps pointing ECMP group size via SplitMix64 ranking.
    ShortestPathDag { max_fanout: Option<usize> },
    /// Deterministic shell-anchor 1-slack DAG: direct neighbors (`D_1`) point to `t`;
    /// in shells `D_k` (`k >= 2`), hash-chosen anchors point strictly to `D_{k-1}`
    /// while non-anchors point to `D_{k-1}` plus neighboring anchors in `D_k`.
    Slack1Dag { max_fanout: Option<usize> },
}
```

Downstream machinery—`compute_point_hops`, `spray_dedup`, `NormalizedHopDecay`, `AdaptiveHopDecay`, `validate_forwarding`, `spraypoint-linux`, `spraypoint-vpp`, `flowlet.bpf.c`, and `roce_bench.c`—runs unchanged across all three.

Let $D_k = \{u : \text{dist}(u, t) = k\}$ be the unweighted BFS shells from $t$:
- **`ShortestPathDag`:** Every $u \neq t$ in $t$’s component points to all neighbors $v \in D_{k-1}$. Every shell $D_k$ ($k \ge 1$) has at least one edge into $D_{k-1}$, $\text{dist}(v, t) < \text{dist}(u, t)$ strictly decreases on every hop, $\text{point\_hops}[u] = \text{dist}(u, t)$ is minimal, and on a healthy 2-tier Clos every spine sits at $\Delta = 0$.
- **`Slack1Dag`:** Direct neighbors ($u \in D_1$) point straight to $t$. For shells $k \ge 2$, each router $u \in D_k$ is marked deterministically as an **anchor** (`hash(seed, [t, u, 0x51ac1da6]) & 1 == 0`) or **non-anchor**: anchors point strictly to $D_{k-1}$, while non-anchors point to $D_{k-1}$ plus neighboring anchors in $D_k$. Under the lexicographic rank

  $$R(u) = \begin{cases} (0, 0) & u = t \\ (1, 0) & u \in D_1 \\ (\text{dist}(u, t),\, 0) & u \in D_{\ge 2},\; \text{anchor}(u) \\ (\text{dist}(u, t),\, 1) & u \in D_{\ge 2},\; \neg\text{anchor}(u) \end{cases}$$

  every edge $(u \to v)$ strictly decreases $R$, giving acyclicity and non-empty reachability on 100% of connected undirected graphs for every seed, with at most one lateral hop per distance shell. Both constructors preserve `PutGroup`-only adaptive transitions across $\gamma = 16 \to 2$ and pass `validate_forwarding` under heterogeneous per-router decay assignments.

---

## 2. 100.00% Admissibility Across Small, Damaged, and Clos Graphs

Running [`dag_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/dag_ablation.rs) across all 12,112 non-isomorphic connected graphs ($n = 2 \dots 8$), [Part 2](02-same-fib-real-packets.md)’s damaged 128-router expanders (2 adjacent links down), and Clos / Fat-Tree topologies:

| Topology Set | Trials | `WaypointRings` (Strict) | `WaypointRings` (Bounded) | `ShortestPathDag` | `Slack1Dag` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **All connected graphs ($n = 2 \dots 8$)** | 12,112 | 321 (2.65%) | 10,130 (83.64%) | **12,112 (100.00%)** | **12,112 (100.00%)** |
| **`regular(128, 8)` & `(128, 6)`, 2 adj. links down** | 40 | 36 / 40 (90.0%) | 40 / 40 | **40 / 40 (100.0%)** | **40 / 40 (100.0%)** |
| **2-tier Clos (`clos(16, 4)` & `clos(32, 6)`)** | 2 | 0 / 2 (0.0%) | 0 / 2 | **2 / 2 (100.0%)** | **2 / 2 (100.0%)** |
| **3-tier Fat-Tree (`k = 4` & `k = 6`)** | 2 | 2 / 2 (100.0%) | 2 / 2 | **2 / 2 (100.0%)** | **2 / 2 (100.0%)** |

In the multi-scale sweep below, strict `WaypointRings` ($p = 2, h = 2, \ell = 1$) also rejected an intact `regular(16, 6)` graph (`seed = 2`, `"insufficient waypoint candidates"`), while `ShortestPathDag` and `Slack1Dag` accepted every intact and damaged graph.

---

## 3. Multi-Scale Ablation ($n = 16 \to 1{,}000$) and Matched ASIC Fan-Out (`max_fanout = h`)

Uncapped `Slack1Dag` beat `WaypointRings` on `regular(1000, 64)` `perm-16` (0.350× vs. 0.400× `SPF-ECMP`), but did so using 18.26 pointing nexthops per destination instead of 1.93. Because every candidate edge in `ShortestPathDag` and `Slack1Dag` strictly decreases $R(u)$, retaining the top $\min(\text{candidates}, h)$ SplitMix64-ranked parents preserves 100% admissibility and loop-freedom at identical ASIC table fan-out (`--only-matched-h` at $n = 128, 1000$; 5 seeds up to $n = 128$, 3 seeds at $n = 1000$; peak utilization relative to `SPF-ECMP`):

| Fabric, Cap, & Workload | `SPF-ECMP` (hops) | `WaypointRings` Uniform (hops, fan) | `ShortestPathDag` Uniform (hops, fan) | `Slack1Dag` Uniform (hops, fan) | `WaypointRings` `nd4` | `ShortestPathDag` `nd4` | `Slack1Dag` `nd4` |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: |
| **`regular(16, 6)` uncapped `perm-16`** | 1.000× (1.53h) | 0.892× (2.60h, 1.54) | **0.817×** (2.51h, 1.89) | 0.899× (2.60h, 2.39) | 1.031× | 0.949× | **0.888×** |
| **`regular(32, 6)` uncapped `perm-16`** | 1.000× (2.01h) | 0.785× (3.29h, 1.51) | **0.665×** (3.01h, 1.93) | 0.685× (3.20h, 2.48) | 0.912× | **0.796×** | 0.863× |
| **`regular(32, 6)` uncapped `all-pairs-4`** | 1.000× (2.04h) | 1.607× (3.28h, 1.51) | **1.367×** (3.01h, 1.93) | 1.443× (3.21h, 2.48) | 1.108× | **1.018×** | 1.126× |
| **`regular(128, 16)` `h=4` `perm-16`** | 1.000× (1.96h) | 0.468× (3.33h, 2.98) | 0.489× (2.95h, 2.17) | **0.463×** (3.27h, 2.89) | 0.808× | 0.810× | **0.791×** |
| **`regular(128, 16)` `h=4` `hub-16`** | 1.000× (1.97h) | 1.226× (3.36h, 2.98) | **1.040×** (2.97h, 2.17) | 1.200× (3.28h, 2.89) | 1.021× | **1.007×** | 1.057× |
| **`regular(1000, 64)` `h=2` `perm-16`** | 1.000× (1.95h) | **0.356×** (3.65h, 1.93) | 0.432× (2.95h, 1.88) | 0.385× (3.35h, 1.91) | 0.820× | 0.820× | **0.787×** |
| **`regular(1000, 64)` `h=2` `hub-16`** | 1.000× (1.94h) | 1.478× (3.65h, 1.93) | **1.129×** (2.95h, 1.88) | 1.226× (3.36h, 1.91) | 1.053× | **1.028×** | 1.065× |

Two regimes separate cleanly across scale:

1. **Up to 128 switches, waypoint rings are unnecessary:** Across `regular(16, 6)` through `regular(128, 8)`, `1-hop Spray -> ShortestPathDag` lowers both peak load (-5% to -15%) and hop count relative to `WaypointRings`. At this scale, the load-balancing gain comes almost entirely from hop-1 `Spray`, not from the ring hierarchy.
2. **Matched $h = 2$ on `regular(1000, 64)` isolates `WaypointRings`’ exact niche:** Under *unweighted* `Uniform` spray on `perm-16`, `WaypointRings` wins (0.356× vs. 0.385× `Slack1Dag(h=2)` and 0.432× `ShortestPathDag(h=2)`) because $p = 4$ `WP1` recruitment balances convergence across `WP0` parents when pointing fan-out is capped at 2, whereas uniform $h = 2$ pruning of a BFS DAG discards more than half its parents (4.63 down to 1.88). On unweighted `hub-16` (-24% peak load) and under `nd4` hop-decay weights, `ShortestPathDag` and `Slack1Dag` win at the same $h = 2$ cap.

---

## 4. Campaign 14: Linux 7.3.7 KVM Validation (8 / 8 VMs, 185 Cells)

We ran all 8 Campaign 14 KVM VMs via [`scripts/run-sokk02-dag.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-dag.sh) on `sokk-02` across CUBIC, DCTCP, BBR, MPTCP, FlowCut, mixed 64 KB RPC mice, and `rdma_rxe` RoCEv2 (grouped summary below; per-VM table in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Campaign 14 Stratum (185 cells) | `Slack1Dag` vs. AWS | `ShortestPathDag` vs. AWS | Geomean vs. `SPF-ECMP` (`Slack1` / `SPF` / AWS) | Mice p99 vs. AWS (`Slack1` / `SPF`) |
| :--- | ---: | ---: | :--- | :--- |
| **16-switch RoCEv2** (`d=6, 8`, 50 cells) | **+1.18%** | +1.12% | +12.1% / +12.1% / +10.8% | **-7.09%** / -4.40% |
| **16-switch TCP + mixed FCT** (48 cells) | +0.27% | **+1.81%** | +2.6% / **+4.3%** / +2.4% | -3.81% / **-4.80%** |
| **32-switch TCP & RoCEv2** (`d=6, 8`, 66 cells) | -1.01% | -3.08% | +32.5% / +29.7% / **+33.8%** | — |
| **All 7 Expanders Combined** (164 cells) | **+0.03%** | -0.39% | **+16.72%** / +16.22% / +16.68% | -4.64% / **-4.71%** |
| **Healthy `clos(16, 4)` RoCEv2** (21 cells) | *AWS inadmissible* | *AWS inadmissible* | -0.63% / **+0.08%** / *N/A* | — (`0` `PutGroup` churn) |

Three takeaways summarize the kernel runs:

1. **Expander parity with lower RPC tail latency:** Across all 164 expander cells, `Slack1Dag` ties `WaypointRings` (+0.03% geomean goodput, 41 vs. 42 cell wins, both +16.7% over `SPF-ECMP`) while cutting mixed 64 KB RPC mice p99 by 4.64% (-4.71% for `ShortestPathDag`), and both DAGs beat `WaypointRings` on every 16-switch VM (+0.6% to +2.2%). At 32 switches, `Slack1Dag` won `tcp-32-d6` (+2.03%) while `WaypointRings` edged ahead on `tcp-32-d8` (-2.43%) and `roce-32-d6` (-2.32%) specifically on `elephant-pairs`, where deterministic shortest-path/anchor tie-breaks reconverge spray branches onto shared pointing links.
2. **Exact live Clos recovery (`clos(16, 4)`):** Where `WaypointRings` rejects 0/1, both `ShortestPathDag` and `Slack1Dag` booted on `clos(16, 4)`, sprayed across all 4 spines (`0.0000` OOO), and matched native Clos ECMP across all 21 cells (+0.08% / -0.63% geomean).
3. **Why healthy Clos recovery has zero churn:** On a healthy bipartite 2-tier `clos(16, 4)`, BFS shell $D_2$ (the other 15 leaves) has no intra-shell edges—so `Slack1Dag` and `ShortestPathDag` build the identical pointing DAG—and all 4 spines sit at $\Delta = 0$, so `AdaptiveHopDecay` installs identical `[1:1:1:1]` weights across $\gamma \in [2..16]$ with 0 `PutGroup` updates (small per-cell differences reflect 4-spine ephemeral QP source-port draws across $n = 2$ repeats). Non-trivial Clos spine and valley weighting activates once link failures break $\Delta = 0$ symmetry.

```sh
# 12,112-graph census + damaged-fabric + n=16..1000 ablation (~2 min):
nix develop -c cargo run --release -p spraypoint-experiments --example dag_ablation
nix develop -c cargo run --release -p spraypoint-experiments --example dag_ablation -- --only-matched-h

# Linux 7.3.7 KVM Campaign 14 (8 VMs, 185 cells on sokk-02):
./scripts/run-sokk02-dag.sh
```

[Part 15](15-dag-zoo-and-wcmp-valleys.md) expands `PointingDag` to nine constructors and tests damaged Clos and 3-tier Fat-Trees directly against Google WCMP.

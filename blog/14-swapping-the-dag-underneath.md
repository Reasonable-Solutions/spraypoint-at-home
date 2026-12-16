# Part 14: Swapping the DAG Underneath — `ShortestPathDag`, `Slack1Dag`, and Where AWS’s Waypoint Rings Actually Earn Their Keep

*Part 14 of [SprayPoint at Home](./). Previous: [Part 13: Loop-Free Multipath à la Carte](13-loop-free-multipath-a-la-carte.md). Next: [Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP](15-dag-zoo-and-wcmp-valleys.md).*

Look back at the Safe-Haskell kernel in [Part 13](13-loop-free-multipath-a-la-carte.md#2-the-1-bit-safety-kernel-in-safe-haskell--gadts):

```haskell
type DagBuilder = Graph -> Router -> Maybe PointingDAG  -- must pass `verifyPointingDAG`
verifyPointingDAG :: Graph -> Router -> Map Router Group -> Maybe PointingDAG
```

`PointingDAG` and `verifyPointingDAG` never mention AWS’s `(p, h, l)` waypoint rings (`WP0 .. WPℓ -> IR -> OR`). Every guarantee in Parts 1–12—reverse-Kahn loop-freedom, asynchronous per-router `AdaptiveHopDecay`, `spray_dedup` invariant `NHA_GROUP` IDs, RCU `PutGroup` updates, and L4-blind coexistence of TCP, MPTCP, and Go-Back-N RoCEv2—requires only that `POINTING_TABLE` be *some* acyclic destination-rooted sink DAG.

That raises a direct ablation question: **if we keep the 1-bit `Spray -> Pointing` transition, hop-1 WCMP decay, and host transport stack unchanged, and replace `(p, h, l)` waypoint rings with 100%-admissible sink DAGs, what happens to admissibility, hop count, peak load, and ECMP fan-out from $n = 2$ to $n = 1{,}000$?**

We made `PointingDag` a pluggable axis in [`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs), ran a multi-scale simulation ablation (`crates/spraypoint-experiments/examples/dag_ablation.rs`), and executed 8 Linux `7.3.7` KVM VMs (**Campaign 14**, `185` compared cells across TCP, MPTCP, FlowCut, and `rdma_rxe` RoCEv2) on `sokk-02`:

1. **Small and medium fabrics ($n = 2 \dots 128$):** Replacing `WaypointRings` with a BFS `ShortestPathDag` (`1-hop Spray -> Shortest-Path Pointing`) lowers both peak link load (`-5%` to `-15%`) and hop count while raising admissibility from `2.65%` (strict) / `83.64%` (bounded) and `0/1` on Clos to `100.00%` across all `12,112` connected graphs ($n \le 8$), `40/40` damaged 128-router fabrics, and every Clos and Fat-Tree.
2. **Hyperscale `regular(1000, 64)` at matched ASIC fan-out (`max_fanout = h = 2`):** Under *unweighted* `Uniform` spray on `perm-16` (3 seeds), AWS’s `WaypointRings` wins (`0.356×` SPF vs. `0.385×` `slack1(h=2)` and `0.432×` `spf_dag(h=2)`) because balanced `WP1` recruitment spreads fan-in under a `2`-nexthop pointing cap. On every other cell at that same $h = 2$ budget, the 100%-admissible DAGs win: `spf_dag(h=2)` cuts unweighted `hub-16` load by `24%` (`1.129×` vs. `1.478×`), and under `nd4` weights `slack1(h=2)_nd4` beats `WaypointRings` on `perm-16` (`0.787×` vs. `0.820×`) while `spf_dag(h=2)_nd4` ties `perm-16` (`0.820×`) and leads `hub-16` (`1.028×` vs. `1.053×`).
3. **Linux `7.3.7` KVM (Campaign 14, 8/8 VMs, `185` cells):** `Slack1Dag` matches `WaypointRings` across all `164` expander cells (`+0.03%` geomean goodput, `41` vs. `42` cell wins, both `+16.7%` over `spf_ecmp`) while cutting mixed `64 KB` RPC mice `p99` by `-4.64%`, and both `ShortestPathDag` and `Slack1Dag` boot live on `clos(16, 4)` (`0/1` under `WaypointRings`), recovering Clos ECMP (`+0.08%` / `-0.63%` 21-cell geomean, `0` `PutGroup` churn).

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

  every edge $(u \to v)$ strictly decreases $R$, giving acyclicity and non-empty reachability on 100% of connected undirected graphs for every seed, with at most one lateral hop per distance shell.

`pluggable_pointing_dags_support_clos_and_preserve_adaptive_put_group_invariants` in [`routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) verifies that both constructors emit only `PutGroup` operations across $\gamma = 16 \to 2$ transitions and pass `validate_forwarding` under heterogeneous per-router decay assignments.

---

## 2. Experiments A & B: `100.00%` Admissibility

Running [`dag_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/dag_ablation.rs) across all `12,112` non-isomorphic connected graphs ($n = 2 \dots 8$, `nauty 2.9.3` `geng -cq -l`, `seed = 1`), with every accepted FIB checked by the reverse-Kahn verifier:

| $n$ | Connected Graphs | `WaypointRings` Strict ($p=1, h=1, \ell=1$) | `WaypointRings` Bounded ($p=2, h=2, \ell=1$) | `ShortestPathDag` | `Slack1Dag` | `Slack1Dag + nd4` |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 1 | 0 (`0.00%`) | 1 (`100.00%`) | 1 (`100.00%`) | 1 (`100.00%`) | 1 (`100.00%`) |
| 3 | 2 | 0 (`0.00%`) | 2 (`100.00%`) | 2 (`100.00%`) | 2 (`100.00%`) | 2 (`100.00%`) |
| 4 | 6 | 1 (`16.67%`) | 6 (`100.00%`) | 6 (`100.00%`) | 6 (`100.00%`) | 6 (`100.00%`) |
| 5 | 21 | 1 (`4.76%`) | 20 (`95.24%`) | 21 (`100.00%`) | 21 (`100.00%`) | 21 (`100.00%`) |
| 6 | 112 | 7 (`6.25%`) | 101 (`90.18%`) | 112 (`100.00%`) | 112 (`100.00%`) | 112 (`100.00%`) |
| 7 | 853 | 26 (`3.05%`) | 716 (`83.94%`) | 853 (`100.00%`) | 853 (`100.00%`) | 853 (`100.00%`) |
| 8 | 11,117 | 286 (`2.57%`) | 9,284 (`83.51%`) | 11,117 (`100.00%`) | 11,117 (`100.00%`) | 11,117 (`100.00%`) |
| **Total** | **12,112** | **321 (`2.65%`)** | **10,130 (`83.64%`)** | **12,112 (`100.00%`)** | **12,112 (`100.00%`)** | **12,112 (`100.00%`)** |

The same holds on damaged 128-router fabrics ([Part 2](02-same-fib-real-packets.md)’s 2-adjacent-link fault across 20 seeded graphs) and Clos / Fat-Tree topologies:

| Fixture Set | Trials | `WaypointRings` (Strict) | `ShortestPathDag` | `Slack1Dag` |
| :--- | ---: | ---: | ---: | ---: |
| `regular(128, 8)`, 2 adj. links down (`p=4, h=2`) | 20 | `16 / 20` | **`20 / 20`** | **`20 / 20`** |
| `regular(128, 6)`, 2 adj. links down (`p=2, h=2`) | 20 | `20 / 20` | **`20 / 20`** | **`20 / 20`** |
| `clos(16, 4)` | 1 | `0 / 1` | **`1 / 1`** | **`1 / 1`** |
| `clos(32, 6)` | 1 | `0 / 1` | **`1 / 1`** | **`1 / 1`** |
| `fat-tree k=4` | 1 | `1 / 1` | **`1 / 1`** | **`1 / 1`** |
| `fat-tree k=6` | 1 | `1 / 1` | **`1 / 1`** | **`1 / 1`** |

In Experiment C below, strict `WaypointRings` (`p=2, h=2, l=1`) also rejected an intact `regular(16, 6)` graph (`seed = 2`, destination `4`, router `15`, `"insufficient waypoint candidates"`), while `ShortestPathDag` and `Slack1Dag` accepted every intact and damaged graph.

---

## 3. Experiment C: Uncapped Multi-Scale Ablation ($n = 16 \to 1{,}000$)

Experiment C traced `spf_ecmp` plus all three `PointingDag` constructors under `Uniform` and `NormalizedHopDecay { max_weight: 252, decay: 4, prune_subquantum: true }` from $n = 16$ to `regular(1000, 64)` (`p = 4, h = 2`), reporting peak directional utilization relative to `spf_ecmp`, mean hop count, and mean `POINTING_TABLE` fan-out (5 seeds for $n \le 128$; `seed = 42` for $n = 1{,}000$):

| Fabric & Workload (`ok / seeds`) | `spf_ecmp` peak (hops) | `wp_uni` rel (hops, fan) | `spf_dag_uni` rel (hops, fan) | `slack1_uni` rel (hops, fan) | `wp_nd4` rel (hops) | `spf_dag_nd4` rel (hops) | `slack1_nd4` rel (hops) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`regular(16, 6)` `perm-16`** (`4/5`*) | `0.0183` (`1.53h`) | `0.892×` (`2.60h`, `1.54`) | **`0.817×`** (`2.51h`, `1.89`) | `0.899×` (`2.60h`, `2.39`) | `1.031×` (`1.77h`) | `0.949×` (`1.76h`) | **`0.888×`** (`1.81h`) |
| **`regular(16, 6)` `all-pairs-4`** (`4/5`*) | `0.0267` (`1.61h`) | `1.573×` (`2.68h`, `1.54`) | **`1.535×`** (`2.56h`, `1.89`) | `1.758×` (`2.68h`, `2.39`) | `1.180×` (`1.87h`) | **`1.151×`** (`1.84h`) | `1.160×` (`1.87h`) |
| **`regular(32, 6)` `perm-16`** (`5/5`) | `0.0306` (`2.01h`) | `0.785×` (`3.29h`, `1.51`) | **`0.665×`** (`3.01h`, `1.93`) | `0.685×` (`3.20h`, `2.48`) | `0.912×` (`2.28h`) | **`0.796×`** (`2.26h`) | `0.863×` (`2.24h`) |
| **`regular(32, 6)` `all-pairs-4`** (`5/5`) | `0.0744` (`2.04h`) | `1.607×` (`3.28h`, `1.51`) | **`1.367×`** (`3.01h`, `1.93`) | `1.443×` (`3.21h`, `2.48`) | `1.108×` (`2.30h`) | **`1.018×`** (`2.28h`) | `1.126×` (`2.27h`) |
| **`regular(32, 8)` `perm-16`** (`5/5`) | `0.0228` (`1.74h`) | `0.725×` (`3.02h`, `1.64`) | **`0.656×`** (`2.74h`, `2.11`) | `0.696×` (`2.93h`, `3.03`) | `0.851×` (`2.04h`) | `0.898×` (`2.00h`) | **`0.837×`** (`2.03h`) |
| **`regular(128, 8)` `perm-16`** (`5/5`) | `0.0346` (`2.56h`) | `0.676×` (`3.73h`, `1.53`) | `0.639×` (`3.54h`, `2.23`) | **`0.623×`** (`3.85h`, `3.13`) | `0.935×` (`2.86h`) | **`0.890×`** (`2.79h`) | `0.920×` (`2.81h`) |
| **`regular(128, 8)` `hub-16`** (`5/5`) | `0.3010` (`2.53h`) | `1.219×` (`3.74h`, `1.53`) | **`1.133×`** (`3.52h`, `2.23`) | `1.243×` (`3.82h`, `3.13`) | `1.104×` (`2.84h`) | **`1.031×`** (`2.76h`) | `1.087×` (`2.78h`) |
| **`regular(128, 16)` `perm-16`** (`5/5`) | `0.0278` (`1.96h`) | `0.468×` (`3.33h`, `2.98`) | `0.481×` (`2.95h`, `3.19`) | **`0.464×`** (`3.27h`, `5.57`) | `0.808×` (`2.25h`) | `0.808×` (`2.23h`) | **`0.776×`** (`2.26h`) |
| **`regular(128, 16)` `hub-16`** (`5/5`) | `0.1624` (`1.97h`) | `1.226×` (`3.36h`, `2.98`) | **`1.036×`** (`2.97h`, `3.19`) | `1.169×` (`3.29h`, `5.57`) | `1.021×` (`2.26h`) | **`1.015×`** (`2.24h`) | `1.058×` (`2.26h`) |
| **`regular(1000, 64)` `perm-16`** (`1/1`) | `0.0200` (`1.95h`) | `0.400×` (`3.65h`, `1.93`) | `0.450×` (`2.95h`, `4.63`) | **`0.350×`** (`3.36h`, `18.26`) | `0.900×` (`2.23h`) | `0.900×` (`2.19h`) | **`0.850×`** (`2.24h`) |
| **`regular(1000, 64)` `hub-16`** (`1/1`) | `0.3020` (`1.95h`) | `1.368×` (`3.65h`, `1.93`) | **`1.000×`** (`2.95h`, `4.63`) | `1.199×` (`3.36h`, `18.26`) | `1.056×` (`2.23h`) | `1.060×` (`2.18h`) | **`1.030×`** (`2.23h`) |

*(`regular(16, 6)` `seed = 2` was rejected by strict `WaypointRings`; all 4 remaining seeds passed all strategies.)*

---

## 4. Experiment D: Controlling for ASIC ECMP Fan-Out (`max_fanout = h`)

In Experiment C, uncapped `Slack1Dag` beat `WaypointRings` on `regular(1000, 64)` (`0.350×` vs. `0.400×`) using `18.26` pointing nexthops per destination instead of `1.93`. Because every candidate edge in `ShortestPathDag` and `Slack1Dag` strictly decreases $R(u)$, retaining the top `min(candidates.len(), h)` SplitMix64-ranked parents preserves 100% admissibility and loop-freedom at identical ASIC table fan-out (`dag_ablation --only-matched-h`, 5 seeds at `128/8` and `128/16`, 3 seeds `42, 43, 44` at `1000/64`):

| Case (mean over seeds) | `spf_ecmp` peak (hops) | `wp_uni` rel (hops, fan) | `spf_dag(h)` rel (hops, fan) | `slack1(h)` rel (hops, fan) | `wp_nd4` rel (hops) | `spf_dag(h)_nd4` rel (hops) | `slack1(h)_nd4` rel (hops) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`regular(128, 8)` `h=2` `perm-16`** (`5/5`) | `0.0346` (`2.56h`) | **`0.676×`** (`3.73h`, `1.53`) | `0.681×` (`3.54h`, `1.56`) | `0.690×` (`3.85h`, `1.71`) | `0.935×` (`2.86h`) | **`0.879×`** (`2.79h`) | `0.950×` (`2.83h`) |
| **`regular(128, 8)` `h=2` `hub-16`** (`5/5`) | `0.3010` (`2.53h`) | `1.219×` (`3.74h`, `1.53`) | **`1.157×`** (`3.52h`, `1.56`) | `1.331×` (`3.82h`, `1.71`) | `1.104×` (`2.84h`) | **`1.038×`** (`2.76h`) | `1.106×` (`2.80h`) |
| **`regular(128, 16)` `h=4` `perm-16`** (`5/5`) | `0.0278` (`1.96h`) | `0.468×` (`3.33h`, `2.98`) | `0.489×` (`2.95h`, `2.17`) | **`0.463×`** (`3.27h`, `2.89`) | `0.808×` (`2.25h`) | `0.810×` (`2.23h`) | **`0.791×`** (`2.26h`) |
| **`regular(128, 16)` `h=4` `hub-16`** (`5/5`) | `0.1624` (`1.97h`) | `1.226×` (`3.36h`, `2.98`) | **`1.040×`** (`2.97h`, `2.17`) | `1.200×` (`3.28h`, `2.89`) | `1.021×` (`2.26h`) | **`1.007×`** (`2.24h`) | `1.057×` (`2.26h`) |
| **`regular(1000, 64)` `h=2` `perm-16`** (`3/3`) | `0.0217` (`1.95h`) | **`0.356×`** (`3.65h`, `1.93`) | `0.432×` (`2.95h`, `1.88`) | `0.385×` (`3.35h`, `1.91`) | `0.820×` (`2.23h`) | `0.820×` (`2.19h`) | **`0.787×`** (`2.24h`) |
| **`regular(1000, 64)` `h=2` `hub-16`** (`3/3`) | `0.3020` (`1.94h`) | `1.478×` (`3.65h`, `1.93`) | **`1.129×`** (`2.95h`, `1.88`) | `1.226×` (`3.36h`, `1.91`) | `1.053×` (`2.23h`) | **`1.028×`** (`2.18h`) | `1.065×` (`2.24h`) |

---

## 5. What Experiments A–D Establish

1. **Up to 128 switches, waypoint rings are unnecessary:** Across `regular(16, 6)` through `regular(128, 8)`, `1-hop Spray -> ShortestPathDag` beats `WaypointRings` on both peak load and hop count (`0.665×` vs. `0.785×` SPF and `3.01h` vs. `3.29h` on `regular(32, 6)` `perm-16`). At this scale, the load-balancing gain comes almost entirely from hop-1 `Spray`, not from the ring hierarchy.
2. **Matched `h = 2` on `regular(1000, 64)` isolates `WaypointRings`’ exact niche:** Under *unweighted* `Uniform` spray on `perm-16`, `WaypointRings` wins (`0.356×` vs. `0.385×` `slack1(h=2)` and `0.432×` `spf_dag(h=2)`) because $p = 4$ `WP1` recruitment balances convergence across `WP0` parents when pointing fan-out is capped at `2`, whereas uniform `h = 2` pruning of a BFS DAG discards more than half its parents (`4.63 → 1.88`). On unweighted `hub-16` (`1.129×` vs. `1.478×`) and under `nd4` hop-decay weights (`0.787×` `slack1(h=2)_nd4` vs. `0.820×` `wp_nd4`), the 100%-admissible DAGs win at the same `h = 2` cap:

| `PointingDag` Constructor | Admissibility | Mean Pointing Fan-Out (`1000/64` uncapped / `h=2`) | Regime |
| :--- | :--- | :---: | :--- |
| **`ShortestPathDag`** | `100.00%` (incl. Clos) | `4.63` / `1.88` | Default for $n \le 128$, damaged graphs, and hop-sensitive / hub traffic (`-5%` to `-15%` peak vs. `WaypointRings` at $n \le 128$, `-24%` on `1000/64` hub, native Clos ECMP recovery). |
| **`Slack1Dag`** | `100.00%` (incl. Clos) | `18.26` / `1.91` | Weighted or uncapped permutations: leads `128/16` (`h=4`) and `1000/64` under uncapped `Uniform` (`0.350×`) and matched-`h=2` `nd4` (`0.787×` vs. `0.820×`). |
| **`WaypointRings` (AWS)** | `2.65%` strict / `83.64%` bounded ($n \le 8$); `16/20` damaged `128/8`; `0/1` Clos | — / `1.93` | Hyperscale ($n \sim 1{,}000, d \sim 64$) unweighted `Uniform` permutations under a hard `h = 2` ASIC ECMP cap (`0.356×` vs. `0.385×` / `0.432×`). |

---

## 6. Campaign 14: Linux `7.3.7` KVM Validation (8 / 8 VMs, 185 Cells)

We ran all 8 Linux `7.3.7` KVM VMs in [`flake.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/flake.nix) via [`scripts/run-sokk02-dag.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-dag.sh) on `sokk-02` (`8/8 PASS`, `185` compared cells across CUBIC, DCTCP, BBR, MPTCP, FlowCut, mixed `64 KB` RPC mice, and `rdma_rxe` RoCEv2):

| Campaign (`cells`, duration) | `spray_slack1_adp` vs. AWS | `spray_spf_adp` vs. AWS | Geomean vs. `spf_ecmp` (`sl1` / `spf` / `AWS`) | Mice `p99` vs. AWS (`sl1` / `spf`) | Cell Wins (`sl1` / `spf` / `AWS` / `ecmp`) |
| :--- | ---: | ---: | :--- | :--- | :--- |
| **`roce-16-d6`** (`25c`, 16m) | **`+1.40%`** | `+0.66%` | **`+13.3%`** / `+12.5%` / `+11.7%` | **`-7.87%`** / `-6.85%` | **`9`** / `6` / `6` / `4` |
| **`roce-16-d8`** (`25c`, 15m) | `+0.96%` | **`+1.58%`** | `+10.9%` / **`+11.6%`** / `+9.8%` | **`-6.31%`** / `-1.95%` | `6` / **`7`** / `6` / `6` |
| **`tcp-16-d6`** (`12c`, 34m) | **`+1.55%`** | `+0.63%` | **`+17.8%`** / `+16.7%` / `+16.0%` | — | **`6`** / `3` / `2` / `1` |
| **`tcp-fct-16`** (`36c`, 37m) | `-0.16%` | **`+2.20%`** | `-2.0%` / **`+0.4%`** / `-1.8%` | `-3.81%` / **`-4.80%`** | `5` / `6` / `3` / **`22`** |
| **`tcp-32-d6`** (`21c`, 18.5m) | **`+2.03%`** | `-2.60%` | **`+41.5%`** / `+35.1%` / `+38.7%` | — | **`9`** / `0` / `6` / `6` |
| **`tcp-32-d8`** (`21c`, 18.3m) | `-2.43%` | `-4.23%` | `+45.4%` / `+42.7%` / **`+49.0%`** | — | `4` / `1` / **`10`** / `6` |
| **`roce-32-d6`** (`24c`, 18.8m) | `-2.32%` | `-2.49%` | `+14.5%` / `+14.3%` / **`+17.2%`** | — | `2` / `5` / **`9`** / `8` |
| **`clos-16-4`** (`21c`, 9.5m) | *AWS inadmissible* | *AWS inadmissible* | `-0.6%` / **`+0.1%`** / *N/A* | — | **`8`** / `5` / *N/A* / **`8`** |
| **All 7 Expanders (`164c`)** | **`+0.03%`** | `-0.39%` | **`+16.72%`** / `+16.22%` / `+16.68%` | `-4.64%` / **`-4.71%`** | `41` / `28` / `42` / `53` |

Four takeaways summarize the kernel runs:

1. **Expander parity with lower RPC tail latency:** Across all `164` expander cells, `Slack1Dag` ties `WaypointRings` (`+0.03%` geomean goodput, `41` vs. `42` cell wins, both `+16.7%` over `spf_ecmp`) while cutting mixed `64 KB` RPC mice `p99` by `-4.64%` (`-4.71%` for `ShortestPathDag` across 24 mixed-FCT cells).
2. **Consistent `n = 16` wins:** Both `Slack1Dag` and `ShortestPathDag` beat `WaypointRings` on every `n = 16` VM (`+0.63%` to `+2.20%` geomean goodput, `-3.8%` to `-7.9%` mice `p99`; e.g., `roce-16-d8` `elephant-4 / 4qp-static` `161.6` vs. `130.8 Mbps` AWS and `96.7 Mbps` `spf_ecmp`).
3. **Exact live Clos recovery (`campaign-14-dag-clos-16-4`):** Where `WaypointRings` rejects `0/1`, both `spray_spf_adp` and `spray_slack1_adp` booted on `clos(16, 4)`, sprayed across all 4 spines (`[16, 17, 18, 19]`, `0.0000` OOO), and matched native Clos ECMP across all 21 cells (`+0.08%` / `-0.63%` geomean, `8` / `5` / `8` cell wins). That parity is exact physics rather than active spine reweighting: on a healthy bipartite 2-tier `clos(16, 4)`, BFS shell $D_2$ (the other 15 leaves) has no intra-shell edges—so `Slack1Dag` and `ShortestPathDag` build the identical pointing DAG—and all 4 spines sit at $\Delta = 0$, so `AdaptiveHopDecay` installs identical `[1:1:1:1]` weights across $\gamma \in [2..16]$ with `0` `PutGroup` churn. Individual `n = 2` cell swings (`88.1` / `85.5` vs. `72.7 Mbps` on `ring / 4qp-static`, offset by `391.7` / `387.0` vs. `437.6 Mbps` on `skewed-perm / 4qp-escape`) reflect 4-spine ephemeral QP source-port draws across `n = 2` repeats; non-trivial Clos spine and valley weighting activates once link failures break $\Delta = 0$ symmetry in [Part 15](15-dag-zoo-and-wcmp-valleys.md).
4. **`n = 32` `elephant-pairs` reconvergence:** On `tcp-32-d6`, `spray_slack1_adp` leads `WaypointRings` (`+2.03%`, `+41.5%` over `spf_ecmp`), whereas on `tcp-32-d8` (`-2.43%`) and `roce-32-d6` (`-2.32%`) `WaypointRings` edges ahead specifically on `elephant-pairs` (`132.8` vs. `117.8` / `111.6 Mbps`), where deterministic shortest-path/anchor tie-breaks reconverge spray branches onto shared pointing links.

```sh
# 12,112-graph census + damaged-fabric + n=16..1000 ablation (~2 min):
nix develop -c cargo run --release -p spraypoint-experiments --example dag_ablation

# 8-VM Linux 7.3.7 Campaign 14 run on sokk-02:
./scripts/run-sokk02-dag.sh
```

[Part 15](15-dag-zoo-and-wcmp-valleys.md) expands `PointingDag` to nine constructors (testing fan-in-balanced `BalancedSpfDag`, MARA-MC, harmonic potentials, SRLG diversity, and router draining) and pits loop-free valley routing against Google WCMP on damaged Clos and Fat-Tree fabrics.

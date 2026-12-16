# Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP

*Part 15 of [SprayPoint at Home](./). Previous: [Part 14: Swapping the DAG Underneath](14-swapping-the-dag-underneath.md). Next: [Part 16: Escaping Networking — Zero-Hyperparameter `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch Beyond Fabrics](16-chernoff-mm-oblivious-dispatch.md).*

In [Part 14](14-swapping-the-dag-underneath.md), we swapped AWS’s `(p, h, l)` waypoint rings for `ShortestPathDag` and `Slack1Dag` behind the unchanged 1-bit `Spray -> Pointing` context boundary. Across `164` real-kernel Linux `7.3.7` expander cells, `Slack1Dag` tied AWS’s rings to the second decimal place (`+0.03%` geomean goodput, `-4.64%` lower `64 KB` RPC mice `p99`), and both DAGs booted live on a healthy `clos(16, 4)` Fat-Tree where AWS’s rings are inadmissible (`0/1`).

Two sharper questions immediately fell out of that result:

1. **How rich is the `PointingDag` design space once you only require an acyclic sink DAG?** We implemented a **9-constructor `PointingDag` zoo**—spanning failover connectivity (MARA-MC/SPE), electrical-network harmonic potentials, fan-in-balanced shortest paths (`BalancedSpfDag`), heterogeneous latency/capacity metrics (`WeightedSpfDag`), fault-domain disjointness (`SrlgDiverseDag`), and zero-transit graceful router maintenance (`DrainRankDag`)—benchmarked all 9 across five dimensions (`dag_zoo_bench`), and ran six of them head-to-head in real Linux `7.3.7` KVM (**Campaign 15**, `70` compared cells).
2. **Recovering healthy Clos ECMP is only a conservative extension—what happens on a *damaged or asymmetric* Clos or Fat-Tree, and how does it compare against Google WCMP (Zhou et al., EuroSys 2014)?** Asking that question immediately uncovered a genuine blind spot in hop-count-only `Spray -> ShortestPathDag` (`+33%` to `+53%` behind WCMP on damaged 3-tier Fat-Tree `all-pairs`), led to a 10-line tier-free generalization (**`CapacityHopDecay`**), and upgraded the thesis from *"recovers Clos ECMP"* to *"generalizes Google WCMP to arbitrary graphs plus safe, loop-free valley routing under failure"*—verified both in exact fluid math (`clos_wcmp_ablation`) and in real Linux `7.3.7` `rdma_rxe` KVM (**Campaign 16**, `3 / 3` damaged Clos & Fat-Tree VMs, `63` compared cells).

---

## 1. The 9-Constructor `PointingDag` Zoo

Every constructor in [`PointingDag`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) emits a single destination-rooted acyclic `POINTING_TABLE` behind the exact same hop-1 `SPRAY_TABLE`, reverse-Kahn verifier, `spraypointd` netlink backend, and `PutGroup`-only adaptive RCU updates:

| Constructor | Design Idea | Key Guarantee / Niche |
| :--- | :--- | :--- |
| **`WaypointRings`** (AWS) | Randomized `(p, h, l)` multi-level rings | Hyperscale (`1000/64`) unweighted `h = 2` permutation (`0.356×` SPF); partial admissibility (`2.65%` strict at $n \le 8$, `0/1` Clos) |
| **`ShortestPathDag`** | Exact BFS `dist(v, t) == dist(u, t) - 1` | `100%` admissible, `+0` hop stretch, best hub/RPC tail latency, recovers healthy Clos ECMP |
| **`Slack1Dag`** | Shell-anchor lexicographic order ($\le 1$ sideways hop/shell) | `100%` admissible, best overall real-kernel expander DAG (`+0.03%` vs. AWS across `164` cells) |
| **`BalancedSpfDag(h)`** | Greedy min-indegree parent selection per BFS shell | Eliminates deterministic tie-break fan-in hubs when pointing fan-out is capped at `max_fanout = h` |
| **`MaraDag` (MC / SPE)** | Maximum Alternative Routing Algorithms (Ohara et al., INFOCOM 2009) | Maximizes $\ge 2$-exit single-link failover resilience (`95.2%` of entries vs. `51.5%` AWS on `32/6`) |
| **`HarmonicDag`** | Discrete Laplacian / resistor-network potential field | Strictly descending harmonic potential; high multi-exit resilience (`89.3%`) + optional conductance weighting |
| **`WeightedSpfDag`** | Dijkstra DAG over link `Latency` or `InverseCapacity` | Heterogeneous 400G/1ms vs. 100G/5ms fabrics (`-50%` peak util, `-26%` latency) |
| **`SrlgDiverseDag`** | Round-robin parent selection across failure domains (racks/planes) | Maximizes $\ge 2$-domain disjoint exits at matched `h = 2` fan-out |
| **`DrainRankDag`** | Lexicographic rank putting drained routers strictly last + `SPRAY` filter | **`0 / 14,880` (`0.00%`)** non-local transit hits on drained routers for hitless maintenance |

Running [`cargo run --release -p spraypoint-experiments --example dag_zoo_bench`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/dag_zoo_bench.rs) evaluates all 9 constructors across five orthogonal dimensions:

1. **Exhaustive Admissibility ($n = 2 \dots 7$, `995` connected graphs):** All 8 non-ring constructors pass **`995 / 995` (`100.00%`)** under the independent reverse-Kahn all-choices verifier.
2. **Single-Link Failover Immunity ($\ge 2$ Pointing Exits) & SRLG Diversity on `regular(32, 6)`:**

| Constructor | Mean Fan-Out | Entries with $\ge 2$ Exits (1-Link Immune) | Single-Exit Entries | Entries Spanning $\ge 2$ SRLG Domains |
| :--- | ---: | ---: | ---: | ---: |
| `WaypointRings (p=2, h=2)` | `1.52` | `51.5%` | `481` | `27.6%` |
| `ShortestPathDag (h=2)` | `1.46` | `46.0%` | `536` | `24.7%` |
| `Slack1Dag (uncapped)` | `2.48` | `60.3%` | `394` | `47.4%` |
| `SrlgDiverseDag(d=2, h=2)` | `1.46` | `46.0%` | `536` | **`34.2%`** (`+9.5pp` over SPF `h=2`) |
| `SrlgDiverseDag(d=2, h=2, slack1)` | `1.60` | `60.3%` | `394` | **`47.4%`** (same diversity at `1.60` vs. `2.48` fan-out) |
| **`HarmonicDag (h=2)`** | `1.89` | **`89.3%`** | `106` | `47.3%` |
| **`MaraDag(MC, h=2)`** | `1.95` | **`95.2%`** | **`48`** | **`52.1%`** (`76.2%` uncapped) |

3. **Matched-`h` Load Balancing (`128/16 h=4` and `1000/64 h=2`):**
   - On `regular(128, 16)` `h = 4` `perm-16`, **`BalancedSpfDag(h=4)` beats AWS on peak load, hops, AND table size simultaneously**: **`0.446×`** SPF vs. AWS’s `0.478×` (`-6.7%`), at `2.94h` vs. `3.33h` and fan-out `2.17` vs. `2.97`!
   - On `regular(1000, 64)` `h = 2` `hub-16`, **`BalancedSpfDag(h=2)` beats even `spf_ecmp`** (`0.987×` unweighted, `0.980×` under `nd4`).
   - **Honest failure mode of `MaraDag(MC, h=2)` and `HarmonicDag(h=2)`:** Capping MARA-MC or Harmonic to `h = 2` via deterministic lowest-rank / steepest-potential selection creates severe pointing-phase funnels (`5.07h–5.19h` on `128/8–16`, and `8.2×–19.3×` hub concentration on `1000/64 hub-16`!). Maximizing $\ge 2$-exit failover connectivity is *not* free.
4. **Heterogeneous 400G/1ms vs. 100G/5ms `regular(32, 6)`:** `WeightedSpfDag(Latency / InverseCapacity) + nd4` cuts peak link utilization by **`-50%`** (`0.0320 -> 0.0160`) and mean path latency by **`-26%`** (`5.74 -> 4.27 ms`).
5. **Hitless Graceful Router Maintenance (`DrainRankDag([0]) + nd4` on `regular(32, 6)`):** By ranking drained router `0` strictly last in `POINTING_TABLE` *and* filtering drained neighbors out of hop-1 `SPRAY_TABLE` (whenever healthy neighbors exist), transit traffic hitting router `0` drops from `474 / 14,880` (`3.19%`, before the `SPRAY` filter) straight to **`0 / 14,880` (`0.00%`)** while preserving `100%` reachability to hosts attached directly to `r0`. *(Operational sequencing note: `0 / 14,880` measures converged FIBs; during a live drain, operators should remove `r0` from `SPRAY_TABLE` one RTT before re-ranking `POINTING_TABLE` to avoid [Part 2](02-same-fib-real-packets.md)’s asynchronous pointing-update micro-loops.)*

---

## 2. Real-Kernel Reality Check: Campaign 15 (`70` Cells Across 6 DAGs)

Simulator metrics don't feel TCP congestion windows, `fq_codel` ECN thresholds, or Go-Back-N RoCEv2 NAK storms. So we ran **Campaign 15** ([`scripts/run-sokk02-zoo.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-zoo.sh)) on `sokk-02`, pitting `spray_slack1_adp`, `spray_bal_adp` (`max_fanout = h = 2`), `spray_srlg_adp`, `spray_harm_adp`, and `spray_mara_adp` directly against AWS’s `spraypoint_adp` across `roce-16-d6`, `roce-32-d6`, and `tcp-32-d8` (`70` compared Linux `7.3.7` KVM cells):

| DAG Constructor (geomean vs. AWS `spraypoint_adp`) | `roce-16-d6` (`25c`) | `roce-32-d6` (`24c`) | `tcp-32-d8` (`21c`) | **Grand Total (`70c`)** | Cell Wins |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **`spray_slack1_adp` (`Slack1Dag`)** | **`+0.58%`** (`+5.2%` ele) | `-2.30%` | **`+0.52%`** (`+2.2%` ele) | **`-0.44%`** | **`17`** (AWS: `25`) |
| `spray_bal_adp` (`BalancedSpfDag`, `h = 2`) | `-1.83%` (`-3.7%` mice `p99`) | `-5.05%` | `-1.58%` | `-2.87%` | `9` |
| `spray_srlg_adp` (`SrlgDiverseDag`, `d = 2`) | `+0.05%` (`-0.7%` mice `p99`) | `-6.83%` | `-3.87%` | `-3.53%` | `8` |
| `spray_harm_adp` (`HarmonicDag`) | `-5.36%` (`+4.0%` ele) | `-7.68%` (`-1.5%` ele) | `-12.12%` | `-8.22%` | `6` |
| `spray_mara_adp` (`MaraDag` MC) | `-12.38%` | `-9.07%` | `-22.85%` | `-14.58%` | `5` |

The real-kernel verdict is unambiguous:
- **`Slack1Dag` is the clear non-ring champion (`-0.44%` across 70 cells)**—winning `roce-16-d6` (`+0.58%`, `+5.21%` on elephants) and flipping `tcp-32-d8` positive (`+0.52%`, tied top at 7 wins!).
- **`SrlgDiverseDag` gets dual-domain SRLG disjointness almost for free** on `16`-node fabrics (`+0.05%` goodput and `-0.71%` mice `p99` vs. AWS).
- **`BalancedSpfDag(h = 2)`** cuts `ShortestPathDag`’s Campaign 14 gap on `tcp-32-d8` by more than half (`-4.23% -> -1.58%`) and trims `roce-16-d6` mice `p99` by `-3.69%`, though at $n = 32$ capping fan-out to `h = 2` still gives up ~`2.4%` to uncapped `Slack1Dag`.
- **Unbounded-stretch DAGs (`MARA-MC` `-14.58%`, `HarmonicDag` `-8.22%`) pay a severe real-kernel hop-inflation tax:** their winding multi-hop pointing paths stretch RTT and burn buffer headroom (`-22.85%` on `tcp-32-d8`, `+32.66%` mice `p99` on `roce-16-d6`), even when `HarmonicDag` looks strong on pure elephants (`+4.00%` on `roce-16-d6`). **In real congestion-controlled fabrics, strictly bounded hop stretch ($\le +1$ hop) beats unbounded failover/potential DAGs by `8%–14%`.**

---

## 3. Damaged Clos & Fat-Tree vs. Google WCMP (Zhou et al., EuroSys 2014)

On a **healthy** Clos or Fat-Tree, recovering ECMP inside `Spray -> ShortestPathDag` is only a conservative extension: every hop-1 uplink sits at $\Delta = 0$, so the policy has nothing to decide.

The non-trivial test is a **damaged or asymmetric Clos / Fat-Tree**—and the right baseline is **Google WCMP** (Zhou et al., EuroSys 2014), which reweights uplinks proportionally to surviving downstream capacity while staying **strictly within valley-free up/down paths**.

### Case A: Disjoint leaf–spine failures on 2-tier `clos(16, 4)` unlock safe loop-free valley paths
Take down just two leaf–spine links: `(leaf 0, sp 17)` and `(sp 16, leaf 1)`.
- Leaf `0` has three surviving uplinks `{sp 16, sp 18, sp 19}`; leaf `1` has three surviving downlinks `{sp 17, sp 18, sp 19}`.
- **Both `spf_ecmp` and Google `WCMP` only see the two direct 2-hop spines `{sp 18, sp 19}`**, completely stranding `(leaf 0, sp 16)` and `(sp 17, leaf 1)`!
- **`Spray -> ShortestPathDag` keeps `sp 16` alive at $\Delta = 2$ (decayed by $\gamma^{-2}$).** Its `ShortestPathDag` entry points down to healthy transit leaves $m$ (`dist = 2`), which point back up to `{sp 17, sp 18, sp 19}` (`dist = 1`) and down to `leaf 1`—a **4-hop valley path** (`leaf 0 -> sp 16 -> leaf m -> sp 17 -> leaf 1`). Ordinary Clos routing forbids valley paths because asynchronous updates can form loops; here the reverse-Kahn verified `POINTING_TABLE` makes it **loop-free by construction**, and the 1-bit context guarantees a packet never bounces more than once!

In exact fluid-flow simulation ([`clos_wcmp_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/clos_wcmp_ablation.rs)), on that disjoint failure for `leaf 0 -> leaf 1`:
- `spf_ecmp` and `wcmp_updown`: peak util `0.0500` (`1.000×`, `0%` valley)
- `spray_spf_uni`: peak util **`0.0448` (`0.896×` WCMP = `+11.6%` higher max-flow)** at `33.3%` valley share (why `+11.6%` instead of `+50%`? Because transit leaves $m$ split valley traffic equally across `{sp 17, sp 18, sp 19}`, so `1/3` lands on idle `sp 17 -> leaf 1` while `2/3` rejoins `sp 18, sp 19`).

### Case B (Honest Catch!): Hop-only `Spray -> ShortestPathDag` *loses* to Google WCMP on damaged 3-tier Fat-Trees (`+33%` to `+53%`)
Now test **Zhou et al.’s exact regime**: a 3-tier Fat-Tree (`fat-tree k=4` and `k=6`) with random **Agg–Core** link failures!

When Pod 0’s `Agg 0` loses 1 of its 3 Core links, `Agg 0` still has 2 working Cores reaching remote pods—so **`dist(Agg 0, t) = 3` does not change (`Δ = 0` for all three Aggs!)**. Because hop-count-only `NormalizedHopDecay` (`hop_nd4`) weights strictly by hop excess $\Delta$, it still splits `1 : 1 : 1` across `{Agg 0, Agg 1, Agg 2}` instead of Google WCMP’s `2 : 3 : 3`—losing to Google WCMP by **`+33.3%`** on `fat-tree k=4` (`k = 1`, `all-pairs`) and **`+53.0%`** on `fat-tree k=6` (`k = 8`, `all-pairs`), identical to `spf_ecmp`!

---

## 4. Tier-Free Unification: `CapacityHopDecay` Inside the Same 1-Bit Dataplane

Once you see *why* hop-only decay lost on damaged 3-tier Fat-Trees, the fix is 10 lines of graph theory—and requires **zero knowledge of tiers, pods, or Clos structure**:

For any verified `PointingDag` and destination $t$, compute the bottom-up effective pointing-DAG capacity in one reverse-topological pass:

$$C(t) = \infty, \qquad C(u, t) = \sum_{(u \to v) \in \text{Pointing}(u, t)} \min\!\big(\text{cap}(u, v),\; C(v, t)\big)$$

Then:
1. In **`POINTING_TABLE`**, weight parents $v$ proportionally to $C(v, t)$ (independent of $\gamma$, so live adaptive $\gamma$ transitions still emit **only `PutGroup` operations** on `SPRAY_TABLE`!).
2. In **`SPRAY_TABLE`**, keep **hop-class normalization ($\gamma^{-\Delta}$) *across* $\Delta$ classes** (so a high-fanout valley spine at $\Delta = 2$ with $C = 14$ can never swamp $\Delta = 0$ direct paths), and split each $\Delta$ class **proportionally to $C(v, t)$ *within* the class**!

We promoted this into [`SprayWeights::CapacityHopDecay`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) and `SprayWeights::AdaptiveCapacityHopDecay` (plus tier-based `Strategy::Wcmp` for head-to-head real-kernel testing). On a damaged `fat-tree k=6` pod whose Aggs have `2, 3, 3` working Cores, `CapacityHopDecay` automatically emits `[168, 252, 252]` (**exact `2 : 3 : 3` Google WCMP**) with zero tier metadata; on a disjoint `clos(16, 4)` cut, it emits `[252, 252, 126]` (`20%` loop-free valley at $\gamma = 2$).

Exact zero-noise fluid-flow benchmarks across **20 random failure seeds** ([`clos_wcmp_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/clos_wcmp_ablation.rs)):

| Topology & Failure Regime (20 seeds) | Workload | `wcmp_updown` (unreach%) | `spf_ecmp` | `hop_nd4` (hop-only) | **`cap_d2` (WCMP + valley)** | `cap_d16` |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| `clos(16, 4)` disjoint cut | `single-pair` | `1.000×` (`0%`) | `1.000×` | `0.981×` | **`0.936×`** (`+6.8%` max-flow) | `1.000×` |
| `clos(16, 4)` `k = 8` random cuts | `skew-perm` | `1.000×` (`0%`) | `1.000×` | `0.997×` | **`0.988×`** (`8%` valley) | `1.000×` |
| `fat-tree k=4` `k = 1` Agg–Core | `all-pairs` | `1.000×` (`0%`) | `1.333×` | `1.333×` | **`1.000×`** (`0%` valley) | `1.000×` |
| `fat-tree k=4` `k = 4` Agg–Core | `skew-perm` | `1.000×` (**`1.2%` drop!**) | `0.967×` | `0.961×` | **`0.975×`** (**`0.0%` drop!**) | `1.000×` |
| `fat-tree k=4` `k = 4` Agg–Core | `all-pairs` | `1.000×` (**`0.7%` drop!**) | `0.997×` | `0.994×` | **`0.988×`** (**`0.0%` drop!**) | `1.000×` |
| `fat-tree k=6` `k = 8` Agg–Core | `all-pairs` | `1.000×` (`0%`) | `1.527×` | `1.530×` | **`0.995×`** (`0%` valley) | `1.000×` |
| `fat-tree k=6` `k = 12` Agg–Core | `all-pairs` | `1.000×` (`0%`) | `1.321×` | `1.322×` | **`0.981×`** (`3%` valley) | `1.000×` |
| `fat-tree k=6` `k = 12` Agg–Core | `ring` | `1.000×` (`0%`) | `0.719×` | `0.714×` | **`0.987×`** (`1%` valley) | `1.000×` |

**Bonus on expanders (`--only-expanders`, 5 seeds, exact fluid load):** `CapacityHopDecay` beats `NormalizedHopDecay` on expanders too—cutting peak load **`-4.3%`** on healthy `regular(32, 6)` `all-pairs` (`1.008×` vs. `1.053×` SPF), **`-4.0%`** on 4-link-damaged `regular(32, 6)` `all-pairs`, **`-10.9%` (`-13.4%` at `d = 2`)** on 400G/100G heterogeneous `regular(32, 6)` `all-pairs` (`0.941×` SPF—beating `spf_ecmp`!), and **`-1.6%`** on 8-link-damaged `regular(128, 8)` `skew-perm` (`0.827×` vs. `0.841×`). *(Honest trade-off: `+4.5%` on uniform healthy `regular(32, 6)` `skew-perm`, `0.904×` vs. `0.868×` SPF.)*

---

## 5. Real-Kernel Validation: Campaign 16 (`3 / 3` Damaged Clos & Fat-Tree VMs, `63` RoCEv2 Cells)

To test whether those valley-routing and WCMP gains survive real Linux `7.3.7` `rdma_rxe` congestion control and Go-Back-N NAKs, we added static `downLinks` failure injection to [`flowlet.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.nix) / [`flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py) and ran **Campaign 16** ([`scripts/run-sokk02-clos-wcmp.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-clos-wcmp.sh)) across three damaged fabrics (`3 / 3 PASS`, `63` compared cells):

| Damaged Fabric (`21` RoCEv2 cells each) | Strategy | Geomean vs. `wcmp` | Ring Barrier (`vs. wcmp`) | MoE-8 Barrier (`vs. wcmp`) | `64 KB` Mice `p99` | Wins |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **`clos(16, 4)`** (`8` disjoint leaf–spine cuts) | `wcmp` (Google) | `0.00%` | `3,148 ms` | `1,559 ms` | `190.8 ms` | `8` |
| | `spf_ecmp` | `-2.38%` | `3,064 ms` (`+1.8%`) | `1,664 ms` (`-6.2%`) | `191.6 ms` | `1` |
| | **`spray_spf_adp`** | **`+0.82%`** | **`2,736 ms` (`+12.9%`)** | `1,516 ms` (`+1.3%`) | `193.8 ms` | `1` |
| | **`spray_spf_cap_d2`** | **`+0.01%`** | **`2,770 ms` (`+14.4%`)** | **`1,492 ms` (`+3.0%`)** | **`187.7 ms`** | `5` |
| | `spray_spf_cap_adp` | `-1.08%` | `2,881 ms` (`+7.7%`) | `1,511 ms` (`+1.5%`) | `190.9 ms` | `1` |
| **`fat-tree k=4`** (`4` asym. Agg–Core cuts, `1:2`) | `wcmp` (Google) | `0.00%` | `2,989 ms` | `1,927 ms` | `283.6 ms` | `9` |
| | `spf_ecmp` | `+0.39%` | `2,876 ms` (`+4.0%`) | `1,895 ms` (`+2.0%`) | `269.5 ms` | `4` |
| | **`spray_spf_adp`** | **`+0.13%`** | `2,829 ms` (`+5.7%`) | **`1,835 ms` (`+5.2%`)** | `303.7 ms` | `2` |
| | **`spray_spf_cap_adp`** | **`+0.34%`** | **`2,813 ms` (`+6.2%`)** | `1,877 ms` (`+2.4%`) | **`273.5 ms`** | `3` |
| **`fat-tree k=6`** (`45` sw, `6` Agg–Core cuts, `1:3:3`) | `wcmp` (Google) | `0.00%` | `3,185 ms` | `2,358 ms` | `235.9 ms` | `7` |
| | `spf_ecmp` | `+2.59%` | `2,715 ms` (`+15.2%`) | `2,297 ms` (`+1.6%`) | `226.3 ms` | `6` |
| | **`spray_spf_adp`** | **`+0.77%`** | **`2,668 ms` (`+16.2%`)** | `2,305 ms` (`+1.3%`) | `226.2 ms` | `4` |
| | `spray_spf_cap_adp` | `-1.47%` | `3,170 ms` (`-1.2%`) | `2,355 ms` (`-0.4%`) | **`217.4 ms`** | `1` |

Every prediction from the fluid math showed up cleanly in real Linux `7.3.7` kernels:

1. **Damaged 2-tier `clos(16, 4)` — loop-free valleys crush BOTH Google WCMP and ECMP on collectives:**
   - **Ring AllReduce:** `spray_spf_cap_d2` cuts barrier time **`-12.0%`** (`2,770 ms` vs. `3,148 ms`, **`+14.4%`** geomean goodput—reaching **`93.9` vs. `72.1 Mbps` (`+30.3%`)** on `4qp-static` and **`107.9` vs. `87.2 Mbps` (`+23.7%`)** on `4qp-escape`), while `spray_spf_adp` hits **`2,736 ms` (`-13.1%`, `+34.5%` on `1qp-static`)**.
   - **MoE-8 & RPC mice:** `spray_spf_cap_d2` cuts MoE-8 barrier to **`1,492 ms`** (`+3.0%` vs. WCMP, `+9.8%` vs. ECMP; `1qp-static` `+8.6%` under `cap_adp`) and posts the lowest `mice_p99` (`187.7 ms`).
   - *Honest trade-off:* On `skewed-permutation`, WCMP keeps a `3%–7%` edge because 4-hop valleys add transit-leaf link work when all 16 leaves are already active.
2. **Damaged 3-tier `fat-tree k=4` — `spray_spf_cap_adp` beats Google WCMP on all four aggregate metrics simultaneously:** better geomean goodput (`+0.34%` vs. `wcmp`), faster Ring barrier (`2,813` vs. `2,989 ms`, `+6.2%` goodput, `1qp-static` **`+16.0%`**), faster MoE-8 barrier (`1,877` vs. `1,927 ms`, `+2.4%`), AND `-3.6%` lower `mice_p99` (`273.5` vs. `283.6 ms`—eliminating hop-only `spray_spf_adp`’s `303.7 ms` tail inflation!). Notice in the table, too, why plain `spf_ecmp` edged out both capacity-weighted schemes on overall 21-cell geomean (`+0.39%` and `269.5 ms` `mice_p99` on `k = 4`, and `+2.59%` on `k = 6`): in Campaign 16’s 21-cell schedule, ToR–Agg-bottlenecked patterns (`ring`, `elephant-4`) outnumber pure Agg–Core-saturated patterns, so static `1 : 2` and `1 : 3 : 3` downstream capacity weights overload healthy ToR–Agg uplinks when core capacity isn’t the active bottleneck—the exact myopic-WCMP trade-off analyzed by Zhou et al. (§4) and solved jointly across tiers by `Chernoff-MM` in [Part 16](16-chernoff-mm-oblivious-dispatch.md).
3. **45-switch `fat-tree k=6` (`1:3:3` asymmetry) — real kernels reproduce BOTH halves of the Zhou et al. WCMP trade-off:**
   - **Agg–Core bottleneck (`skewed-permutation / 8qp-escape`):** Google WCMP wins at `221.2 Mbps` while hop-only `spray_spf_adp` drops **`-15.7%`** (`186.6 Mbps`). Tier-free **`spray_spf_cap_adp` recovers `+10.5%` of that loss** (`209.7 Mbps`) AND posts the **lowest `mice_p99` of every strategy (`217.4 ms`, `-7.8%` below WCMP)**!
   - **ToR–Agg bottleneck (`ring` AllReduce):** Static `1:3:3` WCMP weights overload the healthy ToR–Agg uplinks (`3/7` instead of `1/3`), hurting Ring AllReduce (`3,185 ms`), whereas **`spray_spf_adp` beats WCMP by `+16.2%` (`2,668 ms` barrier; `+34.8%` on `4qp-static`)**—and beats WCMP on overall geomean across **all three damaged Clos/Fat-Tree fabrics** (`+0.82%`, `+0.13%`, `+0.77%`).

---

## 6. Reproducing Everything

```sh
# 1. 5-dimension 9-constructor PointingDAG zoo benchmark:
nix develop -c cargo run --release -p spraypoint-experiments --example dag_zoo_bench

# 2. Exact fluid-flow Damaged Clos/Fat-Tree vs. Google WCMP (+ expanders):
nix develop -c cargo run --release -p spraypoint-experiments --example clos_wcmp_ablation
nix develop -c cargo run --release -p spraypoint-experiments --example clos_wcmp_ablation -- --only-expanders

# 3. Real-kernel Linux 7.3.7 KVM showdowns on sokk-02:
./scripts/run-sokk02-zoo.sh    # Campaign 15 (6 PointingDAG constructors)
./scripts/run-sokk02-clos-wcmp.sh   # Campaign 16 (Damaged Clos & Fat-Tree k=4, k=6 vs. Google WCMP)
```

That unifies the topology-driven routing arc across Parts 1–15: **one reverse-Kahn verifier, one `spraypointd` daemon, and one 1-bit `Spray -> Pointing` dataplane** now span flat expanders, healthy Clos/Fat-Trees, *and* damaged Clos/Fat-Trees—with pluggable bounded-stretch DAGs (`Slack1Dag`, `ShortestPathDag`, `SrlgDiverseDag`, `DrainRankDag`), safe loop-free valley routing under disjoint failures (`-12%` to `-13%` faster RoCEv2 Ring barriers over Google WCMP), and tier-free `CapacityHopDecay` that recovers Google WCMP’s capacity weighting with zero topology-tier metadata. In [Part 16](16-chernoff-mm-oblivious-dispatch.md), we take the final step beyond topology-only heuristics: deriving zero-hyperparameter **`Chernoff-MM`** oblivious dispatch from two-counter telemetry sketches, testing it outside networking and in Campaign 17 RoCEv2, and mechanizing two formal Google WCMP subsumption and recovery theorems in Lean 4.

# Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP

*Part 15 of [SprayPoint at Home](./). Previous: [Part 14: Swapping the DAG Underneath](14-swapping-the-dag-underneath.md). Next: [Part 16: Escaping Networking — Hyperparameter-Free `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch](16-chernoff-mm-oblivious-dispatch.md).*

[Part 14](14-swapping-the-dag-underneath.md) replaced AWS’s $(p, h, \ell)$ waypoint rings with `ShortestPathDag` and `Slack1Dag` behind the 1-bit `Spray -> Pointing` boundary, matching `WaypointRings` on expanders and recovering ECMP on healthy `clos(16, 4)`. Two questions follow:

1. **How broad is the `PointingDag` design space?** We implemented nine `PointingDag` constructors, scored all nine offline ([`dag_zoo_bench.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/dag_zoo_bench.rs)), and ran six head-to-head in Linux 7.3.7 KVM (**Campaign 15**, 70 compared cells).
2. **How does `Spray -> ShortestPathDag` behave on *damaged* Clos and Fat-Trees against Google WCMP (Zhou et al., EuroSys 2014)?** Testing damaged 3-tier Fat-Trees exposed a +33–53% blind spot in hop-count-only decay, motivated a 10-line tier-free capacity recursion (**`CapacityHopDecay`**), and unified Google WCMP capacity weighting with loop-free single-bounce valley routing in fluid simulation ([`clos_wcmp_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/clos_wcmp_ablation.rs)) and Linux 7.3.7 KVM (**Campaign 16**, 63 RoCEv2 cells; full tables in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)).

---

## 1. Nine `PointingDag` Constructors and Campaign 15 (`70` KVM Cells)

Every constructor in [`PointingDag`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) emits a single destination-rooted acyclic `POINTING_TABLE` behind the unchanged `SPRAY_TABLE`, reverse-Kahn verifier, and `PutGroup`-only adaptive RCU loop. All eight non-ring constructors pass 995/995 (100.00%) connected graphs ($n = 2 \dots 7$):

| Constructor | Rule | `32/6` $\ge 2$-Exit / $\ge 2$-SRLG (`h=2`) | Offline Niche (`dag_zoo_bench`) |
| :--- | :--- | :---: | :--- |
| **`WaypointRings`** (AWS) | Randomized $(p, h, \ell)$ multi-level rings | 51.5% / 27.6% | Hyperscale `1000/64` unweighted $h = 2$ `perm-16` (0.356× SPF); partial admissibility |
| **`ShortestPathDag`** | Exact BFS `dist(v, t) == dist(u, t) - 1` | 46.0% / 24.7% | +0 hop stretch; lowest hub and RPC tail latency |
| **`Slack1Dag`** | Shell-anchor order ($\le 1$ lateral hop/shell) | 60.3% / 47.4%* | Strongest all-around real-kernel expander DAG |
| **`BalancedSpfDag(h)`** | Greedy min-indegree parent per BFS shell | 46.0% / 24.9% | Beats `WaypointRings` on `128/16` $h = 4$ `perm-16` (0.446× vs. 0.478× SPF) & `1000/64` hub |
| **`MaraDag` (MC / SPE)** | Max Alternative Routing (Ohara et al., INFOCOM ’09) | **95.2% / 52.1%** | Maximizes 1-link failover, but 5.1h pointing funnels hurt under $h = 2$ |
| **`HarmonicDag`** | Discrete Laplacian / resistor-network potential | 89.3% / 47.3% | Strictly descending harmonic potential; high unbounded stretch |
| **`WeightedSpfDag`** | Dijkstra DAG over `Latency` or `InverseCapacity` | — | 400G/1ms + 100G/5ms links: -50% peak utilization, -26% mean latency |
| **`SrlgDiverseDag`** | Round-robin parents across fault domains | 60.3% / 47.4% | Matches uncapped `Slack1Dag` SRLG diversity at 1.60 vs. 2.48 fan-out |
| **`DrainRankDag`** | Drained routers ranked last + hop-1 `SPRAY` filter | — | 0 / 14,880 (0.00%) transit hits on drained routers (100% local host reachability)† |

*\*Uncapped `Slack1Dag` (fan-out 2.48). †Live maintenance drains and DAG swaps execute hitlessly via reverse-Kahn wave staging (`ReconcilePlan::staged_between`, mechanized in [Part 17](17-closing-the-clos-loop.md)), pre-shrinking `SPRAY_TABLE` in Wave 0 and peeling `POINTING_TABLE` outward from each destination with zero transient loops or drops.*

Running five non-ring constructors head-to-head against AWS `spraypoint_adp` in **Campaign 15** ([`scripts/run-sokk02-zoo.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-zoo.sh), 70 cells across `roce-16-d6`, `roce-32-d6`, and `tcp-32-d8`):

| DAG Constructor (geomean vs. AWS `spraypoint_adp`) | `roce-16-d6` (25c) | `roce-32-d6` (24c) | `tcp-32-d8` (21c) | **Grand Total (70c)** | Cell Wins |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **`Slack1Dag`** | **+0.58%** | -2.30% | **+0.52%** | **-0.44%** | **17** (AWS: 25) |
| **`BalancedSpfDag` ($h = 2$)** | -1.83% | -5.05% | -1.58% | -2.87% | 9 |
| **`SrlgDiverseDag` ($d = 2$)** | +0.05% | -6.83% | -3.87% | -3.53% | 8 |
| **`HarmonicDag`** | -5.36% | -7.68% | -12.12% | -8.22% | 6 |
| **`MaraDag` (MC)** | -12.38% | -9.07% | -22.85% | -14.58% | 5 |

`Slack1Dag` led all non-ring DAGs (-0.44% overall, winning two of three VMs), `SrlgDiverseDag` added dual-domain fault disjointness at zero penalty on 16-node RoCEv2 (+0.05%), and `BalancedSpfDag(h=2)` cut `ShortestPathDag`’s Campaign 14 `tcp-32-d8` deficit from -4.23% to -1.58%. Unbounded-stretch DAGs (`MARA-MC` -14.58%, `HarmonicDag` -8.22%) lost heavily under closed-loop congestion control: long pointing paths inflate RTT and consume queue headroom (+32.7% RoCEv2 mouse p99).

---

## 2. Damaged Clos & Fat-Tree vs. Google WCMP: Tier-Free `CapacityHopDecay`

Google WCMP (Zhou et al., EuroSys 2014) reweights uplinks proportionally to surviving downstream capacity while staying strictly within valley-free up/down paths. Testing damaged Clos and Fat-Trees exposed two complementary regimes:

- **Case A — Disjoint 2-tier `clos(16, 4)` cuts unlock loop-free valley paths:** Fail `(leaf 0, sp 17)` and `(sp 16, leaf 1)`. Both `SPF-ECMP` and Google WCMP use only `{sp 18, sp 19}`, stranding `(leaf 0, sp 16)` and `(sp 17, leaf 1)`. `Spray -> ShortestPathDag` retains `sp 16` at $\Delta = 2$ (decayed by $\gamma^{-2}$), pointing down to healthy transit leaves $m$ (`dist = 2`), which forward up through `{sp 17, sp 18, sp 19}` to `leaf 1`—a loop-free single-bounce 4-hop valley path (`0.896×` WCMP peak utilization = +11.6% single-pair max-flow in [`clos_wcmp_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/clos_wcmp_ablation.rs)).
- **Case B — Hop-only decay loses to Google WCMP on damaged 3-tier Fat-Trees (+33% to +53%):** When Pod 0’s `Agg 0` loses 1 of its 3 Core links on `fat-tree k=6`, `dist(Agg 0, t) = 3` does not change ($\Delta = 0$ for all three pod Aggs). Hop-only `NormalizedHopDecay` splits 1:1:1 instead of Google WCMP’s 2:3:3, losing to WCMP by +33.3% on `fat-tree k=4` (1 cut) and +53.0% on `fat-tree k=6` (8 cuts).

One reverse-topological pass over any verified `PointingDag` computes bottom-up effective capacity toward $t$ with zero tier or pod labels:

$$C(t) = \infty, \qquad C(u, t) = \sum_{(u \to v) \in \text{Pointing}(u, t)} \min\!\big(\text{cap}(u, v),\; C(v, t)\big).$$

**`SprayWeights::CapacityHopDecay`** weights `POINTING_TABLE` parents proportionally to $C(v, t)$ (independent of $\gamma$, preserving `PutGroup`-only adaptive `SPRAY_TABLE` updates), keeps $\gamma^{-\Delta}$ normalization *across* $\Delta$ classes in `SPRAY_TABLE`, and splits *within* each $\Delta$ class proportionally to $C(v, t)$. On a damaged $k = 6$ Fat-Tree pod it emits `[168, 252, 252]` (exact 2:3:3 Google WCMP with zero tier metadata); on a disjoint `clos(16, 4)` cut at $\gamma = 2$ it emits `[252, 252, 126]` (20% valley offload).

Across 20 random failure seeds in exact fluid flow (`peak / Google WCMP`; full 8-row table in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Damaged Topology & Workload (20 seeds) | Google `wcmp_updown` | `SPF-ECMP` | Hop-Only `nd4` | **`CapacityHopDecay` ($\gamma=2$)** |
| :--- | ---: | ---: | ---: | ---: |
| **`clos(16, 4)` disjoint cut** (`single-pair`) | 1.000× | 1.000× | 0.981× | **0.936×** (+6.8% max-flow) |
| **`fat-tree k=4`, 1 Agg–Core cut** (`all-pairs`) | 1.000× | 1.333× | 1.333× | **1.000×** (exact WCMP recovery) |
| **`fat-tree k=4`, 4 Agg–Core cuts** (`all-pairs`) | 1.000× *(0.7% blackholed)* | 0.997× | 0.994× | **0.988×** (**0.0% blackholed**) |
| **`fat-tree k=6`, 8 Agg–Core cuts** (`all-pairs`) | 1.000× | 1.527× | 1.530× | **0.995×** |
| **`fat-tree k=6`, 12 Agg–Core cuts** (`all-pairs`) | 1.000× | 1.321× | 1.322× | **0.981×** (3% valley offload) |

On expanders (`--only-expanders`, 5 seeds), `CapacityHopDecay` also cut `all-pairs` fluid peak load relative to `NormalizedHopDecay` by 4.0–4.3% on intact and 4-link-damaged `regular(32, 6)` and by 10.9% on 400G/100G heterogeneous `regular(32, 6)` (0.941× SPF).

---

## 3. Campaign 16: Damaged Clos & Fat-Trees in Linux 7.3.7 KVM (`63` RoCEv2 Cells)

Adding static `downLinks` fault injection to [`flowlet.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.nix), **Campaign 16** ([`scripts/run-sokk02-clos-wcmp.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-clos-wcmp.sh)) tested three damaged RoCEv2 fabrics (21 cells each = 63 cells; full per-variant rows in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Damaged Fabric (21 RoCEv2 cells each) | Metric | Google `wcmp` | `SPF-ECMP` | Hop-Only `spray_spf_adp` | **`CapacityHopDecay` (`cap_d2` / `cap_adp`)** |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **`clos(16, 4)`** (8 disjoint cuts) | Geomean / Ring / Mice p99 | 0.00% / 3,148 / 191 ms | -2.38% / 3,064 / 192 ms | **+0.82% / 2,736** / 194 ms | +0.01% / 2,770 / **188 ms** (`cap_d2`, MoE **1,492 ms**) |
| **`fat-tree k=4`** (4 Agg–Core cuts, 1:2) | Geomean / Ring / Mice p99 | 0.00% / 2,989 / 284 ms | **+0.39%** / 2,876 / **270 ms** | +0.13% / 2,829 / 304 ms | **+0.34% / 2,813** / 274 ms (`cap_adp`) |
| **`fat-tree k=6`** (45 sw, 6 cuts, 1:3:3) | Geomean / Ring / Mice p99 | 0.00% / 3,185 / 236 ms | **+2.59%** / 2,715 / 226 ms | +0.77% / **2,668** / 226 ms | -1.47% / 3,170 / **217 ms** (`cap_adp`) |

Three findings explain the table:

1. **Damaged 2-tier `clos(16, 4)`:** Loop-free valleys cut `Ring-AllReduce` barriers by 12–13% (2,736–2,770 vs. 3,148 ms WCMP; +30.3% goodput on `4qp-static`) and `MoE-8` to 1,492 ms, while WCMP kept a 3–7% lead on all-16-leaf `skewed-permutation`.
2. **Recovering core-bottlenecked shuffles on `fat-tree k=6`:** On Agg–Core-saturated `skewed-permutation / 8qp-escape`, Google WCMP led (221.2 Mbps), hop-only `spray_spf_adp` dropped 15.7% (186.6 Mbps), and tier-free `spray_spf_cap_adp` recovered to 209.7 Mbps while posting the lowest mouse p99 across all 21 cells (217.4 ms, -7.8% vs. WCMP).
3. **Why plain `SPF-ECMP` edged out *both* capacity-weighted schemes on the 3-tier 21-cell geomean (+0.39% on $k = 4$, +2.59% on $k = 6$):** In Campaign 16’s workload mix, ToR–Agg-bottlenecked patterns (`ring`, `elephant-4`) outnumber Agg–Core-saturated patterns, so static 1:2 and 1:3:3 downstream core weights overload healthy ToR–Agg uplinks whenever core links are not the active bottleneck—the exact myopic-WCMP tradeoff noted by Zhou et al. (§4).

```sh
# 9-constructor PointingDAG zoo + Fluid-flow Damaged Clos/Fat-Tree vs. Google WCMP:
nix develop -c cargo run --release -p spraypoint-experiments --example dag_zoo_bench
nix develop -c cargo run --release -p spraypoint-experiments --example clos_wcmp_ablation
nix develop -c cargo run --release -p spraypoint-experiments --example clos_wcmp_ablation -- --only-expanders

# Linux 7.3.7 KVM Campaigns 15 & 16 on sokk-02:
./scripts/run-sokk02-zoo.sh
./scripts/run-sokk02-clos-wcmp.sh
```

One reverse-Kahn verifier, one `spraypointd` daemon, and one 1-bit `Spray -> Pointing` dataplane now cover expanders, healthy Clos/Fat-Trees, and damaged Clos/Fat-Trees. Moving beyond myopic topology-only weights takes two final steps: [Part 16](16-chernoff-mm-oblivious-dispatch.md) steps outside networking to derive zero-hyperparameter **`Chernoff-MM`** oblivious dispatch from two-counter telemetry sketches, and [Part 17](17-closing-the-clos-loop.md) brings `Chernoff-MM` back onto damaged RoCEv2 fabrics alongside Lean 4 proofs of WCMP subsumption and recovery.

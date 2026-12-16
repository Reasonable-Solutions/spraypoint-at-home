# Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP

*Part 15 of [SprayPoint at Home](./). Previous: [Part 14: Swapping the DAG Underneath](14-swapping-the-dag-underneath.md). Next: [Part 16: Escaping Networking — Zero-Hyperparameter `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch Beyond Fabrics](16-chernoff-mm-oblivious-dispatch.md).*

[Part 14](14-swapping-the-dag-underneath.md) replaced AWS’s `(p, h, l)` waypoint rings with `ShortestPathDag` and `Slack1Dag` behind the 1-bit `Spray -> Pointing` boundary, matching `WaypointRings` across `164` real-kernel expander cells (`+0.03%` geomean, `-4.64%` RPC mice `p99`) and recovering ECMP on healthy `clos(16, 4)`.

Two questions follow immediately:

1. **How broad is the `PointingDag` design space?** We implemented nine `PointingDag` constructors—covering failover connectivity (`MaraDag` MC/SPE), resistor-network potentials (`HarmonicDag`), fan-in-balanced shortest paths (`BalancedSpfDag`), heterogeneous link metrics (`WeightedSpfDag`), fault-domain disjointness (`SrlgDiverseDag`), and graceful router draining (`DrainRankDag`)—evaluated all nine across five offline benchmarks (`dag_zoo_bench`), and tested six head-to-head in Linux `7.3.7` KVM (**Campaign 15**, `70` compared cells).
2. **How does `Spray -> ShortestPathDag` behave on *damaged* Clos and Fat-Trees against Google WCMP (Zhou et al., EuroSys 2014)?** Recovering ECMP on a healthy Clos is a trivial $\Delta = 0$ reduction. Testing damaged 3-tier Fat-Trees exposed a `+33%` to `+53%` blind spot in hop-count-only decay, motivated a 10-line tier-free capacity recursion (**`CapacityHopDecay`**), and unified Google WCMP capacity weighting with loop-free single-bounce valley routing—verified in exact fluid flow (`clos_wcmp_ablation`) and Linux `7.3.7` `rdma_rxe` KVM (**Campaign 16**, `3/3` damaged Clos & Fat-Tree VMs, `63` compared cells).

---

## 1. Nine `PointingDag` Constructors

Every constructor in [`PointingDag`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) emits a single destination-rooted acyclic `POINTING_TABLE` behind the unchanged `SPRAY_TABLE`, reverse-Kahn verifier, and `PutGroup`-only adaptive RCU loop:

| Constructor | Rule | Guarantee / Regime |
| :--- | :--- | :--- |
| **`WaypointRings`** (AWS) | Randomized `(p, h, l)` multi-level rings | Hyperscale (`1000/64`) unweighted `h = 2` permutation (`0.356×` SPF); partial admissibility (`2.65%` strict at $n \le 8$, `0/1` Clos) |
| **`ShortestPathDag`** | Exact BFS `dist(v, t) == dist(u, t) - 1` | `100%` admissible, `+0` hop stretch, lowest hub/RPC tail latency |
| **`Slack1Dag`** | Shell-anchor lexicographic order ($\le 1$ lateral hop/shell) | `100%` admissible, strongest all-around real-kernel expander DAG (`+0.03%` vs. AWS across `164` cells) |
| **`BalancedSpfDag(h)`** | Greedy min-indegree parent selection per BFS shell | Avoids tie-break fan-in hubs under `max_fanout = h` |
| **`MaraDag` (MC / SPE)** | Maximum Alternative Routing (Ohara et al., INFOCOM 2009) | Maximizes $\ge 2$-exit 1-link failover (`95.2%` of entries vs. `51.5%` AWS on `32/6`) |
| **`HarmonicDag`** | Discrete Laplacian / resistor-network potential | Strictly descending harmonic potential; `89.3%` $\ge 2$-exit entries |
| **`WeightedSpfDag`** | Dijkstra DAG over link `Latency` or `InverseCapacity` | Heterogeneous 400G/1ms vs. 100G/5ms links (`-50%` peak util, `-26%` latency) |
| **`SrlgDiverseDag`** | Round-robin parent selection across fault domains | Maximizes $\ge 2$-domain disjoint exits at matched `h = 2` fan-out |
| **`DrainRankDag`** | Drained routers ranked last + hop-1 `SPRAY` filter | `0 / 14,880` (`0.00%`) non-local transit hits on drained routers |

[`dag_zoo_bench.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/dag_zoo_bench.rs) scores all nine constructors across five axes:

1. **Exhaustive admissibility ($n = 2 \dots 7$, `995` connected graphs):** All 8 non-ring constructors pass `995/995` (`100.00%`) under `validate_forwarding`.
2. **Single-link failover ($\ge 2$ pointing exits) and SRLG diversity on `regular(32, 6)`:**

| Constructor | Mean Fan-Out | Entries with $\ge 2$ Exits | Single-Exit Entries | Entries Spanning $\ge 2$ SRLG Domains |
| :--- | ---: | ---: | ---: | ---: |
| `WaypointRings (p=2, h=2)` | `1.52` | `51.5%` | `481` | `27.6%` |
| `ShortestPathDag (h=2)` | `1.46` | `46.0%` | `536` | `24.7%` |
| `Slack1Dag (uncapped)` | `2.48` | `60.3%` | `394` | `47.4%` |
| `SrlgDiverseDag(d=2, h=2)` | `1.46` | `46.0%` | `536` | `34.2%` (`+9.5pp` over SPF `h=2`) |
| `SrlgDiverseDag(d=2, h=2, slack1)` | `1.60` | `60.3%` | `394` | `47.4%` (`1.60` vs. `2.48` fan-out) |
| **`HarmonicDag (h=2)`** | `1.89` | `89.3%` | `106` | `47.3%` |
| **`MaraDag(MC, h=2)`** | `1.95` | **`95.2%`** | **`48`** | **`52.1%`** (`76.2%` uncapped) |

3. **Matched-`h` load balancing (`128/16 h=4` and `1000/64 h=2`):** On `regular(128, 16)` `h = 4` `perm-16`, `BalancedSpfDag(h=4)` improves on `WaypointRings` in peak load (`0.446×` vs. `0.478×` SPF), hops (`2.94h` vs. `3.33h`), and fan-out (`2.17` vs. `2.97`), and beats `spf_ecmp` on `1000/64` `h = 2` `hub-16` (`0.980×` under `nd4`). Conversely, capping `MaraDag(MC)` or `HarmonicDag` to `h = 2` creates severe pointing-phase funnels (`5.07h–5.19h` on `128/8–16`, `8.2×–19.3×` hub concentration on `1000/64`).
4. **Heterogeneous 400G/1ms vs. 100G/5ms `regular(32, 6)`:** `WeightedSpfDag + nd4` cuts peak utilization by `50%` (`0.0320 → 0.0160`) and mean latency by `26%` (`5.74 → 4.27 ms`).
5. **Graceful router draining (`DrainRankDag([0]) + nd4` on `regular(32, 6)`):** Ranking router `0` strictly last in `POINTING_TABLE` and filtering drained neighbors out of `SPRAY_TABLE` drops transit hits on `r0` from `474 / 14,880` (`3.19%`) to `0 / 14,880` (`0.00%`) while preserving `100%` reachability to hosts attached directly to `r0`. *(Sequencing note: `0 / 14,880` measures converged FIBs; during a live maintenance drain, operators should remove `r0` from `SPRAY_TABLE` one RTT before re-ranking `POINTING_TABLE` to avoid [Part 2](02-same-fib-real-packets.md)’s asynchronous pointing-update micro-loops.)*

---

## 2. Campaign 15: Six DAGs in Linux `7.3.7` KVM (`70` Cells)

We ran **Campaign 15** ([`scripts/run-sokk02-zoo.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-zoo.sh)) on `sokk-02`, comparing five non-ring constructors against `spraypoint_adp` across `roce-16-d6`, `roce-32-d6`, and `tcp-32-d8` (`70` cells):

| DAG Constructor (geomean vs. AWS `spraypoint_adp`) | `roce-16-d6` (`25c`) | `roce-32-d6` (`24c`) | `tcp-32-d8` (`21c`) | **Grand Total (`70c`)** | Cell Wins |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **`spray_slack1_adp` (`Slack1Dag`)** | **`+0.58%`** (`+5.2%` ele) | `-2.30%` | **`+0.52%`** (`+2.2%` ele) | **`-0.44%`** | **`17`** (AWS: `25`) |
| `spray_bal_adp` (`BalancedSpfDag`, `h = 2`) | `-1.83%` (`-3.7%` mice `p99`) | `-5.05%` | `-1.58%` | `-2.87%` | `9` |
| `spray_srlg_adp` (`SrlgDiverseDag`, `d = 2`) | `+0.05%` (`-0.7%` mice `p99`) | `-6.83%` | `-3.87%` | `-3.53%` | `8` |
| `spray_harm_adp` (`HarmonicDag`) | `-5.36%` (`+4.0%` ele) | `-7.68%` (`-1.5%` ele) | `-12.12%` | `-8.22%` | `6` |
| `spray_mara_adp` (`MaraDag` MC) | `-12.38%` | `-9.07%` | `-22.85%` | `-14.58%` | `5` |

- **`Slack1Dag` leads all non-ring DAGs (`-0.44%` across 70 cells)**, winning `roce-16-d6` (`+0.58%`) and `tcp-32-d8` (`+0.52%`).
- **`SrlgDiverseDag`** adds dual-domain fault disjointness at zero throughput penalty on `16`-node fabrics (`+0.05%`, `-0.71%` mice `p99`), and **`BalancedSpfDag(h = 2)`** cuts `ShortestPathDag`’s Campaign 14 `tcp-32-d8` deficit from `-4.23%` to `-1.58%`.
- **Unbounded-stretch DAGs (`MARA-MC` `-14.58%`, `HarmonicDag` `-8.22%`) lose heavily under closed-loop congestion control:** long pointing paths inflate RTT and consume queue headroom (`-22.85%` on `tcp-32-d8`, `+32.66%` mice `p99` on `roce-16-d6`). Bounded stretch ($\le +1$ hop) beats unbounded failover/potential DAGs by `8%–14%`.

---

## 3. Damaged Clos & Fat-Tree vs. Google WCMP (Zhou et al., EuroSys 2014)

Google WCMP (Zhou et al., EuroSys 2014) reweights uplinks proportionally to surviving downstream capacity while remaining strictly within valley-free up/down paths.

### Case A: Disjoint 2-Tier `clos(16, 4)` Cuts Unlock Loop-Free Valley Paths
Fail two leaf–spine links: `(leaf 0, sp 17)` and `(sp 16, leaf 1)`.
- Both `spf_ecmp` and Google `WCMP` use only the two surviving 2-hop spines `{sp 18, sp 19}`, stranding `(leaf 0, sp 16)` and `(sp 17, leaf 1)`.
- `Spray -> ShortestPathDag` retains `sp 16` at $\Delta = 2$ (decayed by $\gamma^{-2}$). Its `ShortestPathDag` entry points down to healthy transit leaves $m$ (`dist = 2`), which forward up to `{sp 17, sp 18, sp 19}` (`dist = 1`) and down to `leaf 1`—a 4-hop valley path (`leaf 0 -> sp 16 -> leaf m -> sp 17 -> leaf 1`). The verified `POINTING_TABLE` prevents cycles, and the 1-bit context prevents more than one valley bounce.

In exact fluid simulation ([`clos_wcmp_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/clos_wcmp_ablation.rs)), `spray_spf_uni` drops `leaf 0 -> leaf 1` peak utilization from `0.0500` (`spf_ecmp` and `wcmp_updown`) to `0.0448` (`0.896×` WCMP = `+11.6%` max-flow; `1/3` of transit-leaf traffic reaches idle `sp 17 -> leaf 1` while `2/3` rejoins `sp 18, sp 19`).

### Case B: Hop-Only Decay Loses to Google WCMP on Damaged 3-Tier Fat-Trees (`+33%` to `+53%`)
On a 3-tier Fat-Tree (`fat-tree k=4` and `k=6`) with Agg–Core link failures, when Pod 0’s `Agg 0` loses 1 of its 3 Core links, `dist(Agg 0, t) = 3` does not change ($\Delta = 0$ for all three pod Aggs). Hop-only `NormalizedHopDecay` (`hop_nd4`) splits `1 : 1 : 1` instead of Google WCMP’s `2 : 3 : 3`, losing to WCMP by `+33.3%` on `fat-tree k=4` (`k = 1`, `all-pairs`) and `+53.0%` on `fat-tree k=6` (`k = 8`, `all-pairs`).

---

## 4. Tier-Free Unification: `CapacityHopDecay`

One reverse-topological pass over any verified `PointingDag` computes bottom-up effective capacity toward $t$ without tier or pod labels:

$$C(t) = \infty, \qquad C(u, t) = \sum_{(u \to v) \in \text{Pointing}(u, t)} \min\!\big(\text{cap}(u, v),\; C(v, t)\big).$$

1. **`POINTING_TABLE`:** Weight parents $v$ proportionally to $C(v, t)$ (independent of $\gamma$, preserving `PutGroup`-only adaptive `SPRAY_TABLE` updates).
2. **`SPRAY_TABLE`:** Keep hop-class normalization ($\gamma^{-\Delta}$) *across* $\Delta$ classes and split *within* each $\Delta$ class proportionally to $C(v, t)$.

Implemented as [`SprayWeights::CapacityHopDecay`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) and `AdaptiveCapacityHopDecay`, this emits `[168, 252, 252]` (exact `2 : 3 : 3` Google WCMP) on a damaged `k = 6` Fat-Tree pod with zero tier metadata, and `[252, 252, 126]` (`20%` valley offload at $\gamma = 2$) on a disjoint `clos(16, 4)` cut. Across 20 random failure seeds ([`clos_wcmp_ablation.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments/examples/clos_wcmp_ablation.rs)):

| Topology & Failure Regime (20 seeds) | Workload | `wcmp_updown` (unreach%) | `spf_ecmp` | `hop_nd4` (hop-only) | **`cap_d2` (WCMP + valley)** | `cap_d16` |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| `clos(16, 4)` disjoint cut | `single-pair` | `1.000×` (`0%`) | `1.000×` | `0.981×` | **`0.936×`** (`+6.8%` max-flow) | `1.000×` |
| `clos(16, 4)` `k = 8` random cuts | `skew-perm` | `1.000×` (`0%`) | `1.000×` | `0.997×` | **`0.988×`** (`8%` valley) | `1.000×` |
| `fat-tree k=4` `k = 1` Agg–Core | `all-pairs` | `1.000×` (`0%`) | `1.333×` | `1.333×` | **`1.000×`** (`0%` valley) | `1.000×` |
| `fat-tree k=4` `k = 4` Agg–Core | `skew-perm` | `1.000×` (`1.2%` drop) | `0.967×` | **`0.961×`** | `0.975×` (`0.0%` drop) | `1.000×` |
| `fat-tree k=4` `k = 4` Agg–Core | `all-pairs` | `1.000×` (`0.7%` drop) | `0.997×` | `0.994×` | **`0.988×`** (`0.0%` drop) | `1.000×` |
| `fat-tree k=6` `k = 8` Agg–Core | `all-pairs` | `1.000×` (`0%`) | `1.527×` | `1.530×` | **`0.995×`** (`0%` valley) | `1.000×` |
| `fat-tree k=6` `k = 12` Agg–Core | `all-pairs` | `1.000×` (`0%`) | `1.321×` | `1.322×` | **`0.981×`** (`3%` valley) | `1.000×` |
| `fat-tree k=6` `k = 12` Agg–Core | `ring` | `1.000×` (`0%`) | `0.719×` | **`0.714×`** | `0.987×` (`1%` valley) | `1.000×` |

On expanders (`--only-expanders`, 5 seeds), `CapacityHopDecay` also lowers fluid peak load relative to `NormalizedHopDecay` on healthy `regular(32, 6)` `all-pairs` (`-4.3%`, `1.008×` vs. `1.053×` SPF), 4-link-damaged `regular(32, 6)` `all-pairs` (`-4.0%`), 400G/100G heterogeneous `regular(32, 6)` `all-pairs` (`-10.9%`, `0.941×` SPF), and 8-link-damaged `regular(128, 8)` `skew-perm` (`-1.6%`, trading `+4.5%` on uniform healthy `regular(32, 6)` `skew-perm`).

---

## 5. Campaign 16: Damaged Clos & Fat-Trees in Linux `7.3.7` KVM (`63` RoCEv2 Cells)

Adding static `downLinks` fault injection to [`flowlet.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.nix) / [`flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py), **Campaign 16** ([`scripts/run-sokk02-clos-wcmp.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-clos-wcmp.sh)) tested three damaged RoCEv2 fabrics (`3/3 PASS`, `63` compared cells):

| Damaged Fabric (`21` RoCEv2 cells each) | Strategy | Geomean vs. `wcmp` | Ring Barrier (`vs. wcmp`) | MoE-8 Barrier (`vs. wcmp`) | `64 KB` Mice `p99` | Wins |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **`clos(16, 4)`** (`8` disjoint leaf–spine cuts) | `wcmp` (Google) | `0.00%` | `3,148 ms` | `1,559 ms` | `190.8 ms` | **`8`** |
| | `spf_ecmp` | `-2.38%` | `3,064 ms` (`+1.8%`) | `1,664 ms` (`-6.2%`) | `191.6 ms` | `1` |
| | **`spray_spf_adp`** | **`+0.82%`** | **`2,736 ms` (`+12.9%`)** | `1,516 ms` (`+1.3%`) | `193.8 ms` | `1` |
| | **`spray_spf_cap_d2`** | `+0.01%` | `2,770 ms` (`+14.4%`) | **`1,492 ms` (`+3.0%`)** | **`187.7 ms`** | `5` |
| | `spray_spf_cap_adp` | `-1.08%` | `2,881 ms` (`+7.7%`) | `1,511 ms` (`+1.5%`) | `190.9 ms` | `1` |
| **`fat-tree k=4`** (`4` asym. Agg–Core cuts, `1:2`) | `wcmp` (Google) | `0.00%` | `2,989 ms` | `1,927 ms` | `283.6 ms` | **`9`** |
| | `spf_ecmp` | **`+0.39%`** | `2,876 ms` (`+4.0%`) | `1,895 ms` (`+2.0%`) | **`269.5 ms`** | `4` |
| | `spray_spf_adp` | `+0.13%` | `2,829 ms` (`+5.7%`) | **`1,835 ms` (`+5.2%`)** | `303.7 ms` | `2` |
| | **`spray_spf_cap_adp`** | `+0.34%` | **`2,813 ms` (`+6.2%`)** | `1,877 ms` (`+2.4%`) | `273.5 ms` | `3` |
| **`fat-tree k=6`** (`45` sw, `6` Agg–Core cuts, `1:3:3`) | `wcmp` (Google) | `0.00%` | `3,185 ms` | `2,358 ms` | `235.9 ms` | **`7`** |
| | `spf_ecmp` | **`+2.59%`** | `2,715 ms` (`+15.2%`) | **`2,297 ms` (`+1.6%`)** | `226.3 ms` | `6` |
| | **`spray_spf_adp`** | `+0.77%` | **`2,668 ms` (`+16.2%`)** | `2,305 ms` (`+1.3%`) | `226.2 ms` | `4` |
| | `spray_spf_cap_adp` | `-1.47%` | `3,170 ms` (`-1.2%`) | `2,355 ms` (`-0.4%`) | **`217.4 ms`** | `1` |

1. **Damaged 2-tier `clos(16, 4)`:** Loop-free valleys cut `Ring-AllReduce` barriers by `12.0%–13.1%` (`2,770` and `2,736 ms` vs. `3,148 ms` WCMP; `+30.3%` goodput on `4qp-static`) and `MoE-8` to `1,492 ms`, while WCMP kept a `3%–7%` lead on all-16-leaf `skewed-permutation`.
2. **Damaged 3-tier `fat-tree k=4`:** `spray_spf_cap_adp` beat Google `wcmp` on all four aggregate columns (`+0.34%` geomean, `2,813` vs. `2,989 ms` Ring, `1,877` vs. `1,927 ms` MoE-8, and `273.5` vs. `283.6 ms` `mice_p99`). Notice why plain `spf_ecmp` edged out both capacity-weighted schemes on the overall 21-cell geomean (`+0.39%` and `269.5 ms` `mice_p99` on `k = 4`, `+2.59%` on `k = 6`): in Campaign 16’s 21-cell schedule, ToR–Agg-bottlenecked patterns (`ring`, `elephant-4`) outnumber Agg–Core-saturated patterns, so static `1 : 2` and `1 : 3 : 3` downstream core weights overload healthy ToR–Agg uplinks whenever core links are not the active bottleneck—the exact myopic-WCMP tradeoff noted by Zhou et al. (§4).
3. **45-switch `fat-tree k=6` (`1:3:3` asymmetry):** On Agg–Core-bottlenecked `skewed-permutation / 8qp-escape`, Google WCMP led (`221.2 Mbps`), hop-only `spray_spf_adp` dropped `-15.7%` (`186.6 Mbps`), and tier-free `spray_spf_cap_adp` recovered to `209.7 Mbps` while posting the lowest `mice_p99` (`217.4 ms`, `-7.8%` vs. WCMP); on ToR–Agg-bottlenecked `ring`, `spray_spf_adp` beat WCMP by `16.2%` (`2,668` vs. `3,185 ms`).

```sh
# 9-constructor PointingDAG zoo benchmark:
nix develop -c cargo run --release -p spraypoint-experiments --example dag_zoo_bench

# Fluid-flow Damaged Clos/Fat-Tree vs. Google WCMP (+ expanders):
nix develop -c cargo run --release -p spraypoint-experiments --example clos_wcmp_ablation
nix develop -c cargo run --release -p spraypoint-experiments --example clos_wcmp_ablation -- --only-expanders

# Linux 7.3.7 KVM Campaigns 15 & 16 on sokk-02:
./scripts/run-sokk02-zoo.sh
./scripts/run-sokk02-clos-wcmp.sh
```

One reverse-Kahn verifier, one `spraypointd` daemon, and one 1-bit `Spray -> Pointing` dataplane now cover expanders, healthy Clos/Fat-Trees, and damaged Clos/Fat-Trees. [Part 16](16-chernoff-mm-oblivious-dispatch.md) takes the final step beyond myopic topology-only weights: deriving zero-hyperparameter **`Chernoff-MM`** oblivious dispatch from two-counter telemetry sketches, testing it outside networking and in Campaign 17 RoCEv2, and mechanizing two formal WCMP subsumption and recovery theorems in Lean 4.

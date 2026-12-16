# Part 9: Killing the Hop Tax — 29 Real-Kernel KVM Campaigns, 128-Router Fabrics, and `NHA_GROUP` Weighted SprayPoint

*Part 9 of [SprayPoint at Home](./). Previous: [Part 8: Ordered Chaos at Home](08-ordered-chaos-at-home.md). Next: [Part 10: Breaking the Static WCMP Pareto Wall](10-adaptive-wcmp.md).*

[Part 8](08-ordered-chaos-at-home.md) left two results in tension:
- On colliding elephant pairs, pairing SprayPoint router FIBs with host `tc` eBPF FlowCut, shallow 1 ms ECN, and Linux MPTCP beat `SPF-ECMP` by 1.5–3.2×.
- On dense `skewed-permutation` and `all-pairs` elastic TCP, equal-weight SprayPoint trailed `SPF-ECMP` by 20–30% because detour packets consumed 2–3× as many fabric hops.

Two questions remained open:
1. **Generalization:** Part 8 ran on one graph seed without Clos or Fat-Tree baselines, mixed 64 KB RPC mice, collective `Ring-AllReduce` barriers, mid-flight link blackholes, or fabrics past 32 routers ($\ell = 1$).
2. **Router weights without a traffic matrix:** Can kernel `NHA_GROUP` WCMP weights derived solely from topology cut the hop tax without sacrificing elephant breakouts?

We moved the NixOS KVM harness onto a 32-thread / 256 GiB Xeon host (`sokk-02`) and ran **29 full-VM KVM campaigns** ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md))—first scaling unweighted SprayPoint to 128 Linux routers / 384 links / 256 network namespaces in one VM (Campaigns 1–7), then programming topology-only 16:4:1 geometric hop-decay weights in `spraypoint-core` and `spraypoint-linux` (Campaign 8).

---

## 1. Campaigns 1–7: Multi-Seed Confidence, Clos Baselines, Mice, Faults, and 128 Routers

### 1.1 Multi-Seed Confidence and Clos / Fat-Tree Baselines (Campaigns 1, 2, 7)

Campaign 1 repeated `regular/16/6` across $K = 5$ independent graph seeds $\times$ 3 within-seed reps (15 runs/cell, reporting mean $\pm$ between-seed SD across the 5 seed means): `SPF-ECMP` `elephant-pairs` stayed capped at 82–90 Mbps, single-socket SprayPoint `mptcp-8-static` reached 139.6 ± 6.7 Mbps CUBIC (`static-16` 242.4 ± 10.8 Mbps, 2.89× SPF), and `flowcut-ecn-only` cut `skewed-permutation` between-seed SD from ±7.6–12.3 Mbps (`static-1`) to ±1.8–4.9 Mbps while halving peak link utilization (0.87–0.98 to 0.48–0.49).

Campaign 2 compared flat expanders against 2-tier folded Clos and a 3-tier $k = 6$ Fat-Tree (45 6-port switches, 108 links, populated at 1 host per edge switch = 18 hosts) under `flowcut-ecn-only` (BBR shown; full 3-CC rows in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Fabric (`skewed-permutation`, `flowcut-ecn-only`) | Switches (Radix) | Cables | Strategy | BBR Goodput | Mbps / Switch | Mbps / Cable | Peak Util |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| **`regular/16/6`** (25 Mbit/s, 16h) | **16** (7p uniform) | **48** | Unweighted SprayPoint | 239.8 Mbps | 14.99 | 5.00 | 0.52 |
| `clos(16,4)` (25 Mbit/s, 16h) | 20 (16×5p + 4×16p) | 64 (+33%) | `SPF-ECMP` | 346.9 Mbps | **17.34** | **5.42** | 0.35 |
| `fat-tree k=6` (25 Mbit/s, **18h = 1/ToR**) | 45 (6p uniform) | 108 (2.25×) | `SPF-ECMP` | 324.4 Mbps | 7.21 | 3.00 | 0.45 |
| **`regular/32/6`** (15 Mbit/s, 32h) | **32** (7p uniform) | **96** | Unweighted SprayPoint | 244.5 Mbps | 7.64 | **2.55** | 0.64 |
| `clos(32,6)` (15 Mbit/s, 32h) | 38 (32×7p + 6×32p) | 192 (2.0×) | `SPF-ECMP` | 372.7 Mbps | **9.81** | 1.94 | 0.29 |

Two structural caveats apply to these normalized ratios:
1. **1-host-per-ToR Fat-Tree population:** A full $k = 6$ Fat-Tree supports $k^3/4 = 54$ hosts (3 per edge switch); Campaign 2 attached 1 host per edge switch (18 hosts) to match 16-host traffic scale. At that density, 27 aggregation/core switches originate no host traffic, so unweighted `regular/16/6` delivers 2.1–2.2× more goodput per switch and 1.7–1.8× more per cable.
2. **Matched leaf radix vs. matched cable budget:** `regular/32/6` uses 32 uniform 7-port switches (96 cables), whereas `clos(32,6)` matches leaf degree ($d = 6$) by adding six 32-port spines (192 cables). Because `clos(32,6)` matches leaf degree rather than cable count, a 32-host 1-to-1 permutation leaves >70% of its 6-spine capacity idle (peak utilization 0.26–0.29) while doubling the cable denominator; true *same-cable* Clos comparisons (64 vs. 64 cables) follow in [Part 12](12-same-budget-zero-spines.md).

In Campaign 7, raising 32-switch radix across $d = 4 \to 6 \to 8$ scaled single-socket CUBIC `mptcp-8-static` from 104.3 to 155.3 Mbps ($\le 12$ retransmits) and `static-16` from 2.25× to 4.30× `SPF-ECMP`.

### 1.2 Mice Tail FCT, `Ring-AllReduce`, and Unreconverged Link Faults (Campaigns 4, 5, 6)

- **MPTCP hurts short 64 KB RPC mice:** In `tcp-mixed-fct` (64 KB RPCs with 25 ms think time alongside 4 saturated elephants), `mptcp-4` and `mptcp-8` inflated mouse p99 FCT by 2.5–4.5× (202–455 ms vs. 76–114 ms on single-flow FlowCut—degrading `clos(16,4)` mice similarly) due to `MP_JOIN` handshake overhead and cross-subflow receive-window head-of-line blocking.
- **Single-flow FlowCut improves both mice FCT and `Ring-AllReduce`:** On the same mixed workload, `flowcut-ecn-only` cut BBR mouse p99 FCT by 28% (106.1 to 76.3 ms). On 16-host `Ring-AllReduce` (8 rounds $\times$ 512 KB), `flowcut-ecn-25ms` cut unweighted SprayPoint barrier time by 26–35% across all three CCs (2.55–2.68 s vs. 3.56–3.95 s `static-1`), though unweighted hop tax still trailed `SPF-ECMP` (1.59–1.74 s).
- **Mid-flow link blackhole without control-plane reconvergence (Campaign 5):** Bringing down the busiest link at $t = 3.0\text{ s}$ in `blackhole` mode prunes local `NHA_OIF` members on the two incident switches while leaving upstream routers unreconverged (0 `spraypointd` updates), creating transit blackholes whenever upstream routers forward into an incident switch that lost its sole `Pointing` parent. Where `static-1` flows crossed an unreconverged path (losing 15–28%), single-flow FlowCut recovered +11–34% and CUBIC `mptcp-4-ecn-25ms` reached 1.76–2.77× `static-1` (where `static-1` missed the failed path, `blackhole` FlowCut stayed within -8% to +3%, while BBR `mptcp-8` dipped -29% on `failure-16` `elephant-pairs`).

### 1.3 Scaling to 128 Routers ($\ell = 2$) and Linux’s `nexthop_is_good_nh()` ARP Trap (Campaign 3)

Scaling one KVM guest to 64 routers ($\ell = 1$) and 128 routers ($\ell = 2$, 384 links, 256 network namespaces) initially tripped a verification failure in `00-verify`:

```text
AssertionError: static mode must stay pinned: sports={41526}, hops={8, 2}
```

A single inner flow with constant outer UDP source port `41526` exited two different first-hop interfaces on `r0`, despite `net.ipv4.fib_multipath_use_neigh=0`. Inspecting Linux’s [`net/ipv4/nexthop.c`](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/net/ipv4/nexthop.c) explained why: legacy `RTA_MULTIPATH` routes honor `fib_multipath_use_neigh`, whereas standalone `NHA_GROUP` objects (`nexthop_select_path_hthr()`) call `nexthop_is_good_nh()` unconditionally. At 64–128 routers, ARP entries warmed during setup were garbage-collected before `00-verify`; packet 1 moved the peer into `NUD_INCOMPLETE`, and packet 2 arrived ~100 µs later, saw `!nexthop_is_good_nh()`, and fell back to group member 0.

Installing `ip neigh replace ... nud permanent` entries on `/31` point-to-point fabric links ([`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py)) fixed 64- and 128-router VMs. At 10 Mbit/s link shaping (`Peak Util = 0.90–0.99`), 2-level SprayPoint ($W_0 \to W_1 \to W_2 \to I \to O$) reached 2.28× SPF at 64 routers (1 retransmit) and 2.42× SPF at 128 routers (7 retransmits) on single-socket `mptcp-8-static`, while `flowcut-ecn-only` outperformed 512–1,024-subflow MPTCP on 128-host `skewed-permutation` (473.3 vs. 336–345 Mbps)—still trailing `SPF-ECMP` (661.2 Mbps) due to unweighted 4–5-hop detours.

---

## 2. Topology-Only `NHA_GROUP` Weights and ECN FlowCut’s Detour Bias

Unlike [Part 5](05-the-flat-optimum-trap.md)’s offline LPs, `spraypointd` does not know the traffic matrix; it only knows the topology and the `Pointing` DAG. In `WaypointRings` ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)), every router $v$ sits in a unique ring domain for destination $t$ ($t$, $W_0 \dots W_\ell$, $I$, or $O$ at BFS distance $d_I(v)$ from $I$), and every pointing edge steps strictly down one ring, giving an exact deterministic pointing hop count $H_{\text{point}}(v, t)$:

$$L(u, v, t) = 1 + H_{\text{point}}(v, t), \qquad \Delta(u, v, t) = L(u, v, t) - \min_{w \in N(u)} L(u, w, t) \ge 0.$$

On `regular/16/6` ($d = 6, \ell = 1$), an adjacent source-destination pair typically has one 1-hop port ($\Delta = 0$), two 2-hop ports ($\Delta = 1$), and three 3-hop ports ($\Delta = 2$). Equal `[1, 1, 1, 1, 1, 1]` weights send only 16.7% of bytes over the direct link and 50.0% over 3-hop detours (2.33 hops/byte).

Under geometric hop decay (`HopDecay { max_weight: 16, decay: 4 }`, vs. flat `ShortestBias` 8:1),

$$w(\Delta) = \max\!\left(1,\; \left\lfloor \frac{16}{4^\Delta} \right\rfloor\right) \implies 16 : 4 : 1 \quad\text{for }\Delta = 0,\; 1,\; \ge 2,$$

weights `[16, 4, 4, 1, 1, 1]` (sum 27) send 59.3% of initial hashes over the 1-hop link, 29.6% over 2-hop detours, and 11.1% over 3-hop detours, cutting mean hops from 2.33 to 1.52 (-35%). Paired with `flowcut-ecn-only` (`gap_ns = 0`), uncongested shortest paths emit zero `CE` marks and stay pinned at $\Delta = 0$, whereas congested shortest paths emit `CE` marks that re-hash flows onto $\Delta = 1$ detours, where they remain pinned as long as the detour stays below `ce_threshold`:

```mermaid
flowchart LR
    New["New Flow / Subflow"] -->|"WCMP Hash (16:4:1)"| Short["Shortest Port (Δ=0, weight 16)"]
    New -->|"29.6%"| Det1["+1-Hop Detour (Δ=1, weight 4)"]
    New -->|"11.1%"| Det2["+2-Hop Detour (Δ=2, weight 1)"]
    Short -->|"Queue < 1ms (CE=0)"| Pin["Stays Pinned at Δ=0 (Zero Hop Tax)"]
    Short -->|"Congested: CE=1 -> FlowCut Re-hash"| Escape["40.7% Escape per Cut (73% land on Δ=1)"]
    Escape --> Det1
    Det1 -->|"Uncongested (CE=0)"| Absorb["Pinned While Detour Stays CE=0"]
```

**Netlink read-back quirk:** In [`crates/spraypoint-linux/src/backend.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-linux/src/backend.rs), Linux `NHA_GROUP` encodes `weight - 1` in byte `m[4]` (`0..=254` $\leftrightarrow$ `1..=255`). Under `nexthop_compat_mode`, Linux attaches a redundant `RTA_MULTIPATH` attribute to routes referencing $\ge 2$-member groups, but omits `RTA_MULTIPATH`—and any weight field—when link failures leave a group with 1 member (`RTA_OIF + RTA_GATEWAY`). Modeling both (`CompatibilityView::Single` vs. `Multipath`) preserved exact read-back and zero-write `reconcile` idempotence.

---

## 3. Campaign 8 Results: Erasing Most of the Hop Tax

Campaign 8 (`seed = 1, reps = 2`; multi-seed $K = 5$ validation follows in [Part 10](10-adaptive-wcmp.md), full 3-CC tables in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)) interleaved 16:4:1 hop decay, flat 8:1 shortest-bias, unweighted SprayPoint, and `SPF-ECMP` inside the same KVM boots across CUBIC, DCTCP, and BBR:

| Workload & Fabric (DCTCP representative; 3-CC gap erased) | Unweighted SprayPoint | **16:4:1 Hop Decay** | `SPF-ECMP` | 3-CC Hop-Tax Gap Erased |
| --- | ---: | ---: | ---: | :--- |
| **`regular/16/6` `skewed-permutation`** (`flowcut-ecn-25ms`) | 231.5 Mbps | **286.1 Mbps** (+24%) | 306.3 Mbps | **61–86%** *(CUBIC `mptcp-8` beats SPF +1.7%)* |
| **`regular/16/6` `all-pairs`** (`static-1` / `flowcut`) | 279.1 / 262.3 Mbps | **354.0 / 338.6 Mbps** | 379.9 / 383.3 Mbps | **47–74%** *(-8 to -13% fabric TX bytes)* |
| **`regular/32/6` `skewed-permutation`** (`flowcut-ecn-only`, 15M) | 237.2 Mbps | **313.6 Mbps** (+32%) | 345.6 Mbps | **61–71%** *(BBR 321.0 Mbps = 1.72× `clos(32,6)`/cable)* |
| **`regular/16/6` `Ring-AllReduce` barrier** (`flowcut-ecn-only`) | 2,527 ms | **1,996 ms** (-21%) | 1,598 ms | **57–67%** of post-FlowCut gap across all 3 CCs |
| **`regular/16/6` `tcp-mixed-fct` 64 KB mice p99** | 119.0 ms | **93.7 ms** (-21%) | 80.1 ms | **-14% to -24%** mice p99 *(BBR 71.3 vs. 61.4 ms)* |

At 32 switches, geometric 16:4:1 separated from flat 8:1 (313.6 vs. 280.8 Mbps DCTCP) because larger graphs expose wider $\Delta = 1$ vs. $\Delta = 2$ choices, bringing `regular/32/6` (32 7-port switches, 96 cables) to 3.34 vs. 1.94 Mbps/cable (1.72×) and 10.03 vs. 9.81 Mbps/switch against leaf-radix-matched `clos(32,6)` (192 cables).

On `elephant-pairs`, however, 16-switch gains and 32-switch static bias diverged:

| Fabric & CC (`elephant-pairs`, `mptcp-8-static`) | `SPF-ECMP` | Unweighted SprayPoint | **16:4:1 Hop Decay** | Outcome |
| --- | ---: | ---: | ---: | :--- |
| **`regular/16/6` DCTCP** (25 Mbit/s) | 88.1 Mbps | 124.2 Mbps | **149.9 Mbps** (+21%) | 1.70× SPF; shorter 2-hop detours cut RTT spread 2–3× |
| **`regular/16/6` BBR** (25 Mbit/s) | 79.9 Mbps | 93.3 Mbps | **123.1 Mbps** (+32%) | 1.54× SPF (CUBIC 153.5 Mbps = 1.74×, -27% TX) |
| **`regular/32/6` DCTCP** (15 Mbit/s) | 53.2 Mbps | **146.8 Mbps** | 112.0 Mbps (-24%) | 2.11× SPF, -40% fabric TX, but over-pins direct link |
| **`regular/32/6` CUBIC** (15 Mbit/s) | 51.6 Mbps | **132.7 Mbps** | 113.5 Mbps (-15%) | 2.20× SPF, -41% fabric TX (BBR rises 85.1 → 118.3 Mbps) |

At 16 switches, steering overflow onto 2-hop rather than 3-hop detours lifted MPTCP elephant goodput across all three CCs. At 32 switches (15 Mbit/s), static 16:4:1 concentrated ~59% of initial subflow hashes onto the single direct link, trading 15–24% peak CUBIC/DCTCP elephant throughput for 40–41% lower fabric TX.

[Part 10](10-adaptive-wcmp.md) fixes what breaks next when higher switch radix swamps fixed per-port weights—and replaces global static decay with a loop-free, router-local adaptive `NHA_GROUP` controller.

# Part 9: Killing the Hop Tax — 29 Real-Kernel KVM Campaigns, 128-Router Fabrics, and `NHA_GROUP` Weighted SprayPoint

*Part 9 of [SprayPoint at Home](./). Previous: [Part 8: Ordered Chaos at Home](08-ordered-chaos-at-home.md). Next: [Part 10: Breaking the Static WCMP Pareto Wall](10-adaptive-wcmp.md).*

[Part 8](08-ordered-chaos-at-home.md) left two results in tension:
- On colliding elephant pairs, pairing SprayPoint router FIBs with host `tc` eBPF **FlowCut**, shallow `1 ms` `fq_codel` ECN, and Linux 6.18 **MPTCP** beat `SPF-ECMP` by `1.5×–3.2×`.
- On dense `skewed-permutation` and `all-pairs` elastic TCP, equal-weight SprayPoint still trailed `SPF-ECMP` by `20%–30%` on aggregate goodput because detour packets consumed 2–3× as many fabric hops.

Two questions remained open:
1. **Generalization:** Part 8 ran on one graph seed against `SPF-ECMP` on the same expander, without Clos or Fat-Tree baselines, mixed 64 KB RPC mice, collective `Ring-AllReduce` barriers, mid-flight link blackholes, or fabrics past 32 routers (`levels = 1`).
2. **Router weights without a traffic matrix:** Can kernel `NHA_GROUP` WCMP weights derived solely from topology cut the hop tax without sacrificing elephant breakouts?

We moved the NixOS KVM harness onto a 32-thread / 256 GiB Xeon host (`sokk-02`) and ran **29 full-VM KVM campaigns** ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md), [`scripts/run-sokk02-campaigns.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-campaigns.sh), [`scripts/run-sokk02-wcmp.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-wcmp.sh))—first pushing unweighted SprayPoint up to 128 Linux routers / 384 links / 256 network namespaces in one VM (Campaigns 1–7), then programming topology-only `16 : 4 : 1` geometric hop-decay weights in `spraypoint-core` and `spraypoint-linux` (Campaign 8). All 29 campaigns passed, with `16 : 4 : 1` `NHA_GROUP` weights + ECN-only FlowCut closing `61%–86%` of the `skewed-permutation` hop-tax gap (`47%–74%` on `all-pairs`) and delivering `1.72×` more goodput per cable than a leaf-radix-matched (`2×`-cable) 2-tier Clos at 32 hosts.

---

## 1. Twenty-Six Unweighted Campaigns: Multi-Seed, Clos Baselines, Mice, Faults, and 128 Routers

### 1.1 Multi-Seed Confidence and Clos / Fat-Tree Baselines (Campaigns 1, 2, 7)

Campaign 1 repeated the `regular/16/6` matrix across **$K = 5$ independent graph seeds $\times$ 3 within-seed repetitions (`15` runs/cell)**, reporting mean $\pm$ between-seed SD across the 5 seed means (`df = 4`):
- `SPF-ECMP` `elephant-pairs` stayed capped at `82.4–89.5 ± 0.1–0.6 Mbps`, while SprayPoint reached `139.6 ± 6.7 Mbps` (`1.69×` vs. `static-1`, CUBIC `mptcp-8-static`) and `242.4 ± 10.8 Mbps` (`2.89×` vs. `SPF-ECMP` `static-16`).
- On `skewed-permutation`, `flowcut-ecn-only` cut between-seed SD to `±1.8–4.9 Mbps` versus `static-1`’s `±7.6–12.3 Mbps` (`±3.0–5.8` vs. `±16.5–25.3 Mbps` pooled across all 15 runs) while halving `Peak Util` (`0.87–0.98 → 0.48–0.49`).

Campaign 2 (`seed = 1`, `reps = 2–3`) compared flat expanders (`regular/16/6`, `regular/32/6`) against 2-tier folded Clos (`clos(16,4)`, `clos(16,6)`, `clos(32,6)`) and a 3-tier $k = 6$ Fat-Tree (`45` 6-port switches, `108` links, populated at 1 host per edge switch = `18` hosts) at matched link rates under `flowcut-ecn-only`:

| Fabric (`skewed-permutation`, `flowcut-ecn-only`) | Switches (Radix) | Cables | Strategy & CC | Goodput | Mbps / Switch | Mbps / Cable | Peak Util |
| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |
| **`regular/16/6`** (`25 Mbit/s`, 16h) | **16** (7p uniform) | **48** | Unweighted SprayPoint (BBR / DCTCP) | `239.8` / `238.8 Mbps` | `14.99` / `14.93` | `5.00` / `4.98` | `0.52 / 0.47` |
| `clos(16,4)` (`25 Mbit/s`, 16h) | 20 (16×5p + 4×16p) | 64 (+33%) | `SPF-ECMP` (BBR / DCTCP) | `346.9` / `341.7 Mbps` | **`17.34` / `17.09`** | **`5.42` / `5.34`** | `0.35 / 0.32` |
| `clos(16,6)` (`25 Mbit/s`, 16h) | 22 (16×7p + 6×16p) | 96 (2.0×) | `SPF-ECMP` (DCTCP / BBR) | `349.8` / `341.9 Mbps` | `15.90` / `15.54` | `3.64` / `3.56` | `0.24 / 0.27` |
| **`fat-tree k=6`** (`25 Mbit/s`, **18h = 1/ToR**) | 45 (6p uniform) | 108 (2.25×) | `SPF-ECMP` (BBR / CUBIC) | `324.4` / `289.8 Mbps` | `7.21` / `6.44` | `3.00` / `2.68` | `0.45–0.50` |
| **`regular/32/6`** (`15 Mbit/s`, 32h) | **32** (7p uniform) | **96** | Unweighted SprayPoint (BBR / DCTCP) | `244.5` / `227.9 Mbps` | `7.64` / `7.12` | **`2.55` / `2.37`** | `0.64 / 0.58` |
| `clos(32,6)` (`15 Mbit/s`, 32h) | 38 (32×7p + 6×32p) | 192 (2.0×) | `SPF-ECMP` (BBR / DCTCP) | `372.7` / `379.4 Mbps` | **`9.81` / `9.99`** | `1.94` / `1.98` | `0.29 / 0.26` |

*(With 8-subflow MPTCP on 16-host fabrics, `regular/16/6` DCTCP `mptcp-8-ecn-25ms` reached `253.1 Mbps` = `15.82 Mbps/sw` and `5.27 Mbps/cable`, vs. `347.5 Mbps` on `clos(16,4)` CUBIC `mptcp-8-static`.)*

Two structural caveats apply to these normalized ratios:
1. **1-host-per-ToR Fat-Tree population:** A full $k = 6$ Fat-Tree supports $k^3/4 = 54$ hosts (3 per edge switch); Campaign 2 attached 1 host per edge switch (`18` hosts) to match 16-host traffic scale. At that density, 27 aggregation/core switches originate no host traffic, so unweighted `regular/16/6` delivers `2.1×–2.2×` more goodput per switch and `1.7×–1.8×` more per cable.
2. **Matched leaf radix vs. matched cable budget:** `regular/32/6` uses 32 uniform 7-port switches (`96` cables), whereas `clos(32,6)` matches leaf degree (`d = 6`) by adding six 32-port spines (`192` cables). Even unweighted `regular/32/6` beat `clos(32,6)` by `1.20×–1.31×` per cable (`2.55` vs. `1.94 Mbps/cable`), while trailing per box (`7.64` vs. `9.81 Mbps/switch`). Because `clos(32,6)` matches leaf degree rather than cable count, a 32-host 1-to-1 permutation leaves >70% of its 6-spine capacity idle (`Peak Util = 0.26–0.29`) while doubling the cable denominator; true *same-cable* Clos comparisons (`64` vs. `64` cables) follow in [Part 12](12-same-budget-zero-spines.md).
3. **Radix scaling (`d = 4 → 6 → 8` at 32 switches, Campaign 7):** Increasing switch degree scaled single-socket CUBIC `mptcp-8-static` from `104.3 → 138.5 → 155.3 Mbps` ($\le 12$ retransmits) and `static-16` from `2.25× → 3.18× → 4.30×` `SPF-ECMP`.

### 1.2 Mice Tail FCT, `Ring-AllReduce`, and Unreconverged Link Faults (Campaigns 4, 5, 6)

- **MPTCP hurts short 64 KB RPC mice:** In `tcp-mixed-fct` (64 KB RPCs with 25 ms think time alongside 4 saturated elephants on `regular/16/6`), `mptcp-4` and `mptcp-8` inflated mouse `p99` FCT by `2.5×–4.5×` (`202–455 ms` vs. `76–114 ms` on single-flow FlowCut—and degraded `clos(16,4)` mice similarly) due to `MP_JOIN` handshake overhead and cross-subflow receive-window head-of-line blocking.
- **Single-flow FlowCut improves both mice FCT and `Ring-AllReduce`:** On the same mixed workload, `flowcut-ecn-only` cut BBR mouse `p99` FCT by `28%` (`106.1 → 76.3 ms`). On 16-host `Ring-AllReduce` (`8` rounds $\times$ `512 KB`), `flowcut-ecn-25ms` cut unweighted SprayPoint barrier time by `26%–35%` across all three CCs (`2,549–2,677 ms` vs. `3,561–3,945 ms` `static-1`), though unweighted hop tax still trailed `SPF-ECMP` (`1,587–1,739 ms`).
- **Mid-flow link blackhole without control-plane reconvergence (Campaign 5):** Bringing down the busiest fabric link at `t = 3.0 s` (`ip link set down`) in `blackhole` mode prunes local `NHA_OIF` members on the two incident switches while leaving remote routers unreconverged (`0` `spraypointd` updates), creating transit blackholes whenever upstream routers forward into an incident switch that lost its sole `Pointing` parent. Where `static-1` flows crossed an unreconverged path (losing `15%–28%`), single-flow FlowCut recovered `+11%–34%` (`166.5 → 214.0 Mbps` on `failure-16` DCTCP `skewed-perm`; `34.9 → 46.6 Mbps` on `failure-32` CUBIC `elephant-pairs`) and CUBIC `mptcp-4-ecn-25ms` reached `1.76×–2.77×` `static-1` (where `static-1` missed the failed path, `blackhole` FlowCut stayed within `-8%` to `+3%`, while BBR `mptcp-8` dropped `-29%` on `failure-16` `elephant-pairs`).

### 1.3 Scaling to 128 Routers (`levels = 2`) and Linux’s `nexthop_is_good_nh()` ARP Trap (Campaign 3)

Scaling one KVM guest to 64 routers (`levels = 1`) and 128 routers (`levels = 2`, 384 links, 256 network namespaces) initially tripped a verification failure in `00-verify`:

```text
AssertionError: static mode must stay pinned: sports={41526}, hops={8, 2}
```

A single inner flow with constant outer UDP source port `41526` exited two different first-hop interfaces on `r0`, despite `net.ipv4.fib_multipath_use_neigh=0`. Inspecting Linux’s [`net/ipv4/nexthop.c`](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/net/ipv4/nexthop.c) explained why: legacy `RTA_MULTIPATH` routes honor `fib_multipath_use_neigh`, whereas standalone `NHA_GROUP` objects (`nexthop_select_path_hthr()`) call `nexthop_is_good_nh()` unconditionally. At 64–128 routers, ARP entries warmed during setup were garbage-collected before `00-verify`; packet 1 moved the peer into `NUD_INCOMPLETE`, and packet 2 arrived `~100 µs` later, saw `!nexthop_is_good_nh()`, and fell back to group member `0`.

Installing `ip neigh replace ... nud permanent` entries on `/31` point-to-point fabric links ([`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py)) fixed 64- and 128-router VMs completely. At `10 Mbit/s` link shaping on 14–24 vCPU / 32–96 GiB guests (`Peak Util = 0.90–0.99`), 2-level SprayPoint ($W_0 \to W_1 \to W_2 \to I \to O$) passed end-to-end at 128 routers: single-socket `mptcp-8-static` reached `2.28×` SPF at 64 routers (`1 retx`) and `2.42×` SPF at 128 routers (`7 retx`), while `flowcut-ecn-only` outperformed 512–1,024-subflow MPTCP on 128-host `skewed-permutation` (`473.3` vs. `336–345 Mbps`)—still trailing `SPF-ECMP` (`661.2 Mbps`) due to unweighted 4–5-hop detours.

---

## 2. Topology-Only `NHA_GROUP` Weights and ECN FlowCut’s Detour Bias

Unlike [Part 5](05-the-flat-optimum-trap.md)’s offline LPs, `spraypointd` does not know the traffic matrix; it only knows the topology and the `Pointing` DAG. In `WaypointRings` ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)), every router $v$ sits in a unique ring domain for destination $t$ ($t$, $W_0 \dots W_\ell$, $I$, or $O$ at BFS distance $d_I(v)$ from $I$), and every pointing edge steps strictly down one ring, giving an exact deterministic pointing hop count $H_{\text{point}}(v, t)$ (`0` at $t$, $k + 1$ on $W_k$, $\ell + 2$ on $I$, $\ell + 2 + d_I(v)$ on $O$):

$$L(u, v, t) = 1 + H_{\text{point}}(v, t), \qquad \Delta(u, v, t) = L(u, v, t) - \min_{w \in N(u)} L(u, w, t) \ge 0.$$

On `regular/16/6` ($d = 6, \ell = 1$), an adjacent source-destination pair typically has one 1-hop port ($\Delta = 0$), two 2-hop ports ($\Delta = 1$), and three 3-hop ports ($\Delta = 2$). Equal `[1, 1, 1, 1, 1, 1]` weights send only `16.7%` of bytes over the direct link and `50.0%` over 3-hop detours (`2.33` hops/byte).

We added two 1-byte (`1..=255`) weight policies in `SprayWeights` (`Strategy::SpraypointWeighted`):

1. **Geometric hop decay (`spraypoint_d4`: `HopDecay { max_weight: 16, decay: 4 }`):**
   $$w(\Delta) = \max\!\left(1,\; \left\lfloor \frac{16}{4^\Delta} \right\rfloor\right) \implies 16 : 4 : 1 \quad\text{for }\Delta = 0,\; 1,\; \ge 2.$$
   On `[16, 4, 4, 1, 1, 1]` (sum `27`), `59.3%` of initial hashes take the 1-hop link, `29.6%` take 2-hop detours, and `11.1%` take 3-hop detours, dropping mean hops from `2.33` to `1.52` (`-35%`).
2. **Flat shortest-bias (`spraypoint_w8`: `ShortestBias { shortest: 8, detour: 1 }`):** Assigns `8` to $\Delta = 0$ and `1` to $\Delta \ge 1$.

### Coupling `16 : 4 : 1` WCMP With `flowcut-ecn-only`

Under static 5-tuple hashing, `16 : 4 : 1` leaves ~59% of flows pinned to the direct link even after it congests. Paired with `flowcut-ecn-only` (`gap_ns = 0`), uncongested shortest paths emit zero `CE` marks and stay pinned at $\Delta = 0$, whereas congested shortest paths (`queue > 1 ms`) emit `CE` marks that re-hash flows across the `16 : 4 : 1` group (`40.7%–64.4%` detour escape per cut, preferentially $\Delta = 1$), where flows remain as long as the detour path stays below `ce_threshold`:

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

### Netlink Read-Back Asymmetry for 1-Byte `NHA_GROUP` Weights

In [`crates/spraypoint-linux/src/backend.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-linux/src/backend.rs), Linux `NHA_GROUP` (`struct nexthop_grp`) encodes `weight - 1` in byte `m[4]` (`0..=254` $\leftrightarrow$ `1..=255`). Under `nexthop_compat_mode`, Linux attaches a redundant `RTA_MULTIPATH` attribute (`rtnh_hops = weight - 1`) to routes referencing groups with $\ge 2$ members, but omits `RTA_MULTIPATH`—and any weight field—when link failures leave a group with `1` member (`RTA_OIF + RTA_GATEWAY`). Modeling both (`CompatibilityView::Single` vs. `Multipath`) preserved exact read-back and zero-write `reconcile` idempotence.

---

## 3. Campaign 8 Results: Erasing Most of the Hop Tax

Each Campaign 8 VM (`seed = 1`, `reps = 2`) interleaved `spraypoint_d4` (`16:4:1`), `spraypoint_w8` (`8:1`), unweighted `spraypoint`, and `spf_ecmp` inside the same boot across CUBIC, DCTCP, and BBR, asserting live `ip -j nexthop show` weights before every run. (Multi-seed $K = 5$ WCMP replication follows in [Part 10](10-adaptive-wcmp.md).)

### 3.1 `skewed-permutation` and `all-pairs` (`regular/16/6`, 25 Mbit/s)

| Pattern & CC (Treatment) | Unweighted `spraypoint` | **`spraypoint_d4` (`16:4:1`)** | `spraypoint_w8` (`8:1`) | `spf_ecmp` | Remaining Gap vs. SPF |
| --- | ---: | ---: | ---: | ---: | ---: |
| **`skewed-perm` CUBIC** (`flowcut-ecn-25ms`) | `222.5 Mbps` (`0.506`) | **`282.4 Mbps`** (`+27%`, `0.582`) | `268.2 Mbps` | `302.1 Mbps` (`0.921`) | `-6.5%` *(75% erased)* |
| **`skewed-perm` CUBIC** (`mptcp-8-ecn-25ms`) | `248.8 Mbps` (`0.587`) | **`292.3 Mbps`** (`+17%`, `0.630`) | `286.8 Mbps` | `287.3 Mbps` (`0.769`) | **`+1.7%` (beats SPF)** |
| **`skewed-perm` DCTCP** (`flowcut-ecn-25ms`) | `231.5 Mbps` (`0.465`) | **`286.1 Mbps`** (`+24%`, `0.669`) | `274.6 Mbps` | `306.3 Mbps` (`0.914`) | `-6.6%` *(73% erased)* |
| **`skewed-perm` BBR** (`flowcut-ecn-only`) | `240.0 Mbps` (`0.549`) | `286.7 Mbps` (`+19%`, `0.715`) | **`287.4 Mbps`** (`+20%`) | `294.1 Mbps` (`0.921`) | `-2.3%` *(86% erased)* |
| **`all-pairs` CUBIC** (`flowcut-ecn-only`) | `277.4 Mbps` (`517 MB` TX) | `340.0 Mbps` (`475 MB` TX) | **`344.2 Mbps`** (`+24%`) | `373.7 Mbps` (`432 MB` TX) | `-7.9%` `w8` / `-9.0%` `d4` *(65–69% erased)* |
| **`all-pairs` DCTCP** (`static-1` / `flowcut`) | `279.1` / `262.3 Mbps` | **`354.0` / `338.6 Mbps`** (`+29%`) | `331.5` / `323.3 Mbps` | `379.9` / `383.3 Mbps` | `-6.8%` / `-11.7%` *(63–74% erased)* |
| **`all-pairs` BBR** (`flowcut-ecn-only`) | `322.9 Mbps` (`613 MB` TX) | `380.8 Mbps` (`531 MB` TX) | **`384.3 Mbps`** (`+19%`) | `446.1 Mbps` (`501 MB` TX) | `-13.9%` `w8` / `-14.6%` `d4` *(47–50% erased)* |

*(Under `flowcut-ecn-only` on `skewed-permutation`, CUBIC and DCTCP closed `66.8%` and `58.8%` of the gap at `272.5` vs. `295.8 Mbps` and `276.4` vs. `308.9 Mbps`.)* On `all-pairs` CUBIC, WCMP cut fabric link transmissions from `517 MB` to `468–475 MB` while raising delivered goodput from `277` to `340–344 Mbps`.

### 3.2 32-Switch Scale (`regular/32/6`, 15 Mbit/s): `61%–71%` Deficit Erased

At 32 switches (`campaign-8-wcmp-scale-32`), `16 : 4 : 1` separated cleanly from flat `8 : 1` because 32-router graphs expose wider $\Delta = 1$ vs. $\Delta = 2$ choices:
- **BBR (`skewed-permutation`, `flowcut-ecn-only`):** `252.3 → 321.0 Mbps` (`+27.2%`, `68%` of gap to `353.3 Mbps` SPF erased; fabric bytes per delivered byte `-29%`, `2.09 → 1.49`).
- **DCTCP (`flowcut-ecn-only`):** `237.2 → 313.6 Mbps` (`+32.2%`, `71%` of gap to `345.6 Mbps` erased).
- **CUBIC (`flowcut-ecn-only`):** `227.6 → 297.1 Mbps` (`+30.5%`, `61%` of gap to `342.3 Mbps` erased).

Against Campaign 2’s leaf-radix-matched `clos(32,6)` (`38` switches, `192` cables, `372.7 Mbps` BBR, `Peak Util = 0.26–0.29`; see [Part 12](12-same-budget-zero-spines.md) for matched-cable Clos), `regular/32/6` + `spraypoint_d4` (`32` 7-port switches, `96` cables, `321.0 Mbps`) reached **`3.34` vs. `1.94 Mbps/cable` (`1.72×`)** and **`10.03` vs. `9.81 Mbps/switch`**.

### 3.3 `elephant-pairs`: 16-Switch Gains vs. 32-Switch Static-Bias Tradeoff

| Fabric & CC (`elephant-pairs`) | `spf_ecmp` Ceiling | Unweighted `spraypoint` | **`spraypoint_d4` (`16:4:1`)** | Speedup vs. SPF |
| --- | ---: | ---: | ---: | ---: |
| `regular/16/6` CUBIC (`mptcp-8-static`) | `88.4 Mbps` | `151.0 Mbps` (`228 MB` TX) | **`153.5 Mbps`** (`167 MB` TX) | `1.74×` (`-27%` TX) |
| `regular/16/6` DCTCP (`mptcp-8-static`) | `88.1 Mbps` | `124.2 Mbps` (`204 MB` TX) | **`149.9 Mbps`** (`+21%`, `162 MB` TX) | `1.70×` |
| `regular/16/6` DCTCP (`mptcp-4-ecn-25ms`) | `88.7 Mbps` | `101.2 Mbps` (`29.9 ms` RTT) | **`146.7 Mbps`** (`+45%`, `9.1 ms` RTT) | `1.65×` |
| `regular/16/6` BBR (`mptcp-8-static`) | `79.9 Mbps` | `93.3 Mbps` (`61.3 ms` RTT) | **`123.1 Mbps`** (`+32%`, `32.9 ms` RTT) | `1.54×` |
| `regular/16/6` DCTCP (`static-16`) | `89.1 Mbps` | **`244.2 Mbps`** | `237.5 Mbps` (`-2.7%`) | `2.67×` |
| `regular/32/6` CUBIC (`mptcp-8-ecn-25ms` / `static`) | `51.8` / `51.6 Mbps` | `112.8` / **`132.7 Mbps`** (`215 MB` TX) | **`121.0`** (`+7%`) / `113.5 Mbps` (`-14.5%`, `127 MB` TX) | `2.34×` / `2.20×` (`-41%` TX) |
| `regular/32/6` DCTCP (`mptcp-8-static`) | `53.2 Mbps` | **`146.8 Mbps`** (`229 MB` TX) | `112.0 Mbps` (`-23.7%`, `136 MB` TX) | `2.11×` (`-40%` TX) |
| `regular/32/6` BBR (`mptcp-8-static` / `ecn-25ms`) | `45.9` / `37.8 Mbps` | `85.1` / **`99.0 Mbps`** | **`118.3`** (`+39%`) / `89.2 Mbps` (`-9.9%`) | `2.58×` / `2.36×` |
| `regular/32/6` DCTCP (`static-16`) | `51.4 Mbps` | **`186.2 Mbps`** (`324 MB` TX) | `158.9 Mbps` (`-14.7%`, `218 MB` TX) | `3.09×` (`-33%` TX) |

On `regular/16/6`, `16 : 4 : 1` improved single-socket MPTCP elephants across all three CCs because steering overflow onto 2-hop (`4 ms`) rather than 3-hop (`6 ms`) detours cut subflow RTT spread 2×–3×. At 32 switches (`15 Mbit/s`), static `16 : 4 : 1` concentrated ~59% of initial subflow hashes onto the single direct link, trading `14.5%–23.7%` peak CUBIC/DCTCP `mptcp-8-static` goodput for `40%–41%` lower fabric TX—the static-WCMP tradeoff we address with adaptive decay in [Part 10](10-adaptive-wcmp.md).

### 3.4 `Ring-AllReduce` and 64 KB Mouse FCT (`campaign-8-wcmp-fct-16`)

| Workload & Metric (`regular/16/6`, 25 Mbit/s) | CC (Treatment) | Unweighted `static-1` | Unweighted + FlowCut | **`spraypoint_d4` (`16:4:1`) + FlowCut** | `spf_ecmp` + FlowCut |
| --- | --- | ---: | ---: | ---: | ---: |
| **`Ring-AllReduce` barrier** *(lower = better)* | CUBIC (`flowcut-ecn-only`) | `4,790 ms` (`0.861`) | `2,571 ms` (`0.489`) | **`2,052 ms`** (`-20%`, `0.550`) | `1,730 ms` (`0.902`) |
| **`Ring-AllReduce` barrier** *(lower = better)* | DCTCP (`flowcut-ecn-only`) | `2,970 ms` (`0.899`) | `2,527 ms` (`0.455`) | **`1,996 ms`** (`-21%`, `0.599`) | `1,598 ms` (`0.834`) |
| **`Ring-AllReduce` barrier** *(lower = better)* | BBR (`flowcut-ecn-only`) | `4,824 ms` (`0.950`) | `2,761 ms` (`0.498`) | **`2,088 ms`** (`-24%`, `0.624`) | `1,754 ms` (`0.831`) |
| **`tcp-mixed-fct` 64 KB mice** `p50 / p95 / p99` | CUBIC (`flowcut-ecn-only`) | `43.7 / 78.9 / 107.9 ms` | `46.5 / 84.8 / 111.0 ms` | **`34.6 / 64.7 / 84.4 ms`** (`-24%` p99) | `30.0 / 49.1 / 70.4 ms` |
| **`tcp-mixed-fct` 64 KB mice** `p50 / p95 / p99` | DCTCP (`flowcut-ecn-25ms`) | `45.8 / 93.8 / 115.1 ms` | `47.0 / 92.1 / 119.0 ms` | **`36.0 / 77.3 / 93.7 ms`** (`-21%` p99) | `30.7 / 57.4 / 80.1 ms` |
| **`tcp-mixed-fct` 64 KB mice** `p50 / p95 / p99` | BBR (`flowcut-ecn-25ms`) | `48.9 / 79.2 / 95.5 ms` | `46.0 / 65.7 / 75.8 ms` | **`37.5 / 58.9 / 71.3 ms`** *(`68.3` on `w8`)* | `30.8 / 50.5 / 61.4 ms` |

`16 : 4 : 1` + FlowCut closed `57%–67%` of the remaining post-FlowCut `Ring-AllReduce` barrier gap to `SPF-ECMP` across all three CCs (`Peak Util = 0.55–0.62` vs. `0.83–0.90`) while lowering 64 KB mouse `p99` FCT by `21%–24%` on CUBIC and DCTCP.

---

## 4. The Parts 1–9 Static-WCMP Recipe

1. **Topology and neighbors:** Build flat degree-$d$ expanders (`p = 2, h = 2`; `levels = 1` up to 64 switches, `levels = 2` at 128+ switches), screen small irregular graphs with the $G - N[d]$ obstruction check ([Part 3](03-every-eight-node-graph.md)), and configure `/31` fabric neighbor entries `nud permanent` so `nexthop_is_good_nh()` never perturbs `NHA_GROUP` hashing.
2. **Router weights:** Replace uniform `1 : 1` Spray weights with geometric hop decay `16 : 4 : 1` (`HopDecay { max_weight: 16, decay: 4 }`) computed from `Pointing`-DAG path lengths.
3. **Switch AQM:** Enable RFC 6040 outer-header ECN propagation with shallow `fq_codel` marking (`ce_threshold ≈ 4–6 packets` at line rate, `250–1000 µs` on our testbed).
4. **Host transport:** Use ECN-triggered `FlowCut` (`gap_ns = 0` or `25 ms` fallback, `cooldown = 15 ms`) for RPC mice, collectives, and dense permutations; enable 4–8 MPTCP subflows selectively for long-lived elephant transfers (`1.5×–3.1×` over `SPF-ECMP`).

[Part 10](10-adaptive-wcmp.md) addresses what breaks when higher switch radix swamps fixed per-port weights, and introduces a loop-free, router-local adaptive `NHA_GROUP` controller.

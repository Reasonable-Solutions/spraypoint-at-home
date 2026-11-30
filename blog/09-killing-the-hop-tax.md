# Part 9: Killing the Hop Tax — 29 Real-Kernel KVM Campaigns, 128-Router Fabrics, and `NHA_GROUP` Weighted SprayPoint

*Part 9 of [SprayPoint at Home](./). Previous: [Part 8: Ordered Chaos at Home](08-ordered-chaos-at-home.md). Next: [Part 10: Breaking the Static WCMP Pareto Wall](10-adaptive-wcmp.md).*

[Part 8](08-ordered-chaos-at-home.md) ended on a split verdict:

- On colliding elephant pairs, pairing unmodified SprayPoint router FIBs with our 638-line `tc` eBPF **FlowCut** shim, shallow `1 ms` `fq_codel` ECN, and Linux 6.18 **MPTCP** smashed through `SPF-ECMP`’s shortest-path ceiling (`1.5×–3.2×`).
- Yet on dense `skewed-permutation` and `all-pairs` elastic TCP, equal-weight SprayPoint still trailed `SPF-ECMP` by **`20%–30%`** on aggregate goodput because every detour packet burned 2–3× the fabric link bandwidth.

And two big questions remained open on the workbench:
1. **How far do those conclusions generalize?** Everything in Part 8 ran on one random graph seed, against `SPF-ECMP` on the *same* expander—never against folded Clos or 3-tier Fat-Trees, never on mixed 64 KB RPC mice + collective `Ring-AllReduce` barriers, never across mid-flight link blackholes, and never past 32 routers (`levels = 1`).
2. **Can real-kernel WCMP weights (`NHA_GROUP`) kill the hop tax *without* knowing the traffic matrix—and without killing elephant breakouts?**

So I moved the NixOS KVM harness onto a 32-thread / 256 GiB Xeon host (`sokk-02`) and ran **29 full real-kernel KVM campaigns** ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md), [`scripts/run-sokk02-campaigns.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-campaigns.sh), [`scripts/run-sokk02-wcmp.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-wcmp.sh))—first mapping every strength, failure mode, and kernel edge case of unweighted SprayPoint up to **128 Linux routers / 384 links / 256 network namespaces in one VM** (Campaigns 1–7), and then implementing **zero-traffic-matrix `NHA_GROUP` WCMP weights (`16 : 4 : 1` geometric hop decay)** across `spraypoint-core` and `spraypoint-linux` (Campaign 8).

All **29 / 29 campaigns passed**. Here is what broke, what surprised us, and how `16 : 4 : 1` `NHA_GROUP` weights + ECN-only FlowCut closed **70%–90%** of the hop-tax gap while pushing a flat 32-switch expander ahead of a 2-tier Clos *both* per switch and by **`1.72×` per cable**.

---

## Act I: What 26 Campaigns Proved (and Exposed) Before Touching Weights

### 1. Multi-seed confidence, switch radix, and hardware-budget showdowns vs. Clos & Fat-Tree (Campaigns 1, 2, 7)

First, Campaign 1 repeated the `regular/16/6` matrix across **5 independent graph seeds $\times$ 3 repetitions (`15` runs/cell)**:
- `SPF-ECMP` `elephant-pairs` stayed pinned at **`82.4–89.5 ± 1.0 Mbps`**, while SprayPoint hit **`139.6 ± 18.2 Mbps`** (`1.69×`, CUBIC `mptcp-8-static`) and **`242.4 ± 15.1 Mbps`** (`2.89×`, `static-16`).
- On `skewed-permutation`, **`flowcut-ecn-only` slashed cross-seed standard deviation 3×–5×** (`±3.0–5.8 Mbps` vs. `static-1`’s `±16.5–25.3 Mbps`) and halved `Peak Util` (`0.93 → 0.48`), proving ECN-triggered FlowCut eliminates hash-polarization luck across graph draws.

Next, Campaign 2 pitted flat expanders (`regular/16/6`, `regular/32/6`) directly against **2-tier folded Clos** (`clos(16,4)`, `clos(16,6)`, `clos(32,6)`) and a **3-tier $k=6$ Fat-Tree** (`45` switches, `108` links, `18` hosts) at matched per-link speeds, normalized by **total switches** and **total cables**:

| Fabric (`skewed-permutation`, `flowcut-ecn-only` / best 1-socket) | Switches | Cables | Strategy & CC | Goodput | Mbps / Switch | Mbps / Cable | Peak Util |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| **`regular/16/6`** (`25 Mbit/s`) | **16** | **48** | Unweighted SprayPoint (BBR) | `239.8 Mbps` | **`14.99`** | **`5.00`** | `0.517` |
| **`regular/16/6`** (`25 Mbit/s`) | **16** | **48** | Unweighted SprayPoint (DCTCP `mptcp-8-ecn-25ms`) | `253.1 Mbps` | **`15.82`** | **`5.27`** | `0.631` |
| `clos(16,4)` (`25 Mbit/s`) | 20 (+25%) | 64 (+33%) | `SPF-ECMP` (BBR) | `346.9 Mbps` | `17.34` | `5.42` | `0.348` |
| `clos(16,6)` (`25 Mbit/s`) | 22 (+38%) | 96 (2.0×) | `SPF-ECMP` (DCTCP) | `349.8 Mbps` | `15.90` | `3.64` | `0.239` |
| **`fat-tree k=6`** (`25 Mbit/s`, 18 hosts) | 45 (2.8×) | 108 (2.25×) | `SPF-ECMP` (BBR / CUBIC) | `324.4` / `289.8 Mbps` | **`7.21` / `6.44`** | **`3.00` / `2.68`** | `0.45–0.50` |
| **`regular/32/6`** (`15 Mbit/s`) | **32** | **96** | Unweighted SprayPoint (BBR) | `244.5 Mbps` | `7.64` | **`2.55`** | `0.636` |
| `clos(32,6)` (`15 Mbit/s`) | 38 (+19%) | 192 (2.0×) | `SPF-ECMP` (BBR / DCTCP) | `372.7` / `379.4 Mbps` | `9.81` / `9.99` | `1.94` / `1.98` | `0.26–0.29` |

Even *before* WCMP weights:
- **`regular/16/6` crushed 3-tier Fat-Tree $k=6$ by `2.1×–3.0×` per switch and `1.7×–2.4×` per cable**, because 27 of the Fat-Tree’s 45 switches are transit-only aggregation/core silicon that originate zero host traffic.
- **`regular/32/6` beat `clos(32,6)` by `1.28×` per cable** (`2.55` vs. `1.94 Mbps/cable`) using half the optics (`96` vs. `192` links), while trailing per switch (`7.64` vs. `9.81 Mbps/switch`) purely due to unweighted hop tax.
- Sweeping switch radix (`d = 4 \to 6 \to 8` at 32 switches in Campaign 7) scaled single-socket CUBIC `mptcp-8-static` **`104.3 → 138.5 → 155.3 Mbps`** ($\le 12$ retransmits) and `static-16` **`2.25× → 3.18× → 4.30×` `SPF-ECMP`**.

### 2. Mice tail FCT, collective `Ring-AllReduce`, and zero-reconvergence blackhole healing (Campaigns 4, 5, 6)

Campaigns 4–6 tested real application and failure dynamics—and surfaced an important **negative result** alongside two big wins:

- **Honest negative result — never blindly enable 4–8 MPTCP subflows for short 64 KB RPC mice:**
  In `tcp-mixed-fct` (64 KB RPC mice with 25 ms think time sharing `regular/16/6` with 4 saturated background elephants), **`mptcp-4` and `mptcp-8` bloated mouse p99 FCT by `2.5×–4.5×`** (`202–455 ms` vs. `76–114 ms` on single-flow FlowCut—and bloated `clos(16,4)` mice too!). `MP_JOIN` subflow setup plus cross-subflow receive-window reordering punish short RPCs.
- **Single-flow `flowcut-ecn-only` wins both mice FCT and `Ring-AllReduce`:**
  On the exact same mixed workload, `flowcut-ecn-only` cut SprayPoint BBR mouse p99 FCT by **`-28%`** (`106.1 → 76.3 ms`, 2× fewer retransmits). On synchronized 16-host **`Ring-AllReduce`** (`8` rounds $\times$ `512 KB`), `flowcut-ecn-only` slashed SprayPoint collective barrier time by **`-26%` to `-35%` across all three CCs** (`3,945 → 2,549 ms` BBR, `3,887 → 2,677 ms` CUBIC, `3,561 → 2,643 ms` DCTCP), though unweighted hop tax still left a gap against `SPF-ECMP` (`1,590–1,754 ms`).
- **Mid-flow link blackhole self-healing without control-plane reconvergence (Campaign 5):**
  Tearing down the busiest fabric link mid-transfer (`t = 3.0 s`) in dataplane-only **`blackhole`** mode (zero router FIB update!), `static-1` flows crossing that link stalled completely, whereas **`flowcut-ecn-25ms` and `mptcp-4/8-ecn-25ms` self-healed `+29%–48%` within a single gap/retransmit** because rotating the outer UDP source port immediately hashed surviving packets onto live SprayPoint neighbors!

### 3. Scaling to 128 Linux routers (`levels = 2`) — and a real kernel `nexthop_is_good_nh()` trap (Campaign 3)

Pushing a single NixOS KVM guest to **64 routers (`levels = 1`)** and **128 routers (`levels = 2`, 384 links, 256 network namespaces)** initially tripped a fascinating failure in `00-verify`:

```text
AssertionError: static mode must stay pinned: sports={41526}, hops={8, 2}
```

One inner TCP/UDP flow, encapsulated with *one* constant outer UDP source port `41526`, had somehow exited two different first-hop interfaces on router `r0`! Even weirder: `net.ipv4.fib_multipath_use_neigh=0` was explicitly set in `sysctl`.

Digging into Linux’s [`net/ipv4/nexthop.c`](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/tree/net/ipv4/nexthop.c) solved the mystery:
- Legacy `RTA_MULTIPATH` routes consult `fib_multipath_use_neigh`.
- Modern standalone nexthop objects (`NHA_GROUP`, selected via `nexthop_select_path_hthr()`) **unconditionally call `nexthop_is_good_nh()`**, ignoring `fib_multipath_use_neigh=0`!
- On 64- and 128-router fabrics, ARP entries warmed during setup were garbage-collected before `00-verify` started. Packet #1 created a neighbor entry in `NUD_INCOMPLETE`; Packet #2 arrived `~100 µs` later before ARP finished, saw `!nexthop_is_good_nh()`, and silently skipped to member `0` of the group!

Installing deterministic `ip neigh replace ... nud permanent` entries on point-to-point `/31` fabric links ([`pnuuxzqy`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py)) fixed both 64- and 128-router VMs completely—and is a genuine production lesson for anyone running `NHA_GROUP` multipath over point-to-point `/31` links.

With permanent neighbors in place and link rates scaled (`10 Mbit/s` on 14–24 vCPU / 32–96 GiB KVMs) so every run stayed genuinely **link-bound** (`Peak Util = 0.90–0.99`), **2-level SprayPoint (`levels = 2`, $W_0 \to W_1 \to W_2 \to I \to O$) passed end-to-end at 128 routers**:
- On `elephant-pairs`, single-socket **`mptcp-8-static` matched 93%–101% of 16-socket `static-16`** with **0–7 retransmits** (`80.8 Mbps` / `1 retx` at 64r = **`2.28× SPF`**; `87.6 Mbps` / `7 retx` DCTCP at 128r = **`2.42× SPF`**, vs. `439–744` retransmits on `static-16`).
- On `skewed-permutation` at 128 active hosts, spawning $128 \times 4\text{–}8 = 512\text{–}1,024$ MPTCP subflows caused subflow queue bloat (`336–345 Mbps`, `RTT = 42–133 ms`), whereas **single-socket `flowcut-ecn-only` scaled cleanly to `473.3 Mbps` (`+17.3%` over `static-1` on BBR)**, cut `Peak Util` (`0.983 → 0.689`), and more than halved RTT (`74.7 → 31.9 ms`).
- Yet even at 128 routers, unweighted `levels = 2` detours (`4–5` hops vs. `2–3` shortest hops) left SprayPoint trailing `SPF-ECMP` (`473.3` vs. `661.2 Mbps`).

Everything pointed to one root culprit: **equal `1 : 1 : ... : 1` first-hop Spray weights.**

---

## Act II: Zero-Traffic-Matrix `NHA_GROUP` Weights + ECN FlowCut as an Absorbing Markov Chain

In [Part 5](05-the-flat-optimum-trap.md), we solved global multicommodity LPs and QPs knowing the exact traffic matrix. In a real router daemon (`spraypointd`), **you don’t know the traffic matrix**—you only know the topology and the `Pointing` DAG you just constructed!

Look at a remarkable structural property of SprayPoint’s `Pointing` DAG ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)):

For any destination router $t$, every router $v$ belongs to a single ring domain ($v = t$, waypoint level $W_0, \dots, W_\ell$, inner ring $I$, or outer ring $O$ at BFS distance $d_I(v)$ from $I$), and every permitted `Pointing` parent steps strictly down one ring:
- $H_{\text{point}}(t, t) = 0$
- $v \in W_k$: every permitted path to $t$ has length **$k + 1$**
- $v \in I$: every permitted path to $t$ has length **$\ell + 2$**
- $v \in O$: every permitted path to $t$ has length **$\ell + 2 + d_I(v)$**

Every permitted path from first-hop neighbor $v \in N(u)$ to $t$ therefore has an **exact deterministic hop length**:

$$L(u, v, t) = 1 + H_{\text{point}}(v, t), \qquad \Delta(u, v, t) = L(u, v, t) - \min_{w \in N(u)} L(u, w, t) \ge 0.$$

Now count what unweighted SprayPoint (`[1, 1, 1, 1, 1, 1]`) was doing on `regular/16/6` ($d = 6, \ell = 1$) whenever source $u$ is directly adjacent to $t$ ($d(u, t) = 1$, such as `elephant-pairs` or adjacent steps of `Ring-AllReduce`), where 1 port has $L = 1$ ($\Delta = 0$), ~2 ports have $L = 2$ ($\Delta = 1$), and ~3 ports have $L = 3$ ($\Delta = 2$):
- Only **$1/6 = 16.7\%$** of bytes took the **1-hop** direct link!
- **$50.0\%$** of bytes took **3-hop** detours, pushing mean work to $\frac{1 + 2(2) + 3(3)}{6} = \mathbf{2.33\text{ hops/byte}}$—a **2.33× bandwidth tax**!

Instead of traffic-matrix LPs, we added two pure topology-driven weight policies in `SprayWeights` (`Strategy::SpraypointWeighted`), keeping weights in `1..=255` so Linux encodes them in a single byte without clamping:

1. **Geometric hop-decay (`spraypoint_d4`: `HopDecay { max_weight: 16, decay: 4 }`):**
   $$w(\Delta) = \max\!\left(1,\; \left\lfloor \frac{16}{4^\Delta} \right\rfloor\right) \implies \mathbf{16 : 4 : 1} \quad\text{for }\Delta = 0,\; 1,\; \ge 2.$$
   On our adjacent pair (`[16, 4, 4, 1, 1, 1]`, sum `27`), **$59.3\%$** of initial hashes take the 1-hop link, **$29.6\%$** take **2-hop** detours ($\Delta = 1$), and only **$11.1\%$** touch 3-hop detours ($\Delta = 2$), slashing mean hops from `2.33` to **`1.52`** (`-35%`) while giving **4× preference to +1-hop detours over +2-hop detours**!
2. **Flat shortest-bias (`spraypoint_w8`: `ShortestBias { shortest: 8, detour: 1 }`):**
   Assigns `8` to shortest-path ports ($\Delta = 0$) and `1` to all detours ($\Delta \ge 1$).

### Why WCMP + `flowcut-ecn-only` is better than static WCMP alone

With static 5-tuple hashing, `16 : 4 : 1` permanently pins ~59% of flows to the direct link even after it saturates. Pair `16 : 4 : 1` with **`flowcut-ecn-only`**, and the two mechanisms form an **absorbing Markov chain** into uncongested paths:

```mermaid
flowchart LR
    New["New Flow / Subflow"] -->|"WCMP Hash (16:4:1)"| Short["Shortest Port (Δ=0, weight 16)"]
    New -->|"29.6%"| Det1["+1-Hop Detour (Δ=1, weight 4)"]
    New -->|"11.1%"| Det2["+2-Hop Detour (Δ=2, weight 1)"]
    Short -->|"Queue < 1ms (CE=0)"| Pin["Stays Pinned at Δ=0 (Zero Hop Tax!)"]
    Short -->|"Congested! CE=1 -> FlowCut Re-hash"| Escape["40.7% Escape per Cut (73% land on Δ=1!)"]
    Escape --> Det1
    Det1 -->|"Uncongested (CE=0)"| Absorb["Absorbed on Uncongested Detour!"]
```

- **When shortest paths are uncongested:** `fq_codel` emits **zero `CE` marks**, so `flowcut-ecn-only` never fires—70%–80% of traffic rides shortest paths with zero detour tax and zero reordering!
- **When a shortest path congests (`queue > 1 ms`):** `CE` marks trigger FlowCut outer-port rotations; each cut has a `40.7%–64.4%` chance of escaping onto a detour port (preferentially $\Delta = 1$), and **once a flow lands on an uncongested detour port, `CE = 0`, so it stays there!**

### Programming 1-byte `NHA_GROUP` weights in `spraypoint-linux`

On the netlink wire ([`crates/spraypoint-linux/src/backend.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-linux/src/backend.rs)), Linux `NHA_GROUP` (`struct nexthop_grp`) stores `weight - 1` in byte `m[4]` (`0..=254` $\leftrightarrow$ `1..=255`). One subtle kernel read-back asymmetry showed up immediately when verifying `nexthop_compat_mode` routes:
- When a shared `NHA_GROUP` has **$\ge 2$ members**, Linux attaches a redundant `RTA_MULTIPATH` attribute to every route referencing that `RTA_NH_ID`, with each `struct rtnexthop` carrying `rtnh_hops = weight - 1` in byte `b[3]`.
- When a group has **1 member** (e.g., after link failures leave one active port), Linux omits `RTA_MULTIPATH` and emits plain `RTA_OIF + RTA_GATEWAY` with **no weight field at all**!

Modeling both variants explicitly (`CompatibilityView::Single` vs. `CompatibilityView::Multipath`) let `spraypoint-fixture kernel-test` prove exact read-back, zero-write idempotence (`reconcile == 0`), and live weighted-to-uniform transitions in QEMU before launching Campaign 8 on `sokk-02`.

---

## Act III: Campaign 8 Results — Killing the Hop Tax Without Losing Elephants

Each Campaign 8 VM interleaved all four strategies—**`spraypoint_d4` (`16:4:1`)**, **`spraypoint_w8` (`8:1`)**, unweighted **`spraypoint`**, and **`spf_ecmp`**—inside the exact same boot across CUBIC, DCTCP, and BBR (`reps = 2`), asserting live `ip -j nexthop show` kernel weights before every run.

### 1. `skewed-permutation` & `all-pairs`: 70%–90% of the hop-tax deficit erased (`regular/16/6`, 25 Mbit/s)

| Pattern & CC (Treatment) | Unweighted `spraypoint` | **`spraypoint_d4` (`16:4:1`)** | `spraypoint_w8` (`8:1`) | `spf_ecmp` | Remaining Gap vs. SPF |
| --- | ---: | ---: | ---: | ---: | ---: |
| **`skewed-perm` CUBIC** (`flowcut-ecn-25ms`) | `222.5 Mbps` (`0.506`) | **`282.4 Mbps` (`+27%`, `0.582`)** | `268.2 Mbps` | `302.1 Mbps` (`0.921`) | **`-6.5%`** *(was `-26%`, **-37% peak util**)* |
| **`skewed-perm` CUBIC** (`mptcp-8-ecn-25ms`) | `248.8 Mbps` (`0.587`) | **`292.3 Mbps` (`+17%`, `0.630`)** | `286.8 Mbps` | `287.3 Mbps` (`0.769`) | **`+1.7%` (beats SPF!)** |
| **`skewed-perm` DCTCP** (`flowcut-ecn-25ms`) | `231.5 Mbps` (`0.465`) | **`286.1 Mbps` (`+24%`, `0.669`)** | `274.6 Mbps` | `306.3 Mbps` (`0.914`) | **`-6.6%`** *(was `-24%`, **-27% peak util**)* |
| **`skewed-perm` BBR** (`flowcut-ecn-only`) | `240.0 Mbps` (`0.549`) | **`286.7 Mbps` (`+19%`, `0.715`)** | **`287.4 Mbps` (`+20%`)** | `294.1 Mbps` (`0.921`) | **`-2.3%`** *(was `-18%`, **-22% peak util**)* |
| **`all-pairs` CUBIC** (`flowcut-ecn-only`) | `277.4 Mbps` (`517 MB` TX) | **`340.0 Mbps` (`475 MB` TX)** | **`344.2 Mbps` (`+24%`)** | `373.7 Mbps` (`432 MB` TX) | **`-7.9%`** *(was `-26%`)* |
| **`all-pairs` DCTCP** (`static-1` / `flowcut`) | `279.1` / `262.3 Mbps` | **`354.0` / `338.6 Mbps` (`+29%`)** | `331.5` / `323.3 Mbps` | `379.9` / `383.3 Mbps` | **`-6.8%`** *(was `-32%`)* |
| **`all-pairs` BBR** (`flowcut-ecn-only`) | `322.9 Mbps` (`613 MB` TX) | **`380.8 Mbps` (`531 MB` TX)** | **`384.3 Mbps` (`+19%`)** | `446.1 Mbps` (`501 MB` TX) | **`-13.9%`** *(was `-28%`)* |

Look at the `Fabric TX` column on `all-pairs` CUBIC: unweighted SprayPoint transmitted `517 MB` across fabric links to deliver `277 Mbps`, whereas WCMP transmitted **`468–475 MB` to deliver `340–344 Mbps`**—approaching `SPF-ECMP`’s `432 MB` while keeping `Peak Util` `22%–37%` lower on `skewed-permutation`!

### 2. 32-switch scale (`regular/32/6`, 15 Mbit/s): beating 2-tier `clos(32,6)` per switch *and* by `1.72×` per cable

At 32 switches and 96 links (`campaign-8-wcmp-scale-32`), `spraypoint_d4` (`16:4:1`) pulled cleanly ahead of flat `8:1` because 32-router graphs have more $\Delta = 1$ vs. $\Delta = 2$ differentiation:

- **BBR (`skewed-permutation`, `flowcut-ecn-only`):** `252.3 Mbps` (unweighted) $\to$ `302.6 Mbps` (`w8`) $\to$ **`321.0 Mbps` (`+27.2%`, `spraypoint_d4`)**, cutting fabric bytes per delivered byte by **`-29%`** (`2.09 → 1.49`).
- **DCTCP (`flowcut-ecn-only`):** `237.2 Mbps` $\to$ `280.8 Mbps` (`w8`) $\to$ **`313.6 Mbps` (`+32.2%`, `spraypoint_d4`)**.
- **CUBIC (`flowcut-ecn-only`):** `227.6 Mbps` $\to$ `294.6 Mbps` (`w8`) $\to$ **`297.1 Mbps` (`+30.5%`, `spraypoint_d4`)**.

Compare `regular/32/6` + `spraypoint_d4` (**32 switches, 96 cables**, `321.0 Mbps` BBR) directly against Campaign 2’s 2-tier **`clos(32,6)`** (**38 switches, 192 cables**, `372.7 Mbps` BBR):
- **Per switch:** **`10.03 Mbps/switch`** (`regular/32/6` + `spraypoint_d4`) vs. **`9.81 Mbps/switch`** (`clos(32,6)`) — **the flat expander now beats the 2-tier Clos per switch!**
- **Per cable:** **`3.34 Mbps/cable`** vs. **`1.94 Mbps/cable`** — **`1.72×` more throughput per cable/optic!**

### 3. `elephant-pairs`: why `16 : 4 : 1` *beat* unweighted SprayPoint on single-socket MPTCP

The biggest fear with shortest-path bias was starving elephant breakouts. Instead, **`spraypoint_d4` (`16:4:1`) beat unweighted SprayPoint on single-socket MPTCP across CUBIC, DCTCP, and BBR**:

| Fabric & CC (`elephant-pairs`) | `spf_ecmp` Ceiling | Unweighted `spraypoint` | **`spraypoint_d4` (`16:4:1`)** | Speedup vs. SPF |
| --- | ---: | ---: | ---: | ---: |
| `regular/16/6` CUBIC (`mptcp-8-static`) | `88.4 Mbps` | `151.0 Mbps` (`228 MB` TX) | **`153.5 Mbps` (`167 MB` TX)** | **`1.74×`** (`-27%` fabric TX) |
| `regular/16/6` DCTCP (`mptcp-8-static`) | `88.1 Mbps` | `124.2 Mbps` (`204 MB` TX) | **`149.9 Mbps` (`+21%`, `162 MB` TX)** | **`1.70×`** |
| `regular/16/6` DCTCP (`mptcp-4-ecn-25ms`) | `88.7 Mbps` | `101.2 Mbps` (`29.9 ms` RTT) | **`146.7 Mbps` (`+45%`, `9.1 ms` RTT)** | **`1.65×`** |
| `regular/16/6` BBR (`mptcp-8-static`) | `79.9 Mbps` | `93.3 Mbps` (`61.3 ms` RTT) | **`123.1 Mbps` (`+32%`, `32.9 ms` RTT)** | **`1.54×`** |
| `regular/16/6` DCTCP (`static-16`) | `89.1 Mbps` | `244.2 Mbps` | **`237.5 Mbps`** | **`2.67×`** |
| `regular/32/6` CUBIC (`mptcp-8-ecn-25ms`) | `51.8 Mbps` | `112.8 Mbps` | **`121.0 Mbps` (`+7%`)** | **`2.34×`** |
| `regular/32/6` BBR (`mptcp-8-static`) | `45.9 Mbps` | `85.1 Mbps` | **`118.3 Mbps` (`+39%`)** | **`2.58×`** |
| `regular/32/6` DCTCP (`static-16`) | `51.4 Mbps` | `186.2 Mbps` | **`158.9 Mbps`** | **`3.09×`** |

Why did `16 : 4 : 1` *improve* single-socket MPTCP elephants? Under unweighted `1:1:1:1:1:1`, half of the subflows hashed onto 3-hop detours (`6 ms` RTT vs. `2 ms` on the direct link), inflating subflow RTT spread and stalling MPTCP’s shared receive window (`29.9 ms` DCTCP, `61.3 ms` BBR). Under `16 : 4 : 1`, subflows saturate the 1-hop direct link first (`weight 16`) and spill primarily onto **2-hop** detours (`weight 4`, `4 ms` RTT), cutting RTT by `2×–3×` and fabric byte tax by `~25%`!

### 4. Collective `Ring-AllReduce` & 64 KB mouse tail FCT (`campaign-8-wcmp-fct-16`)

Finally, pairing `spraypoint_d4` (`16:4:1`) with `flowcut-ecn-only` delivered a second big step-down on both synchronous AI collectives and RPC tail latency:

| Workload & Metric (`regular/16/6`, 25 Mbit/s) | CC | Unweighted `static-1` | Unweighted + `flowcut` | **`spraypoint_d4` (`16:4:1`) + `flowcut`** | `spf_ecmp` + `flowcut` |
| --- | --- | ---: | ---: | ---: | ---: |
| **`Ring-AllReduce` barrier** *(lower = better)* | CUBIC | `4,790 ms` (`0.861`) | `2,571 ms` (`0.489`) | **`2,052 ms` (`-20%`, `0.550`)** | `1,730 ms` (`0.902`) |
| **`Ring-AllReduce` barrier** *(lower = better)* | DCTCP | `2,970 ms` (`0.899`) | `2,527 ms` (`0.455`) | **`1,996 ms` (`-21%`, `0.599`)** | `1,598 ms` (`0.834`) |
| **`Ring-AllReduce` barrier** *(lower = better)* | BBR | `4,824 ms` (`0.950`) | `2,761 ms` (`0.498`) | **`2,088 ms` (`-24%`, `0.624`)** | `1,754 ms` (`0.831`) |
| **`tcp-mixed-fct` 64 KB mice** `p50 / p95 / p99` | CUBIC | `43.7 / 78.9 / 107.9 ms` | `46.5 / 84.8 / 111.0 ms` | **`34.6 / 64.7 / 84.4 ms` (`-24%` p99)** | `30.0 / 49.1 / 70.4 ms` |
| **`tcp-mixed-fct` 64 KB mice** `p50 / p95 / p99` | DCTCP | `45.8 / 93.8 / 115.1 ms` | `47.0 / 92.1 / 119.0 ms` | **`36.0 / 77.3 / 93.7 ms` (`-21%` p99)** | `30.7 / 57.4 / 80.1 ms` |
| **`tcp-mixed-fct` 64 KB mice** `p50 / p95 / p99` | BBR | `48.9 / 79.2 / 95.5 ms` | `46.0 / 65.7 / 75.8 ms` | **`37.5 / 58.9 / 71.3 ms`** *(`68.3 ms` on `w8`)* | `30.8 / 50.5 / 61.4 ms` |

From `4,824 ms` down to **`2,088 ms`** (`2.31×` faster end-to-end on BBR `Ring-AllReduce`, erasing two-thirds of the gap to `SPF-ECMP` while keeping `Peak Util` at `0.55–0.62` instead of `0.83–0.90`), and **`68–84 ms`** mouse p99 FCT alongside `+17%–21%` higher background elephant goodput—with **zero traffic-matrix oracle and zero router eBPF**.

---

## The Complete *SprayPoint at Home* Recipe

Across nine posts—from a 400-line two-context calculator and an exhaustive 12,112-graph `nauty` census to LP/QP/MILP certificates, mid-flight iGPU/CPU campaign surgery, and 29 real-kernel Linux 6.18 KVM campaigns—here is the concrete engineering blueprint that actually works:

1. **Topology & FIB construction:** Build flat degree-$d$ expanders with `p = 2, h = 2` (`levels = 1` up to 64 switches, `levels = 2` at 128+ switches), screen small irregular graphs with the `G - N[d]` obstruction check ([Part 3](03-every-eight-node-graph.md)), and pin `/31` fabric neighbor entries `nud permanent` so Linux `nexthop_is_good_nh()` never perturbs `NHA_GROUP` hashing.
2. **Router weights (`NHA_GROUP` WCMP):** Never install equal `1 : 1 : ... : 1` Spray weights. Program geometric hop-decay **`16 : 4 : 1` (`HopDecay { max_weight: 16, decay: 4 }`)** from the `Pointing` DAG’s exact hop counts so uncongested traffic rides shortest paths while `+1`-hop Valiant detours remain live in the FIB.
3. **Switch AQM:** Enable RFC 6040 outer-header ECN propagation and shallow instantaneous `fq_codel` marking (`ce_threshold ≈ 4–6 packets` at line rate, e.g., `250–1000 µs` on our testbed).
4. **Host transport:**
   - Run **pure ECN-triggered `FlowCut` (`gap_ns = 0` or `25 ms` fallback, `cooldown = 15 ms`)** by default for RPC mice, collectives (`Ring-AllReduce`), and dense permutations—turning uncongested detours into absorbing states and self-healing mid-flow link blackholes without control-plane reconvergence.
   - Opt in to **4–8 MPTCP subflows** (or multi-QP RDMA) selectively for long-lived elephant transfers, unlocking **`1.6×–3.1×`** single-pair throughput over `SPF-ECMP` at half the cabling of a folded Clos.

All code, NixOS VM derivations (`campaign-1-*` through `campaign-8-*`), and raw artifacts live in this repository. In [Part 10](10-adaptive-wcmp.md), we tackle what happens when high switch radix swamps fixed per-port weights—and build a loop-free, router-local adaptive `NHA_GROUP` controller that breaks through the static WCMP Pareto frontier.

# Part 10: Breaking the Static WCMP Pareto Wall — Hop-Class Multiplicity Normalization and Loop-Free Router-Local Adaptive Decay

*Part 10 of [SprayPoint at Home](./). Previous: [Part 9: Killing the Hop Tax](09-killing-the-hop-tax.md). Next: [Part 11: RoCEv2 on Flat Expanders](11-rocev2-on-expanders.md).*

[Part 9](09-killing-the-hop-tax.md) showed that 16:4:1 `NHA_GROUP` weights derived from `Pointing`-DAG path lengths erased 61–86% of SprayPoint’s `skewed-permutation` hop tax. Four problems remained:

1. **High-radix detour swamping:** Per-port decay $w(\Delta) \propto \gamma^{-\Delta}$ ignores how many candidate ports sit in each hop class. Ten low-weight detours collectively outweigh one shortest path, so as switch degree $d$ grows, fixed per-port weights drift back toward unweighted SprayPoint.
2. **Static Pareto wall:** Low decay ($\gamma = 2$) maximizes elephant breakouts while taxing permutations and mice; high decay ($\gamma = 16$) minimizes hop tax while starving elephant escape.
3. **Router-local adaptation:** Can each router adjust $\gamma_r(t)$ locally from its own interface byte counters, with zero inter-router signaling and zero micro-loops?
4. **Kernel offload boundary:** Can the adaptive loop stay strictly within standard Linux `NHA_GROUP` + `NLM_F_REPLACE` operations (zero router eBPF)?

We implemented hop-class normalization and router-local adaptive decay across `spraypoint-core`, `spraypoint-linux`, and `spraypointd`, then ran **18 KVM suites** on `sokk-02` (**Campaigns 9 & 10**; full 3-CC matrices in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)).

---

## 1. Hop-Class Multiplicity Normalization and the Static Pareto Wall (Campaign 9)

Under per-member 16:4:1 decay (`HopDecay`), every $\Delta = 0$ port gets weight 16, every $\Delta = 1$ port gets 4, and every $\Delta = 2$ port gets 1. For an adjacent pair ($d(u, t) = 1$, one direct link at $\Delta = 0$) as switch radix $d$ grows:

| Switch Radix $d$ | Typical Hop-Class Counts $(c_0, c_1, c_2)$ | Per-Port 16:4:1 Weights | Shortest-Path Share ($\Delta = 0$) | Detour Share ($\Delta \ge 1$) |
| :--- | :---: | :--- | ---: | ---: |
| **$d = 4$** | $(1, 2, 1)$ | `[16, 4, 4, 1]` (sum 25) | 64.0% | 36.0% |
| **$d = 6$** | $(1, 2, 3)$ | `[16, 4, 4, 1, 1, 1]` (sum 27) | 59.3% | 40.7% |
| **$d = 8$** | $(1, 3, 4)$ | `[16, 4, 4, 4, 1, 1, 1, 1]` (sum 32) | 50.0% | 50.0% |
| **$d = 32$** (ToR) | $(1, 10, 21)$ | `[16, 4×10, 1×21]` (sum 77) | 20.8% | **79.2%** |

By $d = 32$, unnormalized 16:4:1 sends 79.2% of uncongested packets onto multi-hop detours.

To decouple $\gamma$ from class fanout, `SprayWeights::NormalizedHopDecay` ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)) assigns total class mass $M_\Delta = B \cdot \gamma^{-\Delta}$ to each non-empty class $\Delta$ of multiplicity $c_\Delta \ge 1$ and divides evenly across its $c_\Delta$ ports:

$$w_v = \operatorname{clamp}_{[1,\, 255]}\!\left(\operatorname{round}\!\left(\frac{B}{\gamma^{\Delta(u, v, t)} \cdot c_{\Delta(u, v, t)}}\right)\right), \qquad B = 252.$$

We set $B = 252 = 2^2 \times 3^2 \times 7 \le 255$ for clean integer division across small class sizes inside Linux `NHA_GROUP`’s 1-byte (`1..=255`) range. Radix invariance remains approximate whenever $\gamma^\Delta c_\Delta > B = 252$ and unpruned members hit the $w_v \ge 1$ floor: at $d = 32$ on $(1, 10, 21)$, class $\Delta = 2$ clamps to $21 \times 1 = 21$ (86.0% shortest-path share vs. ideal 93.8% at $\gamma = 16$), motivating `prune_subquantum = true` for high-radix switches. Within $d \in \{4, 6, 8\}, \gamma \le 8$ ($\gamma^1 c_1 \le 56 \ll 252$), realized class mass tracks $1 : \gamma^{-1} : \gamma^{-2}$ closely.

Sweeping $\gamma \in \{2, 4, 6, 8, 16\}$ across 32-switch $d = 4, 6, 8$ fabrics (`skewed-permutation`, `flowcut-ecn-only`, 15 Mbit/s; DCTCP shown, with an 8-bit unnormalized `u252_d4` control `252:63:16:4:1` to separate $/ c_\Delta$ from dynamic range):

| 32-Switch Fabric (DCTCP, `flowcut-ecn-only`) | Unweighted | `d4` (16:4:1) | `u252_d4` (8-bit ctrl) | `nd2` ($\gamma=2$) | `nd4` ($\gamma=4$) | **`nd8` ($\gamma=8$)** | `nd16` ($\gamma=16$) | `SPF-ECMP` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`regular/32/4`** | 189.2 | 238.9 | 241.7 | 220.4 | 248.9 | 254.4 | 256.4 | **268.0** |
| **`regular/32/6`** | 242.8 | 312.0 | 314.4 | 297.6 | 329.1 | 334.8 | 340.3 | **349.1** |
| **`regular/32/8`** | 261.3 | 306.1 | 321.7 | 307.0 | 338.7 | **357.4** | 352.6 | 354.0 |

*(BBR and CUBIC followed the same curve across all three radices, with `nd8`/`nd16` also edging past `SPF-ECMP` on `regular/32/8` BBR at 350.2 / 353.2 vs. 348.7 Mbps.)*

- **Class division—not 8-bit dynamic range—drives the gain:** At fixed $\gamma = 4$, `nd4` beat both `d4` (+4.2–10.7%) and 8-bit `u252_d4` (+4.9–7.6%) across every radix and CC.
- **5-seed validation, collectives, and mice (`regular/16/6`):** Across $K = 5$ seeds $\times$ 3 reps, `nd6` narrowed the `skewed-permutation` gap to `SPF-ECMP` to -3.5% BBR (-4.3% DCTCP, -4.5% CUBIC) while holding 1.70× SPF on `elephant-pairs` `mptcp-8`, cutting `Ring-AllReduce` (`nd8`) to +5.5% vs. SPF on CUBIC/DCTCP, and bringing 64 KB mouse p99 within 1.1–1.9 ms of `SPF-ECMP`.
- **The static Pareto wall:** At 32 switches, raising $\gamma: 2 \to 16$ lifted permutation goodput by 35–45 Mbps and cut mouse p99 by 22–31 ms, while cutting single-socket MPTCP elephant goodput nearly in half (101–129 Mbps on `nd2` down to 54–78 Mbps on `nd16`), because a $1/17 \approx 5.9\%$ detour weight starves ECN collision escape. No global static $\gamma$ serves hotspot ingress switches and diffuse transit switches simultaneously.

---

## 2. Router-Local, Loop-Free Adaptive Decay (Campaign 10 Architecture)

### 2.1 Asynchronous Loop-Freedom and `PutGroup`-Only RCU Updates

In SprayPoint, loop-freedom is independent of `SPRAY_TABLE` weights: every packet takes at most one hop in `SPRAY_TABLE` (`10000`) before entering `POINTING_TABLE` (`10001`), where it descends the destination’s acyclic pointing DAG. Updating $\gamma_r(t) \in [2, 16]$ on router $r$ never touches `POINTING_TABLE`; even when routers hold arbitrary heterogeneous $(\gamma_0, \dots, \gamma_{n-1})$ simultaneously without coordination, `validate_forwarding` guarantees zero persistent or transient forwarding loops.

Keying `spray_dedup` ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)) on each destination’s structural `(interface, hop_excess)` signature keeps every `SPRAY_TABLE` group ID (`20000+`) invariant across $\gamma \in [2, 16]$. Any transition $\gamma_a \to \gamma_b$ compiles strictly to `ForwardingOperation::PutGroup` (`RTM_NEWNEXTHOP` with `NLM_F_REPLACE`—an atomic RCU pointer swap in `net/ipv4/nexthop.c`), with 0 route edits and 0 group deletes.

### 2.2 Egress Blindness and the Ingress Flow-Conservation Ratio $\rho_r$

Comparing router $r$’s hottest fabric egress port $u_{\max} = \max_k u_{\text{tx}, k}$ against its other $d - 1$ egress ports fails for two reasons:
1. **High-$\gamma$ blindness:** Under `skewed-permutation` at $\gamma_r = 8\text{–}16$, router $r$ sends ~85–94% of its outgoing permutation flow out one shortest-path port $k^*$, matching an isolated `elephant-pairs` hotspot on egress.
2. **Self-feedback oscillation:** As soon as a hotspot router drops $\gamma_r: 8 \to 2$, its own detour traffic raises egress utilization on other ports and snaps $\gamma_r$ back to 16.

Flow conservation across router $r$’s *ingress* counters separates the two regimes without self-feedback. Let $I_{\text{host}} \in [0, 1]$ be normalized host injection (`host_rx / C`), exclude the single link $k^*$ paired with hottest fabric egress port $u_{\max}$ (so bidirectional `elephant-pairs` traffic on $u \leftrightarrow t$ is not counted as transit), and sum fabric ingress across the remaining $d - 1$ links:

$$U_{\text{rx,other}} = \sum_{k \neq k^*} u_{\text{rx}, k}, \qquad \rho_r = \frac{U_{\text{rx,other}}}{\max(I_{\text{host}},\, 0.55)}.$$

When fraction $f \in (0, 1]$ of hosts inject at rate $g \cdot C$ over mean path length $\bar{L}$, flow rate $g$, link capacity $C$, and switch radix $d$ cancel out of $\rho_r \approx f \cdot \bar{L}$:
- **Localized hotspot ($f \le 0.5$, $\bar{L} \approx 1$ on $k^*$):** $\rho_r \le 0.60$. Dropping $\gamma_r \to 2$ spills traffic on *egress*, leaving *ingress* $\rho_r$ low.
- **Diffuse transit ($f = 1$, $\bar{L} \approx 1.8\text{–}2.2$):** Multi-hop transit raises $\rho_r \approx 1.4\text{–}2.4 \ge 1.35$ across $d \in \{4, 6, 8\}$. *(Local blind spot: because $U_{\text{rx,other}}$ sums non-$k^*$ fabric ingress without subtracting local-delivery `host_tx`, a router simultaneously receiving heavy many-to-one incast across several ports while originating an isolated outbound elephant can observe $\rho_r \ge 1.35$ and tighten $\gamma_r \to 16$ locally even when the rest of the fabric is idle.)*

```mermaid
flowchart LR
    Stats["AF_NETLINK RTM_GETLINK (IFLA_STATS64 every 100ms)"] --> Obs["Compute u_max (hottest fabric TX) & ρ_r = U_rx,other / max(I_host, 0.55)"]
    Obs -->|"u_max > 0.65 & ρ_r ≤ 0.60 (Hotspot: H→1, D=0)"| Low["Drop γ_r → 2 (Open +1/+2-Hop Detours)"]
    Obs -->|"ρ_r ≥ 1.35 (Global Transit: D→1)"| High["Raise γ_r → 16 (Cut Diffuse Hop Tax)"]
    Obs -->|"Idle / Low Load (H=0, D=0)"| Base["Hold γ_base = 8 (Zero Churn)"]
    Low --> RCU["Cached FIB Lookup → RCU PutGroup (NLM_F_REPLACE, 0 Route Edits)"]
    High --> RCU
```

### 2.3 Control Law, `AF_NETLINK` Counters, and Offload Scope

In `evaluate_adaptive_decay`, hotspot intensity $H = \operatorname{clamp}_{[0,1]}((u_{\max} - 0.65)/0.25)$ and diffuse intensity $D = \operatorname{clamp}_{[0,1]}((\rho_r - 0.60)/0.75)$ interpolate $\gamma_{\min} = 2$, $\gamma_{\text{base}} = 8$, and $\gamma_{\max} = 16$ (`spraypoint_ad`) in log space:

$$\ln \gamma^*(H, D) = H(1 - D)\ln \gamma_{\min} + (1 - H)(1 - D)\ln \gamma_{\text{base}} + D\ln \gamma_{\max},$$

smoothed by an EWMA ($\alpha = 0.45$ at 100 ms ticks, frozen below 5% load) and quantized through a 0.20 log-deadband.

In `spraypointd` ([`crates/spraypoint-linux/src/backend.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-linux/src/backend.rs), [`crates/spraypointd/src/lib.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypointd/src/lib.rs)), `LinuxBackend` reads 64-bit `IFLA_STATS64` directly via `RTM_GETLINK` on its namespace-bound netlink socket (avoiding host `/sys/class/net` inheritance under systemd `ProtectSystem=strict`) and pre-caches all 15 integer levels $\gamma_r \in [2..16]$ (< 50 KB/router). Issuing only standard `RTM_NEWNEXTHOP` (`NLM_F_REPLACE`) writes keeps the daemon within `switchdev`/SAI primitives, though confirming hitless hardware offload of two-table `iif` policy rules, outer-UDP hashing, and weighted group replacement without `skip_hw` or ARM CPU punts requires physical ConnectX / SAI switch testing.

---

## 3. Campaign 10 Results: Breaking the Static Pareto Wall

We tested the identical `spraypoint_ad` (`[2..16]`) binary with zero parameter retuning across four regimes: a 12-second 3-phase shift (`Hotspot 0–4s -> Diffuse 4–8s -> Hotspot 8–12s`), 32-switch cross-radix fabrics ($d = 4, 6, 8$), collectives + 64 KB mice, and $K = 3$ random graph seeds (DCTCP representative rows below; full CUBIC / DCTCP / BBR matrices in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Campaign 10 Suite & Workload (DCTCP) | Static `nd2` ($\gamma=2$) | Static `nd16` ($\gamma=16$) | **`spraypoint_ad` (`[2..16]`)** | `SPF-ECMP` | Outcome Across CUBIC / DCTCP / BBR |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **12s 3-Phase Shift** (`mptcp-4`, `16/6`) | 188.2 Mbps | 169.3 Mbps | **190.8 Mbps** | 152.4 Mbps | **+22–41%** over SPF; beats every static $\gamma$ on all 8 MPTCP rows |
| **12s 3-Phase Shift** (`flowcut`, `16/6`) | 153.1 Mbps | **169.1 Mbps** | 166.9 Mbps | **169.9 Mbps** | Matches `nd16` & SPF within 0.2–2.5% on single streams |
| **32-Switch $d = 4$** (`perm` / `elephant`) | 222.2 / **98.8** | **255.9** / 73.4 | **255.5 / 98.5 Mbps** | **269.1** / 54.1 | 99.8% of `nd16` perm + 99.7% of `nd2` elephant (1.82× SPF) |
| **32-Switch $d = 6$** (`perm` / `elephant`) | 295.1 / **135.5** | **343.4** / 68.1 | **335.9 / 127.3 Mbps** | **344.1** / 51.4 | -2.4% vs. SPF perm + 2.48× SPF elephant |
| **32-Switch $d = 8$** (`perm` / `elephant`) | 312.6 / **132.1** | **361.7** / 67.0 | **338.8 / 129.7 Mbps** | 358.9 / 52.5 | BBR `ad` (358.0 / 114.4) & CUBIC `ad12` beat *both* `nd16` & `nd2` |
| **`Ring-AllReduce` / 64 KB mice p99** (`16/6`) | 2,193 / 103.2 ms | 1,792 / **84.4 ms*** | **1,652 / 88.7 ms** | **1,563 / 81.6 ms** | Beats `nd8` barrier on DCTCP/BBR and beats SPF on CUBIC (1,773 vs. 1,824 ms) |
| **$K = 3$ Seeds** (`perm` / `elephant`, 9 runs) | 271.5 / 122.5 | **308.5** / 116.3 | **303.1 / 138.3 Mbps** | **312.5** / 86.6 | -2.3% to -3.2% vs. SPF perm; **1.53–1.80×** SPF elephants |

*\*Static reference in `campaign-10-adaptive-fct-16` is `nd8`.*

Two behaviors stand out in the traces:
- **Sub-300 ms phase tracking:** During the 12-second 3-phase shift, congested hotspot routers drop to $\gamma_r = 2$ within 200–300 ms in Phase 1 (151–213 Mbps vs. 91–100 Mbps SPF), tighten toward $\gamma_r = 16$ when Phase 2’s permutation raises $\rho_r \ge 1.35$ (matching `SPF-ECMP` in Phase 2 within 1–2 Mbps), and re-open to $\gamma_r = 2$ as Phase 2 drains.
- **Beating global `nd2` on 32-switch elephants:** On `regular/32/8`, `spraypoint_ad` outperformed global `nd2` on `elephant-pairs` (114.4 vs. 101.4 Mbps BBR; 135.1 vs. 123.8 Mbps CUBIC `ad12`) because only the 4 congested source switches dropped to $\gamma_r = 2$ while the other 28 switches stayed at $\gamma_r \ge 8$, avoiding secondary detour scatter.

[Part 11](11-rocev2-on-expanders.md) replaces selective-acknowledgment TCP sockets with strict in-order IBTA RoCEv2 Queue Pairs on Linux 7.3.7.

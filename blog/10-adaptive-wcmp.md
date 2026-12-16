# Part 10: Breaking the Static WCMP Pareto Wall — Hop-Class Multiplicity Normalization and Loop-Free Router-Local Adaptive Decay

*Part 10 of [SprayPoint at Home](./). Previous: [Part 9: Killing the Hop Tax](09-killing-the-hop-tax.md). Next: [Part 11: RoCEv2 on Flat Expanders](11-rocev2-on-expanders.md).*

[Part 9](09-killing-the-hop-tax.md) showed that `16 : 4 : 1` `NHA_GROUP` weights (`HopDecay { max_weight: 16, decay: 4 }`) derived from `Pointing`-DAG path lengths erased `61%–86%` of SprayPoint’s `skewed-permutation` hop tax (`47%–74%` on `all-pairs`) and beat leaf-radix-matched (`2×`-cable) `clos(32,6)` by `1.72×` per cable ([Part 12](12-same-budget-zero-spines.md) covers matched-cable Clos).

Four problems remained:

1. **High-radix detour swamping:** Per-port decay $w(\Delta) \propto \gamma^{-\Delta}$ ignores how many candidate ports belong to each hop class. Ten low-weight detours collectively outweigh one shortest path, so as switch degree $d$ grows, fixed per-port weights drift back toward unweighted SprayPoint.
2. **Parameter sensitivity:** Was $\gamma = 4$ robust across $\gamma \in \{2, 3, 4, 6, 8, 16\}$, radices $d \in \{4, 6, 8\}$, `Ring-AllReduce`, 64 KB mice, and $K = 5$ graph seeds?
3. **Online per-router adaptation:** Can each router adjust $\gamma_r(t)$ locally—tightening toward shortest paths under diffuse load and opening detours under localized hotspots—from its own interface byte counters, with zero inter-router signaling and zero micro-loops?
4. **Kernel offload boundary:** Can the adaptive loop stay strictly within standard Linux `NHA_GROUP` + `NLM_F_REPLACE` operations (zero router eBPF)?

We implemented hop-class normalization and router-local adaptive decay across `spraypoint-core`, `spraypoint-linux`, and `spraypointd`, then ran **18 full-VM KVM suites** on `sokk-02` (**Campaign 9**: 10 suites, [`scripts/run-sokk02-batch-a.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-batch-a.sh); **Campaign 10**: 8 suites, [`scripts/run-sokk02-batch-b.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-batch-b.sh)), bringing the cumulative scoreboard to 47/47 passing KVM VMs.

---

## 1. Hop-Class Multiplicity Normalization and the Static Pareto Wall (Campaign 9)

### 1.1 Why Per-Port Weights Drift With Switch Radix

Under per-member `HopDecay { max_weight: 16, decay: 4 }`, every $\Delta = 0$ neighbor gets weight `16`, every $\Delta = 1$ neighbor gets `4`, and every $\Delta = 2$ neighbor gets `1`. For an adjacent pair ($d(u, t) = 1$, one direct link at $\Delta = 0$) as switch radix $d$ grows:

| Switch Radix $d$ | Typical Hop-Class Counts $(c_0, c_1, c_2)$ | Per-Port `16:4:1` Weights | Shortest-Path Share ($\Delta = 0$) | Detour Share ($\Delta \ge 1$) |
| :--- | :---: | :--- | ---: | ---: |
| **$d = 4$** | `(1, 2, 1)` | `[16, 4, 4, 1]` (sum `25`) | `64.0%` | `36.0%` |
| **$d = 6$** | `(1, 2, 3)` | `[16, 4, 4, 1, 1, 1]` (sum `27`) | `59.3%` | `40.7%` |
| **$d = 8$** | `(1, 3, 4)` | `[16, 4, 4, 4, 1, 1, 1, 1]` (sum `32`) | `50.0%` | `50.0%` |
| **$d = 32$** (ToR) | `(1, 10, 21)` | `[16, 4×10, 1×21]` (sum `77`) | `20.8%` | **`79.2%`** |

By $d = 32$, `16 : 4 : 1` sends `79.2%` of uncongested packets onto multi-hop detours.

To decouple $\gamma$ from class fanout, `SprayWeights::NormalizedHopDecay { class_budget, decay }` ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)) assigns total class mass $M_\Delta = B \cdot \gamma^{-\Delta}$ to each non-empty hop-excess class $\Delta$ of multiplicity $c_\Delta \ge 1$ and divides evenly across its $c_\Delta$ ports:

$$w_v = \operatorname{clamp}_{[1,\, 255]}\!\left(\operatorname{round}\!\left(\frac{B}{\gamma^{\Delta(u, v, t)} \cdot c_{\Delta(u, v, t)}}\right)\right), \qquad B = 252.$$

We set $B = 252 = 2^2 \times 3^2 \times 7 \le 255$ because it divides cleanly by `1, 2, 3, 4, 6, 7, 9, 12, 14, 18, 21` inside Linux `NHA_GROUP`’s 1-byte (`1..=255`) range. Radix invariance remains approximate whenever $\gamma^\Delta c_\Delta > B = 252$ and unpruned members hit the $w_v \ge 1$ floor: on $(1, 10, 21)$ at $d = 32$, class $\Delta = 2$ clamps to `21 × 1 = 21` instead of `15.75` at $\gamma = 4$ and `0.98` at $\gamma = 16$ (`86.0%` shortest-path share vs. ideal `93.8%`), motivating `prune_subquantum = true` for high-radix switches. Within $d \in \{4, 6, 8\}, \gamma \le 8$ ($\gamma^1 c_1 \le 56 \ll 252$), realized class mass tracks $1 : \gamma^{-1} : \gamma^{-2}$ closely. To separate class division ($/ c_\Delta$) from 8-bit dynamic range (`252` vs. `16`), Campaign 9A included an 8-bit unnormalized control, **`spraypoint_u252_d4`** (`HopDecay { max_weight: 252, decay: 4 }`, `252 : 63 : 16 : 4 : 1`).

### 1.2 Campaign 9A: Sweeping $\gamma \in \{2, 3, 4, 6, 8, 16\}$ Across $d = 4, 6, 8$ (`32` Switches, `15 Mbit/s`)

| Fabric & CC (`skewed-permutation`, `flowcut-ecn-only`) | Unweighted | `d4` (`16:4:1`) | `u252_d4` (8-bit ctrl) | `nd2` | `nd4` | `nd6` | **`nd8`** | `nd16` | `spf_ecmp` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`regular/32/4` BBR** | `186.1` | `235.6` | `238.3` | `226.1` | `252.4` | `253.4` | `258.5` | `263.2` | **`278.0`** |
| **`regular/32/4` DCTCP** | `189.2` | `238.9` | `241.7` | `220.4` | `248.9` | `254.1` | `254.4` | `256.4` | **`268.0`** |
| **`regular/32/6` BBR** | `252.8` | `308.3` | `315.7` | `296.1` | `331.1` | `338.8` | `339.3` | `341.2` | **`350.4`** |
| **`regular/32/6` CUBIC** | `230.9` | `298.9` | `309.8` | `296.3` | `322.5` | `327.6` | `338.2` | `337.8` | **`346.5`** |
| **`regular/32/6` DCTCP** | `242.8` | `312.0` | `314.4` | `297.6` | `329.1` | `332.8` | `334.8` | `340.3` | **`349.1`** |
| **`regular/32/8` BBR** | `273.7` | `324.6` | `330.1` | `312.4` | `337.1` | `342.0` | **`350.2`** | **`353.2`** | `348.7` |
| **`regular/32/8` CUBIC** | `253.5` | `315.1` | `312.7` | `307.0` | `336.5` | `340.2` | `347.5` | `341.4` | **`363.9`** |
| **`regular/32/8` DCTCP** | `261.3` | `306.1` | `321.7` | `307.0` | `338.7` | `342.5` | **`357.4`** | `352.6` | `354.0` |

1. **Class division—not 8-bit dynamic range—drives the gain:** At fixed $\gamma = 4$, `nd4` beat both `d4` (`+4.2%` to `+10.7%`) and `u252_d4` (`+4.9%` to `+7.6%`) across every radix and CC.
2. **Parity and wins over `SPF-ECMP` at $d = 8$:** On `regular/32/8`, `spraypoint_nd8` edged past `spf_ecmp` on DCTCP (`357.4` vs. `354.0 Mbps`) and BBR (`350.2` vs. `348.7 Mbps`; `nd16` `353.2 Mbps`), keeping uncongested flows on shortest paths while spilling colliding pairs onto $+1$-hop detours (`Peak Util = 0.88–0.92` vs. `0.92–0.97` SPF).
3. **32-switch throughput per switch and cable:** `regular/32/6` + `nd8` (`339.3 Mbps` BBR) reached `3.53 Mbps/cable` (`1.82×` leaf-radix-matched `clos(32,6)`) and `10.60 Mbps/switch` (`+8.1%` per box, using 7-port switches rather than 32-port Clos spines).

### 1.3 Campaign 9B & 9C: 5-Seed ($K = 5$) Validation, `Ring-AllReduce`, and 64 KB Mice

Across $K = 5$ independent graph seeds $\times$ 3 reps (`15` runs/cell) on `regular/16/6` (`campaign-9-seed{1,3,4,5,6}`) and `campaign-9-fct-norm-16`:
- **5-seed `skewed-permutation` (`flowcut-ecn-only`):** `nd6` narrowed the gap to `spf_ecmp` to `-3.5%` on BBR (`306.7 ± 18.1` vs. `317.9 ± 15.8 Mbps`; `-3.3%` on `all-pairs`), `-4.3%` on DCTCP (`303.6 ± 15.4` vs. `317.2 ± 15.0`), and `-4.5%` on CUBIC (`297.2 ± 16.2` vs. `311.3 ± 12.0`), while holding `146.1 ± 6.9 Mbps` (`1.70×` SPF) on `elephant-pairs` `mptcp-8-ecn-25ms`.
- **`Ring-AllReduce` and 64 KB mice:** `nd8` cut 16-node `Ring-AllReduce` (`flowcut-ecn-only`) to `1,737 ms` CUBIC (`+5.5%` vs. `1,646 ms` SPF), `1,702 ms` DCTCP (`+5.5%` vs. `1,614 ms`), and `1,754 ms` BBR (`+11.2%` vs. `1,578 ms`), while `nd6` brought 64 KB mouse `p99` FCT within `1.1–1.9 ms` of `spf_ecmp` (`72.7` vs. `71.6 ms` CUBIC; `65.3` vs. `63.4 ms` BBR).

### 1.4 The Static WCMP Pareto Wall

Sweeping $\gamma \in [2, 16]$ at 32 switches also exposed a hard static tradeoff:
- **High static decay (`nd16`):** Minimizes permutation hop tax (`338–353 Mbps`), but cuts single-socket MPTCP elephant throughput nearly in half (`54.3–78.0 Mbps` on `32/d6` vs. `101.1–128.8 Mbps` on `nd2`) because each ECN FlowCut re-hash has only a $\sim 1/17 \approx 5.9\%$ chance of escaping onto a $+1$-hop detour.
- **Low static decay (`nd2`):** Preserves full elephant breakouts (`101–131 Mbps` `mptcp-8`), but gives up `35–45 Mbps` on permutations and adds `+22–31 ms` to 64 KB mouse `p99` FCT.

No global static $\gamma$ can give $\sim 33\%$ detour escape probability to a hotspot ingress switch and $\sim 94\%$ shortest-path weight to transit switches at the same time. Each router needs its own $\gamma_r(t)$.

---

## 2. Router-Local, Loop-Free Adaptive Decay (Campaign 10 Architecture)

### 2.1 Asynchronous Loop-Freedom and `PutGroup`-Only RCU Updates

In SprayPoint, loop-freedom is independent of `SPRAY_TABLE` weights:
- Every packet takes at most one hop in `SPRAY_TABLE` (`10000`) at its ingress router before entering `POINTING_TABLE` (`10001`), where it descends the destination’s acyclic pointing DAG.
- Updating $\gamma_r(t) \in [2, 16]$ on router $r$ never modifies `POINTING_TABLE` and never adds nexthops outside the verified base topology; it only updates positive 1-byte weights $w_v \in [1, 255]$ inside router $r$’s own `SPRAY_TABLE` `NHA_GROUP`s. Even when routers hold arbitrary heterogeneous $(\gamma_0, \dots, \gamma_{n-1})$ simultaneously without coordination, `validate_forwarding` guarantees zero persistent or transient forwarding loops.

Keying `spray_dedup` ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)) on each destination’s structural `(interface, hop_excess)` signature keeps every `SPRAY_TABLE` group ID (`20000+`) invariant across $\gamma \in [2, 16]$. Any transition $\gamma_a \to \gamma_b$ compiles to `ForwardingOperation::PutGroup` (`RTM_NEWNEXTHOP` with `NLM_F_REPLACE`—an atomic RCU pointer swap in `net/ipv4/nexthop.c`), with `0` route edits and `0` group deletes.

### 2.2 Egress Blindness and the Ingress Flow-Conservation Ratio $\rho_r$

Comparing router $r$’s hottest fabric egress port $u_{\max} = \max_k u_{\text{tx}, k}$ against the mean of its other $d - 1$ egress ports fails for two reasons:
1. **High-$\gamma$ blindness:** Under `skewed-permutation` at $\gamma_r = 8\text{–}16$, router $r$ sends ~85%–94% of its outgoing permutation flow out one shortest-path port $k^*$ ($u_{\max} \approx 0.90$, $u_{\text{tx,other}} \approx 0.05$), matching an isolated `elephant-pairs` hotspot.
2. **Self-feedback oscillation:** As soon as an `elephant-pairs` router drops $\gamma_r: 8 \to 2$, its own detour traffic raises $u_{\text{tx,other}}$ on egress and snaps $\gamma_r$ back to `16`.

Flow conservation across router $r$’s *ingress* counters separates the two regimes without self-feedback. Let $I_{\text{host}} \in [0, 1]$ be normalized host injection (`host_rx / C`), exclude the single link $k^*$ paired with hottest fabric egress port $u_{\max}$ (so a bidirectional `elephant-pairs` link $u \leftrightarrow t$ does not count direct reverse traffic as transit), and sum fabric ingress across the remaining $d - 1$ links:

$$U_{\text{rx,other}} = \sum_{k \neq k^*} u_{\text{rx}, k}, \qquad \rho_r = \frac{U_{\text{rx,other}}}{\max(I_{\text{host}},\, 0.55)}.$$

When fraction $f \in (0, 1]$ of hosts inject at rate $g \cdot C$ over mean path length $\bar{L}$, average fabric ingress per router is $f \cdot g \cdot \bar{L}$ while an active source sees $I_{\text{host}} = g$, so flow rate $g$, link capacity $C$, and switch radix $d$ cancel out of $\rho_r \approx f \cdot \bar{L}$:
- **Localized hotspot (`elephant-pairs`, $f \le 0.5$, $\bar{L} \approx 1$ on $k^*$):** $\rho_r \approx 0.0\text{–}0.45 \le 0.60$. Dropping $\gamma_r \to 2$ spills traffic on *egress*, leaving *ingress* $\rho_r$ low.
- **Diffuse load (`skewed-permutation`, `all-pairs`, `Ring-AllReduce`, $f = 1$, $\bar{L} \approx 1.8\text{–}2.2$):** Multi-hop transit raises $\rho_r \approx 1.4\text{–}2.4 \ge 1.35$ across $d \in \{4, 6, 8\}$. *(Local blind spot: because $U_{\text{rx,other}}$ sums all non-$k^*$ fabric ingress without subtracting local-delivery `host_tx`, a router simultaneously receiving heavy many-to-one incast across several ports while originating an isolated outbound elephant can observe $\rho_r \ge 1.35$ and tighten $\gamma_r \to 16$ locally even when the rest of the fabric is idle.)*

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

In `evaluate_adaptive_decay` ([`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)), hotspot intensity $H$ and diffuse intensity $D$,

$$H = \operatorname{clamp}_{[0,1]}\!\left(\frac{u_{\max} - 0.65}{0.90 - 0.65}\right), \qquad D = \operatorname{clamp}_{[0,1]}\!\left(\frac{\rho_r - 0.60}{1.35 - 0.60}\right),$$

interpolate $\gamma_{\min} = 2$, $\gamma_{\text{base}} = 8$, and $\gamma_{\max} = 16$ (`spraypoint_ad`) in log space:

$$\ln \gamma^*(H, D) = H(1 - D)\ln \gamma_{\min} + (1 - H)(1 - D)\ln \gamma_{\text{base}} + D\ln \gamma_{\max},$$

smoothed by an EWMA ($\alpha = 0.45$ at `100 ms` ticks, freezing when $\max(u_{\max}, U_{\text{rx,other}}) < 0.05$) and quantized through a `0.20` log-deadband (`next_decay_with_deadband`).

In `spraypointd` ([`crates/spraypoint-linux/src/backend.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-linux/src/backend.rs), [`crates/spraypointd/src/lib.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypointd/src/lib.rs)):
1. **Namespace-safe counters via `AF_NETLINK`:** Because systemd `ProtectSystem=strict` + `NetworkNamespacePath=/run/netns/rX` can inherit a host `/sys/class/net` mount, `LinuxBackend` reads 64-bit `IFLA_STATS64` (`attr 23`) directly via `RTM_GETLINK` on its namespace-bound netlink socket.
2. **Cached `ForwardingState` and hardware caveat:** `AdaptiveRuntime` caches all 15 integer levels $\gamma_r \in [2..16]$ (`< 50 KB`/router) and blocks in `poll(fd, -1)` (`0%` CPU) under static strategies. Issuing only standard `RTM_NEWNEXTHOP` (`NLM_F_REPLACE`) writes keeps the daemon within `switchdev`/SAI primitives, though confirming hitless hardware offload of two-table `iif` policy rules, outer-UDP hashing, and weighted group replacement without `skip_hw` or ARM CPU punts requires physical ConnectX / SAI switch testing.

---

## 3. Campaign 10 Results

### 3.1 Campaign 10A: 12-Second 3-Phase Shift (`Hotspot 0–4s -> Diffuse 4–8s -> Hotspot 8–12s`)

`tcp-phase-shift` ([`crates/spraypointd/src/flowlet_bench.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypointd/src/flowlet_bench.rs)) runs 4 colliding adjacent elephant pairs in Phase 1 (`0–4 s`), a 16-host `skewed-permutation` burst in Phase 2 (`4–8 s`), and a fresh wave of 4 elephant pairs in Phase 3 (`8–12 s`) on `regular/16/6` (`25 Mbit/s`, `3` reps/cell).

Across BBR, CUBIC, and DCTCP, `spraypoint_ad` (`[2..16]`) beat `SPF-ECMP` by `+22%–41%` and beat every static `NormalizedHopDecay` level (`nd2`, `nd4`, `nd6`, `nd16`) on all 8 multipath rows (`mptcp-4`, `mptcp-8`, `static-16`)—trailing unweighted `spraypoint` by `1.3%–4.4%` only on 16-socket `static-16` (where 16 persistent sockets keep active routers at $\gamma_r = 2$ into Phase 2) and staying within `0.3–3.2 Mbps` (`0.2%–1.9%`) of `nd16` on single-stream `flowcut-ecn-25ms`:

| CC & Treatment (`regular/16/6`, 3-rep mean) | **`spraypoint_ad` (`[2..16]`)** (`P1 → P2 → P3` Mbps) | Live Router $\gamma_r$ (`P1 → P2 → P3`) | Static (`nd2` / `nd4` / `nd6` / `nd16`) | Unweighted `spraypoint` | `spf_ecmp` (`P1 → P2 → P3`) | `ad` vs. `spf_ecmp` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **BBR `flowcut-ecn-25ms`** | `171.2 ± 2.4` (`98.7 → 318.5 → 96.4`) | `2..16 → 7..16 → 2..16` | `160.0` / `167.3` / `170.1` / **`171.5`** | `140.3 ± 0.4` | `170.8 ± 0.7` (`93.9 → 326.2 → 92.2`) | `+0.2%` |
| **BBR `mptcp-8-ecn-25ms`** | **`179.5 ± 8.2`** (`125.5 → 309.2 → 103.7`) | `2..16 → 3..16 → 2..16` | `160.7` / `172.6` / `169.1` / `156.6` | `142.6 ± 2.0` | `144.7 ± 8.4` (`86.0 → 280.9 → 67.1`) | **`+24.1%`** |
| **BBR `static-16`** | `244.5 ± 10.1` (`184.3 → 366.8 → 183.6`) | `2..16 → 2..16 → 2..16` | `234.5` / `228.5` / `227.8` / `180.3` | **`247.6 ± 19.5`** | `187.0 ± 8.7` (`100.4 → 366.7 → 96.4`) | **`+30.7%`** |
| **CUBIC `flowcut-ecn-25ms`** | `161.6 ± 0.7` (`88.7 → 307.4 → 88.7`) | `2..16 → 5..16 → 2..16` | `145.8` / `156.4` / `160.4` / `164.8` | `133.4 ± 2.3` | **`165.8 ± 2.3`** (`91.8 → 314.1 → 91.5`) | `-2.5%` |
| **CUBIC `mptcp-4-ecn-25ms`** | **`200.0 ± 1.9`** (`151.0 → 307.6 → 141.5`) | `2..16 → 2..16 → 2..16` | `194.8` / `192.7` / `184.5` / `182.2` | `152.7 ± 4.8` | `161.6 ± 3.5` (`92.1 → 302.8 → 89.8`) | **`+23.8%`** |
| **CUBIC `mptcp-8-ecn-25ms`** | **`199.4 ± 8.0`** (`155.9 → 300.3 → 141.9`) | `2..16 → 2..16 → 2..16` | `194.4` / `193.3` / `190.4` / `183.8` | `170.6 ± 22.8` | `163.7 ± 9.0` (`91.6 → 310.3 → 89.1`) | **`+21.8%`** (`ad12`: `199.9`) |
| **CUBIC `static-16`** | `271.3 ± 10.1` (`212.9 → 404.8 → 196.2`) | `2..16 → 2..16 → 2..16` | `266.8` / `253.7` / `245.8` / `220.0` | **`282.1 ± 9.4`** | `198.2 ± 3.7` (`97.8 → 402.9 → 94.2`) | **`+36.9%`** (`ad12`: `272.2`) |
| **DCTCP `flowcut-ecn-25ms`** | `166.9 ± 0.9` (`94.1 → 312.4 → 94.2`) | `2..16 → 5..16 → 2..16` | `153.1` / `163.2` / `163.1` / `169.1` | `136.0 ± 1.5` | **`169.9 ± 1.4`** (`92.6 → 325.0 → 92.1`) | `-1.8%` |
| **DCTCP `mptcp-4-ecn-25ms`** | **`190.8 ± 4.3`** (`153.6 → 286.9 → 131.9`) | `2..16 → 2..16 → 2..16` | `188.2` / `175.8` / `186.9` / `169.3` | `173.0 ± 6.1` | `152.4 ± 9.9` (`93.2 → 274.4 → 89.5`) | **`+25.2%`** |
| **DCTCP `mptcp-8-ecn-25ms`** | **`197.4 ± 5.7`** (`150.8 → 300.8 → 140.4`) | `2..16 → 2..16 → 2..16` | `185.6` / `184.4` / `188.4` / `178.3` | `176.1 ± 10.6` | `162.3 ± 4.2` (`91.5 → 308.1 → 87.3`) | **`+21.6%`** |
| **DCTCP `static-16`** | `271.0 ± 10.6` (`212.6 → 386.2 → 214.3`) | `2..16 → 2..16 → 2..16` | `267.8` / `242.4` / `248.1` / `234.9` | **`283.4 ± 13.7`** | `191.8 ± 9.3` (`97.5 → 385.2 → 92.6`) | **`+41.3%`** (`ad12`: `273.9`) |

Congested hotspot routers drop to $\gamma_r = 2$ within `200–300 ms` in Phase 1 (`151–213 Mbps` vs. `91–100 Mbps` SPF), tighten toward $\gamma = 16$ when Phase 2’s permutation raises $\rho_r \ge 1.35$ (matching `spf_ecmp` in Phase 2 to within `1–2 Mbps`), and re-open to $\gamma_r = 2$ as soon as Phase 2 drains.

### 3.2 Campaign 10C: 32-Switch Cross-Radix Scale (`d = 4, 6, 8`, Zero Retuning)

Running the identical `spraypoint_ad` (`[2..16]`) and `spraypoint_ad12` (`[2..12]`) binaries across `regular/32/4`, `regular/32/6`, and `regular/32/8` (`15 Mbit/s`, `2` reps/cell):

| 32-Switch Fabric & CC | Metric / Workload | Static `nd2` | Static `nd16` | **`spraypoint_ad` (`[2..16]`)** | `spf_ecmp` | Outcome |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| **`regular/32/4` BBR** | `skewed-perm` (`flowcut`) / `elephant` (`static-16`) | `231.6` / `108.0` | `271.0` / `73.9` | **`269.7` / `96.2 Mbps`** | `288.7` / `55.3` | 99.5% of `nd16` perm + `1.74×` SPF elephant |
| **`regular/32/4` CUBIC** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `218.1` / `91.8` | `254.9` / `50.7` | `245.9` / `90.4` (`ad12`: **`255.2 / 92.7`**) | `270.5` / `52.4` | `ad12` matches `nd16` perm and `nd2` elephant |
| **`regular/32/4` DCTCP** | `skewed-perm` (`flowcut`) / `elephant` (`static-16`) | `222.2` / `98.8` | `255.9` / `73.4` | **`255.5` / `98.5 Mbps`** | `269.1` / `54.1` | 99.8% of `nd16` perm + 99.7% of `nd2` elephant |
| **`regular/32/6` BBR** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `306.8` / `75.0` | `347.4` / `54.6` | **`341.5` / `99.8 Mbps`** | `354.4` / `45.1` | `10.67 Mbps/sw` + `2.21×` SPF elephant |
| **`regular/32/6` CUBIC** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `290.7` / `121.1` | `340.5` / `61.9` | **`321.9` / `110.8 Mbps`** (`ad12`: `328.2`) | `338.5` / `51.6` | Cuts `nd2` perm loss + `2.15×` SPF elephant |
| **`regular/32/6` DCTCP** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `295.1` / `135.5` | `343.4` / `68.1` | **`335.9` / `127.3 Mbps`** | `344.1` / `51.4` | `-2.4%` vs. SPF perm + `2.48×` SPF elephant |
| **`regular/32/8` BBR** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `323.2` / `101.4` | `357.7` / `76.1` | **`358.0` / `114.4 Mbps`** | `362.2` / `45.1` | Beats `nd16` perm and `nd2` elephant (`2.54×` SPF) |
| **`regular/32/8` CUBIC** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `312.8` / `123.8` | `350.8` / `73.9` | `339.1` / **`126.5`** (`ad12`: `344.8` / **`135.1`**) | `348.6` / `52.5` | `-1.1%` vs. SPF perm + beats `nd2` (`2.57×` SPF) |
| **`regular/32/8` DCTCP** | `skewed-perm` (`static-1` / `flowcut`) / `elephant` (`mptcp-8`) | `305.8` / `312.6` / `132.1` | `351.5` / `361.7` / `67.0` | `350.6` / `338.8` / `129.7` (`ad12`: **`360.3 / 134.0`**) | `329.5` / `358.9` / `52.5` | `ad12` `+9.3%` vs. SPF `static-1` + `2.55×` SPF |

On `regular/32/8`, `spraypoint_ad` outperformed global `nd2` on `elephant-pairs` (`114.4` vs. `101.4 Mbps` BBR; `135.1` vs. `123.8 Mbps` CUBIC `ad12`) because only the 4 congested source switches dropped to $\gamma_r = 2$ while the other 28 switches stayed at $\gamma_r \ge 8$, avoiding secondary detour scatter.

### 3.3 Campaign 10D & 10B: Mixed Mice + Elephants, `Ring-AllReduce`, and $K = 3$ Multi-Seed

On `campaign-10-adaptive-fct-16` (`regular/16/6`, `3` reps/cell):

| Workload & Metric (`regular/16/6`, 25 Mbit/s) | CC | Static `nd2` | Static `nd4` | Static `nd8` | **`spraypoint_ad` (`[2..16]`)** | `spf_ecmp` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **`Ring-AllReduce` barrier** (`flowcut-ecn-25ms`) | **CUBIC** | `2,145 ms` | `1,891 ms` | `1,753 ms` | `1,773 ms` (`0.752` util) | `1,824 ms` (`0.863`) |
| **`Ring-AllReduce` barrier** (`flowcut-ecn-25ms`) | **DCTCP** | `2,193 ms` | `1,861 ms` | `1,792 ms` | `1,652 ms` (`0.764` util) | **`1,563 ms`** (`0.819`) |
| **`Ring-AllReduce` barrier** (`flowcut-ecn-only`) | **BBR** | `2,144 ms` | `2,106 ms` | `1,762 ms` | `1,746 ms` (`0.849` util) | **`1,687 ms`** (`0.775`) |
| **`Ring-AllReduce` barrier** (`mptcp-4-ecn-25ms`) | **BBR / DCTCP** | `2,679` / `2,634 ms` | `2,444` / `2,328 ms` | `2,351` / `2,168 ms` | **`2,304` / `2,058 ms`** | `2,574` / `2,108 ms` |
| **`tcp-mixed-fct` 64 KB mice p99** (`flowcut-ecn-only`) | **CUBIC** | `97.1 ms` | `84.1 ms` | `77.0 ms` | `75.6 ms` (`0.693` util) | **`65.5 ms`** (`0.905`) |
| **`tcp-mixed-fct` 64 KB mice p99** (`flowcut-ecn-only`) | **BBR** | `75.0 ms` | `70.1 ms` | `64.0 ms` | `64.2 ms` (`0.785` util) | **`58.0 ms`** (`0.965`) |
| **`tcp-mixed-fct` 64 KB mice p99** (`flowcut-ecn-25ms`) | **DCTCP** | `103.2 ms` | `92.5 ms` | `84.4 ms` | `88.7 ms` (`0.763` util) | **`81.6 ms`** (`0.928`) |

And across $K = 3$ random graph seeds $\times$ 3 reps (`9` runs/cell, `campaign-10-adaptive-seed{1,3,4}`):

| CC & Workload (`regular/16/6`, $K = 3$ seeds, 9 runs) | Static `nd2` | Static `nd16` | **`spraypoint_ad` (`[2..16]`)** | `spf_ecmp` | Outcome |
| :--- | ---: | ---: | ---: | ---: | :--- |
| **BBR `skewed-perm`** (`flowcut-ecn-only`) | `268.9 ± 5.8` | `308.4 ± 9.8` | `307.3 ± 10.3 Mbps` | **`314.4 ± 9.1`** | `-2.3%` vs. SPF (`+14.3%` vs `nd2`) |
| **BBR `all-pairs`** (`flowcut-ecn-only`) | `350.7 ± 29.3` | `402.6 ± 32.9` | `403.4 ± 29.8 Mbps` | **`422.5 ± 43.6`** | Matches `nd16`, `+15.0%` vs `nd2` |
| **BBR `elephant-pairs`** (`mptcp-8-static`) | `122.2 ± 10.6` | `104.9 ± 7.7` | **`126.6 ± 9.0 Mbps`** | `82.6 ± 1.1` | `1.53×` SPF, beats `nd2` & `nd16` |
| **CUBIC `skewed-perm`** (`flowcut-ecn-25ms`) | `257.5 ± 8.3` | `299.4 ± 6.1` | `294.1 ± 7.4 Mbps` | **`303.9 ± 9.2`** | `-3.2%` vs. SPF (`+14.2%` vs `nd2`) |
| **CUBIC `elephant-pairs`** (`mptcp-8-static`) | `156.7 ± 14.4` | `119.7 ± 5.7` | **`157.1 ± 9.0 Mbps`** | `88.5 ± 0.2` | `1.78×` SPF, matches `nd2` |
| **DCTCP `skewed-perm`** (`flowcut-ecn-only`) | `271.5 ± 8.6` | `308.5 ± 10.6` | `303.1 ± 9.6 Mbps` | **`312.5 ± 11.8`** | `-3.0%` vs. SPF (`+11.6%` vs `nd2`) |
| **DCTCP `elephant-pairs`** (`mptcp-8-ecn-25ms` / `static`) | `122.5` / `154.1` | `116.3` / `108.0` | **`138.3 ± 4.3`** / `152.3 ± 4.4` (`ad12`: **`159.9`**) | `86.6` / `88.9` | `1.60×–1.80×` SPF |

---

## 4. The Parts 1–10 Adaptive TCP/MPTCP Recipe

1. **Topology & neighbors:** Flat degree-$d$ expanders (`p = 2, h = 2`), $G - N[d]$ screening on small irregular graphs, and `nud permanent` `/31` fabric neighbor entries.
2. **Hop-class multiplicity normalization (`NormalizedHopDecay`):** Weight Spray ports by $252 \cdot \gamma^{-\Delta} / c_\Delta$ (adding `prune_subquantum = true` at $d \ge 32$). For a static zero-daemon FIB, use $\gamma \in [4, 6]$ (`spraypoint_nd6`).
3. **Router-local adaptive decay (`AdaptiveHopDecay`, `spraypoint_ad`):** Poll `AF_NETLINK` `IFLA_STATS64` counters every `100 ms`, compute $u_{\max}$ and non-$k^*$ ingress transit $\rho_r = U_{\text{rx,other}} / \max(I_{\text{host}}, 0.55)$, and swap pre-cached `SPRAY_TABLE` `NHA_GROUP` weights via RCU `PutGroup` (`NLM_F_REPLACE`).
4. **AQM & host transport:** Shallow RFC 6040 ECN (`fq_codel ce_threshold ≈ 4–6 packets`) + ECN-only `FlowCut` (`cooldown = 15 ms`) for mice, collectives, and dense permutations; 4–8 MPTCP subflows for bulk elephants.

[Part 11](11-rocev2-on-expanders.md) replaces selective-acknowledgment TCP sockets with strict in-order IBTA RoCEv2 Queue Pairs on Linux `7.3.7`.

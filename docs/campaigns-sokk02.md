# `sokk-02` & Local KVM 85-Campaign Real-Kernel Evaluation Report

This document summarizes the 85-campaign real-kernel evaluation suite executed
across `sokk-02` (32-thread Xeon, 256 GiB RAM) and local NixOS KVM VMs covering
Linux 6.18 and Linux 7.3.7 host-side `tc` eBPF FlowCut + RFC 6040 ECN + Linux
MPTCP + Linux software IBTA RoCEv2 (`rdma_rxe`) over unweighted, hop-class-normalized
`NHA_GROUP`-weighted, sub-quantum-pruned (`prune_subquantum`), router-local
adaptive, pluggable `PointingDag`, tier-free `CapacityHopDecay`, and two-counter
`Chernoff-MM` `spraypointd` router FIBs. **All 85 / 85 full campaigns (plus 5 / 5
Campaign 12 mega-scale smoke VMs) passed.**

See [flowlets.md](flowlets.md) for the dataplane architecture and confounder
controls, [literature.md](literature.md) for the motivating papers, and
[run-sokk02-campaigns.sh](../scripts/run-sokk02-campaigns.sh) /
[run-sokk02-wcmp.sh](../scripts/run-sokk02-wcmp.sh) /
[run-sokk02-batch-a.sh](../scripts/run-sokk02-batch-a.sh) /
[run-sokk02-batch-b.sh](../scripts/run-sokk02-batch-b.sh) /
[run-sokk02-roce.sh](../scripts/run-sokk02-roce.sh) /
[run-epyc-c12.sh](../scripts/run-epyc-c12.sh) /
[run-local-c13.sh](../scripts/run-local-c13.sh) /
[aggregate_campaigns.py](../scripts/aggregate_campaigns.py) for the runner and
aggregator scripts.

---

## Executive Summary & Architectural Rules

Across 68 independent KVM campaigns spanning 5 graph seeds, 5 topology families,
fabrics up to **128 routers / 384 fabric links / 256 network namespaces in one
VM**, mixed RPC mice + elephants, Ring-AllReduce and sharded MoE All-to-All
barriers, mid-flow link failures, AQM/high-BDP sweeps, hop-class-normalized
`NHA_GROUP` WCMP sweeps, router-local loop-free adaptive decay across live
3-phase workload shifts, and same-cable Linux software RoCEv2 (`rdma_rxe`)
topology showdowns on Linux `7.3.7`, ten clear engineering conclusions emerge:

1. **Use ECN-triggered FlowCut (`flowcut-ecn-only` or `flowcut-ecn-25ms`) as the
   default host dataplane.**
   - On SprayPoint Ring-AllReduce (`regular/16/6`), `flowcut-ecn-25ms` slashed
     collective barrier time by **26%–35% across all three CCs** (`3,945 → 2,549 ms`
     BBR, `3,887 → 2,677 ms` CUBIC, `3,561 → 2,643 ms` DCTCP; `2,575 / 2,698 /
     2,723 ms` or **24%–35%** on pure `flowcut-ecn-only`) while halving peak link
     utilization (`0.82–0.92 → 0.44–0.48`).
   - On mixed 64 KB RPC mice + 4 background elephants, FlowCut cut BBR mice
     **p99 FCT by 28%** on SprayPoint (`106.1 → 76.3 ms`, 2× fewer retransmits)
     and **16%** on `clos(16,4)` (`68.5 → 57.3 ms`).
   - At 128 routers (`regular/128/6`, `levels=2`), FlowCut boosted SprayPoint
     BBR `skewed-permutation` goodput **`403.6 → 473.3 Mbps` (+17.3%)** while
     cutting peak util (`0.983 → 0.689`), retransmits 2.5×, and RTT 2.3×.
2. **Enable Linux MPTCP subflows selectively for long-lived elephant flows—not
   short RPC mice or dense all-to-all traffic.**
   - On single-socket `elephant-pairs` (where SPF/ECMP is physically capped at 1
     link per pair), SprayPoint + `mptcp-8-static` / `mptcp-4/8-ecn-25ms`
     delivered **1.6×–3.0× SPF/ECMP** from a single socket across every fabric
     size from 16 to 128 routers (`139.6 Mbps` at 16r, `138.5–155.3 Mbps` at 32r,
     `80.8 Mbps` with 1 retx at 64r, `87.6 Mbps` with 7 retx at 128r `levels=2`).
   - **Honest trade-off:** Turning on 4–8 MPTCP subflows for **64 KB short RPC
     mice** degraded mice p99 FCT severely (**`202–455 ms`** vs. **`60–115 ms`**
     for single-flow FlowCut) because `MP_JOIN` handshakes and cross-subflow HoL
     reordering add latency to short messages. Similarly, at 128 active hosts in
     `skewed-permutation`, single-flow FlowCut cleanly beat MPTCP (`435–473` vs.
     `248–345 Mbps`).
3. **Expander fabrics win cleanly on goodput per cable / fabric port.**
   - On 25 Mbit/s links at **1-host-per-edge-switch (`16–18` host) density**,
     unweighted `regular/16/6` (16 7-port switches, 48 links) delivered
     **2.1–2.2× more goodput per switch** and **1.7–1.8× more per cable** (`2.7–3.0×`
     and `2.3–2.4×` under `spf_ecmp`) than a 3-tier Fat-Tree `k=6` (45 6-port
     switches, 108 links, populated with 18 hosts rather than 54), and came
     within 8% of 2-tier `clos(16,4)` (20 switches, 64 links) per cable while
     using 20% fewer switches and 25% fewer cables.
   - At 32 hosts (15 Mbit/s), `regular/32/6` (32 uniform 7-port switches, 96
     links) beat `clos(32,6)` (32 7-port leaves + 6 **32-port** spines, 192
     links) by **1.20–1.31× per cable** unweighted and **1.72–1.84× per cable**
     with WCMP weights (`Mbps / cable` is radix-normalized, whereas `Mbps / switch`
     counts 32-port spines and 7-port ToRs as 1 box each).
4. **SprayPoint's `all-pairs` hop-work boundary holds across all seeds.**
   - Confirmed over $K = 5$ independent graph seeds (`3` within-seed reps = `15`
     runs/cell): on uniform `all-pairs`, SPF/ECMP (`357–370 Mbps`) beats
     unweighted SprayPoint (`247–287 Mbps`) by ~1.3–1.5× due to SprayPoint's
     longer average hop count, although FlowCut still cuts SprayPoint peak util
     (`0.623 → 0.437`) and boosts BBR SprayPoint +23%.
5. **Shallow instantaneous ECN (`ce_threshold = 250–1000 us`) + `cooldown = 15–50 ms`
   is the AQM sweet spot.**
   - Compared to plain CoDel, shallow `ce_threshold` cut DCTCP FlowCut
     retransmits **3×–6×** (`183–251` vs. `1,129`) and eliminated `mptcp-8`
     HoL RTT stalls (`134.4 → 23–32 ms`). Aggressive `5 ms` cooldown
     over-switched and lost throughput (`200–219` vs. `236–250 Mbps`).
6. **`NHA_GROUP` WCMP geometric hop-decay (`spraypoint_d4`: `16 : 4 : 1`) erases
   61%–86% of the `skewed-permutation` hop tax (47%–74% on `all-pairs`) while
   preserving `1.5×–3.1×` elephant breakouts (`seed = 1, reps = 2`).**
   - On `regular/16/6` and `regular/32/6`, `spraypoint_d4` lifted
     `skewed-permutation` and `all-pairs` goodput by **`+19%` to `+32%`**
     (`1.72×` `clos(32,6)` per cable, and per-box parity at `10.03` vs. `9.81
     Mbps/switch`), cut `Ring-AllReduce` barrier time another **20%–24%** (`57%–67%`
     of the post-FlowCut gap erased) and 64 KB mouse p99 FCT **14%–24%**, and
     boosted 16-switch single-socket MPTCP elephants across all CCs (while
     trading `14.5%–23.7%` on 32-switch CUBIC/DCTCP `mptcp-8-static` for `40%–41%`
     lower fabric TX bytes).
7. **Hop-class multiplicity normalization (`NormalizedHopDecay`: $w_v \propto 252 \cdot \gamma^{-\Delta} / c_\Delta$)
   prevents high-radix detour swamping across $d \in \{4, 6, 8\}$ and beats `SPF/ECMP` on `regular/32/8` permutations.**
   - Dividing class mass by candidate count $c_\Delta$ (approximately radix-invariant
     within 1-byte `1..=255` weights up to the `w >= 1` minimum-weight floor) beat
     unnormalized `d4` and an 8-bit unnormalized control (`u252_d4`) across every
     32-switch radix (`+4.2%` to **`+10.7%`** at $d = 8$), pushed `spraypoint_nd8`
     ahead of `spf_ecmp` on `regular/32/8` permutations (`357.4` vs. `354.0 Mbps`
     DCTCP, `350.2` vs. `348.7 Mbps` BBR), cut matched `flowcut-ecn-only`
     `Ring-AllReduce` barriers to **`1,702–1,754 ms`** (`+5.5%` vs. `spf_ecmp` on
     CUBIC/DCTCP, `+11.2%` on BBR), and brought 64 KB mouse p99 FCT within
     **`1.1–1.9 ms`** of `spf_ecmp`, confirmed across $K = 5$ independent graph
     seeds (`3` within-seed reps each = `15` runs/cell).
8. **Router-local loop-free adaptive decay (`AdaptiveHopDecay`, `spraypoint_ad`)
   breaks through the static $\gamma \in [2, 16]$ Pareto wall.**
   - Polling local `AF_NETLINK` `IFLA_STATS64` byte counters every `100 ms`,
     computing the self-feedback-free flow-conservation transit ratio
     $\rho_r = U_{\text{rx,other}} / \max(I_{\text{host}}, 0.55)$, and issuing
     RCU `PutGroup`-only `NHA_GROUP` weight updates (`0` FIB route edits, 100%
     loop-free across heterogeneous per-router $\gamma_r$; physical eSwitch/SAI
     hardware offload remains open future work), `spraypoint_ad`
     **beat every static $\gamma$ and `spf_ecmp` (`+22%–41%`)** across live 12s
     `Hotspot -> Diffuse -> Hotspot` shifts and simultaneously captured
     `97%–100%` of `nd16` permutation speed and `95%–105%` of `nd2` elephant
     breakouts across `regular/32/{4,6,8}` with zero retuning.
9. **For standard in-order IBTA RoCEv2 (`rdma_rxe`, Linux `7.3.7`), never spray
   packets; pair `spraypoint_ad` with `4–8` static QPs for bulk RDMA writes and
   zero-idle-gap collision-escape `FlowCut` (`gap = 0, cd = 50 ms`) for `1 QP`
   RPCs, collectives, and mixed traffic.**
   - Per-packet spraying (`roce-1qp-per-packet`) collapses Go-Back-N goodput by
     **91%–99%** (`1.0–7.5 Mbps` on `elephant-pairs`, `0.0–0.6 Mbps` on
     `Ring-AllReduce`, `10×` worse mouse p99 FCT) without out-of-order NIC
     hardware (ConnectX-7 DDP / UEC).
   - On `elephant-pairs`, adding QPs *self-collapses* `spf_ecmp` (`84.7 → 61.4
     Mbps` at 16r; `51.5 → 30.6 Mbps` at 32r, `-41%`), whereas `spraypoint_ad`
     + `8qp-static` surges to **`142.1 ± 10.9 Mbps` (`2.31×` SPF at 16r)** and
     **`114.0 ± 1.0 Mbps` (`3.73×` SPF at 32r; `spraypoint` `121.2 Mbps`,
     `3.96×`)**, and **`spraypoint_ad` + `4qp-static` (`356.3 ± 15.6 Mbps`)
     beats `spf_ecmp` (`346.9 ± 15.0 Mbps`)** on `regular/16/6`
     `skewed-permutation` ($K = 3$ seeds).
   - Pure collision-escape `FlowCut` (`roce-{1,4,8}qp-escape`: `gap = 0, cd =
     50 ms`, echoing ICRC-invariant `BTH.BECN` marks) beats `flowcut-cnp`
     (`gap = 5–10 ms, cd = 10 ms`) by **`+25%–53%` on `1 QP`**, cuts `1 QP`
     between-seed SD **7×** vs. `1qp-static` (`± 34.6 → ± 4.9 Mbps`), reduces
     32-switch NAKs **33%**, cuts `Ring-AllReduce` barriers to **`5,326–5,725
     ms`** (vs. `5,773–6,034 ms` SPF), and gives `spraypoint_ad` + `8qp-escape`
     the **`#1` mixed goodput + 64 KB mouse p99 FCT (`188.7 Mbps`, `166.5 ms` vs.
     `175.1–215.6 ms` SPF)**—while pinned `4qp-static` remains `14%–17%` faster
     than `4qp-escape` on pure continuous bulk `roce-write`.
10. **At the same cable/transceiver/port count (`clos(H, k)` vs. `regular(H, 2k)`)
    in Linux software RoCEv2 (`rdma_rxe`) KVM, the three-way comparison cleanly
    separates SprayPoint routing gain, flat-mesh topology gain, and 2-tier Clos’s
    remaining ring/shuffle boundary.**
   - `clos(H, k)` and `regular(H, 2k)` use the **exact same $Hk$ cables ($2Hk$
     transceivers) and $H + 2Hk$ active ports**, while `regular(H, 2k)` removes
     all $k$ spine switches and doubles rack-facing fabric ingress capacity
     ($2k \times 25\text{ Mbit/s}$ vs. $k \times 25\text{ Mbit/s}$ feeding an
     unshaped host-rack `veth`).
   - On `16h / 64L` (`regular(16,8)` vs. `clos(16,4)`, `n = 2` interleaved
     repeats `[r0, r1]`): `spraypoint_adp` isolates a **`+79%` non-overlapping
     routing gain** on `elephant-4` `4qp-static` (`113.1 Mbps` `[116.2, 110.0]`
     vs. `63.3 Mbps` `[64.7, 61.9]` on `regular(16,8)` `spf_ecmp`), overlapping
     `clos(16,4)` (`108.2 Mbps` `[98.8, 117.7]`, `1.19×` goodput/$); on `moe-8`
     `8qp-escape`, **the flat mesh beats `clos(16,4)` (`1,312 ms` `[1,311, 1,313]`)
     under either routing policy** (`spf_ecmp` `1,224 ms` `[1,209, 1,238]`,
     `spraypoint_adp` `1,249 ms` `[1,244, 1,254]`); on `Ring-AllReduce`,
     `spraypoint_adp` cuts `regular(16,8)` `spf_ecmp`’s `4qp-static` barrier by
     `31%` (`2,728` vs. `3,942 ms`), while `clos(16,4)` still finishes first
     (`2,198 ms` `4qp`, `1,896` vs. `2,001 ms` `1qp`).
   - At sparse `d = 4` (`regular(16,4)`, `16h / 32L`), changing *only* the
     `Ring-AllReduce` rank order to a verified 1-hop Hamiltonian cycle
     (`0→3→4→6→1→14→8→7→11→9→15→12→13→5→2→10→0`) cuts fabric hop work roughly in
     half (`112 → 56 MB` `spf_ecmp` `1qp`, `165 → 79 MB` `spraypoint_adp`
     `4qp-escape`) and **closes `76%–89%` of the original barrier-time gap**
     (`4,354 → 2,464 ms` `spf_ecmp` `1qp`; `4,886 → 2,940 ms` `spraypoint_adp`
     `4qp-escape`; `4,782 → 2,954 ms` `4qp-static`), while `clos(16,2)` retains
     a **`7%–27%` lead** (`2,225–2,673 ms`, including `2,318` vs. `2,940 ms` on
     `4qp-escape`).
   - Under the secondary `1`-host-per-rack-switch constraint where `8` separate
     edge switches exceed a 4-port spine’s radix and force a 3-tier `fat-tree
     k=4` (`20` 4-port switches, `32` cables, `$214.4k` box), 5-port
     `regular(8,4)` (`$92.8k` box) delivers `1.65×` faster `MoE-8` (`3.41×`
     goodput/$) and `-15%` mouse `p99` (`257.6` vs. `303.8 ms`), while 7-port
     `regular(8,6)` (`$105.6k` box) reaches `2.12×` faster `MoE-8` (`3.71×`
     goodput/$) and `-31%` mouse `p99` (`210.9 ms`).

---

## Campaign Scoreboard (85 / 85 PASSED + 5 / 5 C12 Smokes)

| Suite | Campaigns | Config | Status |
| :--- | :---: | :--- | :---: |
| **C1 — Multi-seed confidence** | 5 | `regular/16/6`, seeds `1,3,4,5,6`, 3 reps (=15 runs/cell), 25 Mbit/s, `ce=1000us` | **5 / 5 PASS** |
| **C2 — Topology showdown** | 5 | `regular/16/6`, `clos(16,4)`, `clos(16,6)`, `fat-tree k=6` (25M); `clos(32,6)` (15M) | **5 / 5 PASS** |
| **C3 — Scale sweep** | 3 | `regular/32/6` (15M), `regular/64/6` (10M), `regular/128/6` (`levels=2`, 10M) | **3 / 3 PASS** |
| **C4 — Tail FCT & Ring-AllReduce** | 2 | `regular/16/6` and `clos(16,4)`, 3 reps, 64 KB RPC mice + 4 elephants & 8-round Ring-AllReduce | **2 / 2 PASS** |
| **C5 — Mid-flow link failures** | 2 | `regular/16/6` (25M) and `regular/32/6` (15M), fail busiest link at `t=3s`, `reconv` & `blackhole` | **2 / 2 PASS** |
| **C6 — AQM & High-BDP sweeps** | 7 | `ce={250,500,1000,2000}us` & `codel` × cooldown/gap; `bdp-100m` (`ce=250us`) & `bdp-250m` (`ce=150us`) | **7 / 7 PASS** |
| **C7 — Real-kernel degree sweep** | 2 | `regular/32/4` and `regular/32/8` (15M, paired with `regular/32/6` from C3) | **2 / 2 PASS** |
| **C8 — `NHA_GROUP` WCMP weights** | 3 | `regular/16/6` (`wcmp-16`, `wcmp-fct-16`, 25M) & `regular/32/6` (`wcmp-scale-32`, 15M): `16:4:1` vs `8:1` vs unweighted vs SPF | **3 / 3 PASS** |
| **C9 — Class-normalized WCMP & 5-seed** | 10 | `nd{2,3,4,6,8,16}` vs `u252_d4` & `d4` on `16/6` + `32/{4,6,8}`, `fct-norm-16`, and $K=5$ seeds $\times$ 3 reps | **10 / 10 PASS** |
| **C10 — Router-local adaptive decay** | 8 | `spraypoint_ad` (`[2..16]`) & `ad12` (`[2..12]`): 3-phase `phaseshift-16`, $K=3$ seeds $\times$ 3 reps, `fct-16`, and `32-d{4,6,8}` | **8 / 8 PASS** |
| **C11 — RoCEv2 (`rdma_rxe`, Linux `7.3.7`)** | 5 | `regular/16/6` ($K=3$ seeds $\times$ 3 reps + `roce-fct-16`) & `regular/32/6`: `1/4/8 QP` static, BTH `flowcut-cnp`, & zero-gap `escape` | **5 / 5 PASS** |
| **C12 — Mega-scale EPYC smokes (`prune_subquantum`)** | 5 (smokes) | `prune_subquantum` (`spraypoint_adp`), batched `ip/tc` bringup, `roce-moe-alltoall` (`64r` smoke + `radix-moe` + `levels=2` + `clos` smoke) | **5 / 5 PASS** |
| **C13 — Same-cable & CapEx RoCEv2 showdown (`8` & `16` hosts)** | 16 | `11` iso-cable/Fat-Tree VMs + `5` physical-ring (`physical-ring` vs `ring`) VMs on `regular(8,{4,6})` & `regular(16,{4,6,8})` (25M), `832` cells | **16 / 16 PASS** |
| **C14 — Pluggable `PointingDag` ablation (`ShortestPathDag` & `Slack1Dag`)** | 8 | `7` expander VMs (`164` cells, TCP/MPTCP/RoCEv2) + `clos(16,4)` ECMP recovery VM (`21` cells) | **8 / 8 PASS** |
| **C15 — 6-DAG Pointing Zoo (`Slack1`, `BalancedSPF`, `SRLG`, `Harmonic`, `MARA-MC`)** | 3 | `roce-16-d6`, `roce-32-d6`, `tcp-32-d8` (`70` compared cells vs. AWS `spraypoint_adp`) | **3 / 3 PASS** |
| **C16 — Damaged Clos & Fat-Tree vs. Google WCMP (`CapacityHopDecay`)** | 3 | Damaged `clos(16,4)`, `fat-tree k=4`, `fat-tree k=6` (`63` RoCEv2 cells) | **3 / 3 PASS** |
| **C17 — Two-Counter `Chernoff-MM` (`ChernoffReweight`) on Damaged RoCEv2** | 3 | Damaged `clos(16,4)`, `fat-tree k=4`, `fat-tree k=6` (`756` RoCEv2 cells, `n = 2` interleaved reps) | **3 / 3 PASS** |

### Real-Kernel Engineering Lessons Encountered & Fixed During Execution

Running up to 128 Linux routers in one VM uncovered three real systems bugs that
were fixed in the harness and committed to the repository:

1. **Linux nexthop objects ignore `fib_multipath_use_neigh=0` during ARP GC (`pnuuxzqy`):**
   On 64+ routers, dynamic ARP entries warmed during setup were garbage-collected
   before `00-verify` started. Packet #1 created a neighbor entry in
   `NUD_INCOMPLETE`; Packet #2 arrived ~0.1 ms later before ARP resolved, and
   `nexthop_select_path_hthr()` in `net/ipv4/nexthop.c` unconditionally called
   `nexthop_is_good_nh()`, skipping the chosen nexthop and falling back to member
   0 of the group. Installing static `ip neigh replace ... nud permanent` entries
   for all `/31` fabric peers and host/MPTCP endpoints eliminated the quirk
   completely.
2. **MPTCP server shutdown & mid-flow `blackhole` link restoration (`xypotywx`):**
   Switched `run_tcp_server` in `flowlet_bench.rs` to 250 ms `SO_RCVTIMEO` +
   shared `AtomicBool` stop flag so idle MPTCP worker threads exit cleanly, and
   updated `_restore_failed_link` in `flowlet.py` to unconditionally reconcile
   baseline FIB routes after `ip link set down` (since Linux flushes routes on
   link-down even without control-plane reconvergence).
3. **128-router fixture flow cap & inotify limits (`pnuuxzqy`):**
   Setting `flowsPerPair = 2` on `campaign-3-scale-{64,128}` kept generated
   offline-sim flow counts well under the 1M cap (`128 × 127 × 2 = 32,512`), and
   bumping `fs.inotify.max_user_instances = 2048` kept 128 `spraypointd` daemons
   and 128 `tcpdump` capture workers well within kernel limits.

---

## Campaign 1 — Multi-Seed Statistical Confidence (`regular/16/6`, $K = 5$ seeds × 3 reps = 15 runs/cell)

25 Mbit/s links, `1 ms` hop delay, `fq_codel ce_threshold=1000us`, 8 vCPUs. Values
report mean ± **between-seed standard deviation across the $K = 5$ independent
graph-seed means** (`df = 4`; 3 within-seed repetitions averaged per seed first).

### `elephant-pairs` (4 directly-connected pairs; SPF/ECMP ceiling ≈ 82–90 Mbps)

| CC | Strategy | Treatment | Goodput (Mbps) | Peak Util | Retrans | RTT (ms) |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| CUBIC | `spf_ecmp` | `static-1` | 82.4 ± 0.5 | 0.885 ± 0.005 | 1 | 3.4 |
| CUBIC | `spf_ecmp` | `mptcp-8-static` | 88.2 ± 0.6 | 0.985 ± 0.003 | 18 | 7.6 |
| CUBIC | `spraypoint` | `static-1` | 71.4 ± 6.4 | 0.860 ± 0.006 | 8 | 7.0 |
| CUBIC | `spraypoint` | `flowcut-ecn-only` | 74.6 ± 2.5 | 0.441 ± 0.025 | 40 | 7.7 |
| CUBIC | `spraypoint` | `mptcp-4-ecn-25ms` | **119.2 ± 6.0** | 0.568 ± 0.031 | 56 | 9.6 |
| CUBIC | `spraypoint` | `mptcp-8-static` | **139.6 ± 6.7** | 0.765 ± 0.036 | 74 | 15.5 |
| CUBIC | `spraypoint` | `static-16` (ceiling) | **242.4 ± 10.8** | 0.911 ± 0.031 | 272 | 9.7 |
| DCTCP | `spf_ecmp` | `static-1` | 89.5 ± 0.1 | 0.955 ± 0.001 | 1 | 3.8 |
| DCTCP | `spraypoint` | `static-1` | 86.2 ± 3.5 | 0.951 ± 0.005 | 4 | 7.9 |
| DCTCP | `spraypoint` | `mptcp-8-static` | **126.5 ± 6.4** | 0.799 ± 0.027 | 101 | 24.0 |
| DCTCP | `spraypoint` | `static-16` (ceiling) | **237.7 ± 6.5** | 0.926 ± 0.021 | 447 | 14.3 |
| BBR | `spf_ecmp` | `static-1` | 89.5 ± 0.5 | 0.982 ± 0.011 | 254 | 8.5 |
| BBR | `spraypoint` | `static-1` | 84.3 ± 4.8 | 0.979 ± 0.004 | 445 | 15.6 |
| BBR | `spraypoint` | `mptcp-4-ecn-25ms` | **101.0 ± 9.9** | 0.512 ± 0.073 | 129 | 21.3 |
| BBR | `spraypoint` | `mptcp-8-static` | **117.1 ± 10.6** | 0.772 ± 0.049 | 377 | 34.1 |
| BBR | `spraypoint` | `static-16` (ceiling) | **197.2 ± 18.0** | 0.919 ± 0.051 | 8,573 | 40.1 |

### `skewed-permutation` & `all-pairs` (negative control)

| Pattern | CC | Strategy | Treatment | Goodput (Mbps) | Peak Util | Retrans | RTT (ms) |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| `skewed-perm` | CUBIC | `spraypoint` | `static-1` | 218.1 ± 12.0 | 0.870 ± 0.013 | 48 | 7.6 |
| `skewed-perm` | CUBIC | `spraypoint` | `flowcut-ecn-only` | **224.1 ± 2.9** | **0.490 ± 0.019** | 132 | 8.0 |
| `skewed-perm` | CUBIC | `spraypoint` | `flowcut-ecn-25ms` | **225.1 ± 4.1** | **0.481 ± 0.025** | 147 | 8.1 |
| `skewed-perm` | CUBIC | `spraypoint` | `mptcp-8-static` | **245.7 ± 9.4** | 0.685 ± 0.032 | 176 | 20.9 |
| `skewed-perm` | DCTCP | `spraypoint` | `static-1` | 236.7 ± 7.6 | 0.947 ± 0.011 | 54 | 9.5 |
| `skewed-perm` | DCTCP | `spraypoint` | `flowcut-ecn-only` | **232.1 ± 4.9** | **0.482 ± 0.021** | 277 | 9.6 |
| `skewed-perm` | DCTCP | `spraypoint` | `mptcp-8-static` | **244.9 ± 12.2** | 0.713 ± 0.035 | 175 | 22.0 |
| `skewed-perm` | BBR | `spraypoint` | `static-1` | 247.1 ± 12.3 | 0.978 ± 0.005 | 2,395 | 18.9 |
| `skewed-perm` | BBR | `spraypoint` | `flowcut-ecn-only` | **236.2 ± 1.8** | **0.492 ± 0.024** | 1,129 | 11.9 |
| `skewed-perm` | BBR | `spraypoint` | `flowcut-ecn-25ms` | **236.6 ± 4.6** | **0.485 ± 0.024** | **1,068** | **11.3** |
| `all-pairs` | CUBIC | `spf_ecmp` | `flowcut-ecn-only` | **369.8 ± 7.3** | 0.451 ± 0.024 | 2,585 | 38.8 |
| `all-pairs` | CUBIC | `spraypoint` | `flowcut-ecn-only` | 247.1 ± 18.3 | **0.437 ± 0.026** | 1,781 | 55.8 |
| `all-pairs` | BBR | `spf_ecmp` | `flowcut-ecn-only` | **368.0 ± 5.7** | 0.482 ± 0.039 | 3,843 | 132.4 |
| `all-pairs` | BBR | `spraypoint` | `static-1` | 233.8 ± 10.0 | 0.630 ± 0.047 | 7,065 | 168.6 |
| `all-pairs` | BBR | `spraypoint` | `flowcut-ecn-only` | **286.7 ± 8.1** | **0.525 ± 0.006** | **3,119** | 138.7 |

Across the $K = 5$ independent graph-seed means, `flowcut-ecn-only` cuts
`skewed-permutation` between-seed SD to **`±1.8–4.9 Mbps` vs. `±7.6–12.3 Mbps`
on `static-1`** (`1.6×–6.8×` lower—and `±3.0–5.8` vs. `±16.5–25.3 Mbps` pooled
across all 15 ephemeral-port runs), removing hash-polarization variance both
across topology draws and within seeds.

---

## Campaign 2 — Hardware-Budget Topology Showdown (Goodput per Switch & per Cable)

Comparing flat regular expanders against 2-tier Clos and 3-tier Fat-Tree fabrics
on identical per-link rates (`25 Mbit/s` for 16/18 hosts; `15 Mbit/s` for 32
hosts), normalized by total switch count and total fabric cable count (`seed = 1`,
`reps = 2–3`). **Caveats:** `fat-tree k=6` (`45` 6-port switches, `108` internal
links) is populated at **1 host per edge switch (`18` hosts)** rather than a full
54-host pod (`3` hosts/ToR) to match the 16-host traffic scale; and `clos(32,6)`
requires **6 32-port spines** alongside 32 7-port leaves (`384` fabric ports),
whereas `regular/32/6` uses 32 uniform **7-port** switches (`192` fabric ports),
making **`Mbps / Cable` (equivalently `Mbps / fabric port`)** the radix-fair
hardware metric.

### 16–18 Host Fabrics (25 Mbit/s links, `skewed-permutation`, `flowcut-ecn-only` unless noted)

| Fabric | Switches | Cables | Strategy | CC | Goodput (Mbps) | Mbps / Switch | Mbps / Cable | Peak Util |
| :--- | ---: | ---: | :--- | :--- | ---: | ---: | ---: | ---: |
| **`regular/16/6`** | **16** (7p) | **48** | `spraypoint` | BBR / DCTCP | 239.8 / 238.8 | **14.99 / 14.93** | **5.00 / 4.98** | 0.517 / 0.471 |
| **`regular/16/6`** | **16** (7p) | **48** | `spraypoint` | DCTCP (`mptcp-8-ecn-25ms`) | 253.1 | **15.82** | **5.27** | 0.631 |
| **`regular/16/6`** | **16** (7p) | **48** | `spf_ecmp` | DCTCP | 308.6 | **19.29** | **6.43** | 0.920 |
| `clos(16,4)` | 20 (16×5p+4×16p) | 64 (+33%) | `spf_ecmp` | BBR | 346.9 | 17.34 | 5.42 | 0.348 |
| `clos(16,4)` | 20 (16×5p+4×16p) | 64 (+33%) | `spf_ecmp` | DCTCP | 341.7 | 17.09 | 5.34 | 0.319 |
| `clos(16,6)` | 22 (16×7p+6×16p) | 96 (2.0×) | `spf_ecmp` | DCTCP | 349.8 | 15.90 | 3.64 | 0.239 |
| `fat-tree k=6` (**18h = 1/ToR**) | 45 (6p) | 108 (2.25×) | `spf_ecmp` | BBR | 324.4 | **7.21** | **3.00** | 0.454 |
| `fat-tree k=6` (**18h = 1/ToR**) | 45 (6p) | 108 (2.25×) | `spf_ecmp` | CUBIC | 289.8 | **6.44** | **2.68** | 0.499 |

### 32 Host Fabrics (15 Mbit/s links, `skewed-permutation`, `flowcut-ecn-only`)

| Fabric | Switches | Cables | Strategy | CC | Goodput (Mbps) | Mbps / Switch | Mbps / Cable | Peak Util |
| :--- | ---: | ---: | :--- | :--- | ---: | ---: | ---: | ---: |
| **`regular/32/6`** | **32** (7p) | **96** | `spraypoint` | BBR | 244.5 | 7.64 | **2.55** | 0.636 |
| **`regular/32/6`** | **32** (7p) | **96** | `spraypoint` | CUBIC | 227.4 | 7.11 | **2.37** | 0.563 |
| **`regular/32/6`** | **32** (32×7p) | **96** | `spf_ecmp` | BBR | 338.8 | **10.59** | **3.53** | 0.966 |
| `clos(32,6)` | 38 (32×7p+6×**32p**) | 192 (2.0×) | `spf_ecmp` | BBR | 372.7 | 9.81 | 1.94 | 0.290 |
| `clos(32,6)` | 38 (32×7p+6×**32p**) | 192 (2.0×) | `spf_ecmp` | DCTCP | 379.4 | 9.99 | 1.98 | 0.261 |

- At 1-host-per-ToR (`16–18` host) density, unweighted `regular/16/6` delivers
  **2.1–2.2× higher goodput per switch** and **1.7–1.8× higher per cable** than
  `fat-tree k=6` (`2.7–3.0×` per switch and `2.3–2.4×` per cable under `spf_ecmp`),
  and comes within 8% of `clos(16,4)` per cable with 20% fewer switches and 25%
  fewer cables.
- Adding 2 extra spines (`clos(16,4) → clos(16,6)`) doubles cables relative to
  `regular/16/6` with minimal throughput gain (`342 → 350 Mbps`), cutting
  Mbps/cable to `3.3–3.6`.

---

## Campaign 3 — Scale Sweep (`16 → 32 → 64 → 128` Routers, up to `levels=2`)

Link rates were scaled (`25 → 15 → 10 → 10 Mbit/s`) with beefed-up KVMs
(`8 → 8 → 14 → 24 vCPUs`, up to `96 GiB RAM`) so every fabric stayed **link-bound**
(`peak_util = 0.91–0.99` on `static-1`) all the way to 128 Linux routers (384
fabric links, 128 hosts = 256 network namespaces).

### `elephant-pairs` Scaling (Single-Socket MPTCP vs. SPF/ECMP Ceiling & `static-16`)

| Fabric | Rate | SPF Ceiling (Mbps) | SprayPoint `static-1` | SprayPoint `mptcp-8-static` | Speedup vs. SPF | SprayPoint `static-16` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `regular/16/6` (`l=1`, C1 mean) | 25 M | 82.4 (CUBIC) / 89.5 (DCTCP) | 71.4 / 86.2 | **139.6** (CUBIC) / **126.5** (DCTCP) | **1.69× / 1.41×** | 242.4 / 237.7 |
| `regular/32/6` (`l=1`) | 15 M | 52.6 (CUBIC) / 54.0 (DCTCP) | 49.2 / 54.0 | **138.5** (8 retx) / **129.2** (12 retx) | **2.63× / 2.39×** | 167.3 / 175.8 |
| `regular/64/6` (`l=1`) | 10 M | 35.5 (CUBIC) / 36.5 (DCTCP) | 34.3 / 36.2 | **80.8** (1 retx!) / **73.8** (6 retx) | **2.28× / 2.02×** | 80.0 / 74.5 |
| **`regular/128/6` (`l=2`)** | **10 M** | **35.4 (CUBIC) / 36.2 (DCTCP)** | **34.2 / 36.0** | **69.5** (0 retx!) / **87.6** (7 retx!) | **1.96× / 2.42×** | **83.9 / 93.7** |

- At 64 and 128 routers, single-socket `mptcp-8-static` on SprayPoint reaches
  **93%–101% of 16-flow `static-16`** with **0–7 retransmits** (vs. `439–744`
  for `static-16`) and **2.0×–2.4×** the SPF/ECMP single-link ceiling!
- On BBR at 128 routers (`levels=2`), `mptcp-8-static` hit **`71.4 Mbps`**
  (**1.95×** SPF's `36.6 Mbps`), outperforming `static-16` (`56.2 Mbps`).

### `skewed-permutation` Scaling on 64 & 128 Routers (`10 Mbit/s` links)

| Fabric | CC | Strategy | `static-1` (Mbps / Util / RTT) | `flowcut-ecn-only` (Mbps / Util / RTT) | `mptcp-4-ecn-25ms` (Mbps / Util / RTT) |
| :--- | :--- | :--- | ---: | ---: | ---: |
| `regular/64/6` | CUBIC | `spraypoint` | 289.0 / 0.970 / 12.4 ms | 283.0 / **0.685** / 12.2 ms | **348.5** / 0.806 / 26.9 ms |
| `regular/64/6` | DCTCP | `spraypoint` | 276.3 / 0.953 / 15.0 ms | 296.5 / **0.709** / 16.1 ms | **356.5** / 0.819 / 28.7 ms |
| `regular/64/6` | BBR | `spraypoint` | 313.4 / 0.995 / 44.7 ms | 311.2 / **0.751** / **20.9 ms** | 293.6 / 0.834 / 48.0 ms |
| **`regular/128/6` (`l=2`)** | **BBR** | **`spraypoint`** | 403.6 / 0.983 / 74.7 ms | **473.3 (+17.3%) / 0.689 / 31.9 ms** | 336.3 / 0.685 / 133.4 ms |
| **`regular/128/6` (`l=2`)** | **DCTCP** | **`spraypoint`** | 429.8 / 0.896 / 21.3 ms | **441.2 / 0.689 / 22.3 ms** | 345.1 / 0.603 / 58.6 ms |
| **`regular/128/6` (`l=2`)** | **CUBIC** | **`spraypoint`** | 469.0 / 0.851 / 18.0 ms | 435.5 / **0.642** / 17.6 ms | 341.7 / 0.553 / 41.8 ms |
| `regular/128/6` (`l=2`) | BBR | `spf_ecmp` | 625.6 / 0.955 / 45.9 ms | **661.2 / 0.889 / 25.8 ms** | 400.3 / 0.842 / 88.1 ms |

At 128 active hosts, single-flow `flowcut-ecn-only` scales cleanly and cuts peak
utilization and BBR RTT by >2×, whereas multiplying 128 hosts by 4–8 MPTCP
subflows (512–1,024 concurrent subflows) hurts aggregate throughput.

---

## Campaign 4 — Mixed Mice + Elephants Tail FCT & Ring-AllReduce

3 reps/cell, 25 Mbit/s links, `ce=1000us`:
- `tcp-allreduce-ring`: 16-host synchronized 8-round Ring-AllReduce (`512 KB/round`) measuring collective barrier completion time.
- `tcp-mixed-fct`: 64 KB RPC mice (`25 ms` think time) sharing the fabric with 4 saturated background elephants, measuring mice p50/p95/p99 FCT.

### Ring-AllReduce Barrier Time (lower is better)

| Fabric | Strategy | CC | `static-1` (ms / Util / Retx) | `flowcut-ecn-only` / `-25ms` (ms / Util / Retx) | Speedup |
| :--- | :--- | :--- | ---: | ---: | ---: |
| `regular/16/6` | `spraypoint` | **BBR** | 3,945 ms / 0.922 / 2,198 | **2,549 ms** / **0.447** / **574** | **1.55× (-35%)** |
| `regular/16/6` | `spraypoint` | **CUBIC** | 3,887 ms / 0.820 / 41 | **2,677 ms** / **0.473** / 107 | **1.45× (-31%)** |
| `regular/16/6` | `spraypoint` | **DCTCP** | 3,561 ms / 0.924 / 52 | **2,643 ms** / **0.459** / 206 | **1.35× (-26%)** |
| `regular/16/6` | `spf_ecmp` | CUBIC | 1,711 ms / 0.744 / 18 | **1,590 ms** / 0.807 / 159 | **1.08× (-7%)** |
| `clos(16,4)` | `spf_ecmp` | BBR | 1,785 ms / 0.740 / 1,228 | **1,757 ms** / **0.340** / **163** | 1.02× (7.5× fewer retx) |

### Mixed 64 KB RPC Mice + 4 Elephants Tail FCT (lower is better)

| Fabric | Strategy | CC | `static-1` p50/p95/p99 (ms) | `flowcut-ecn-only` p50/p95/p99 (ms) | `mptcp-4-ecn-25ms` p50/p95/p99 (ms) | `mptcp-8-static` p50/p95/p99 (ms) |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| `regular/16/6` | `spraypoint` | **BBR** | 53.0 / 83.6 / **106.1** (3,341 retx) | **46.4 / 67.1 / 76.3 (-28%)** (1,745 retx) | 91.0 / 162.7 / 202.4 | 128.2 / 254.8 / 333.0 |
| `regular/16/6` | `spraypoint` | CUBIC | 45.8 / 77.9 / 103.5 | 46.0 / 85.0 / 106.5 (`0.400` vs `0.713` util) | 70.8 / 136.7 / 170.9 | 170.4 / 332.1 / 434.2 |
| `regular/16/6` | `spraypoint` | DCTCP | 48.1 / 96.2 / 118.2 | **49.3 / 92.7 / 114.1** (`0.424` vs `0.880` util) | 103.9 / 204.5 / 249.8 | 187.5 / 376.8 / 454.9 |
| `clos(16,4)` | `spf_ecmp` | **BBR** | 32.5 / 58.3 / **68.5** (2,705 retx) | **33.8 / 48.6 / 57.3 (-16%)** (1,415 retx) | 75.5 / 162.2 / 286.7 | 97.2 / 243.6 / 327.4 |

**Key takeaway:** FlowCut cuts tail FCT and collective barrier times cleanly,
while applying MPTCP to 64 KB short RPC mice hurts tail latency 2×–4× due to
subflow setup (`MP_JOIN`) and cross-subflow HoL reordering.

---

## Campaign 5 — Mid-Flow Link Failures (`failure-16` & `failure-32`)

9-second flows (`seed = 1`, `reps = 2`); the busiest link is brought down via
`ip link set down` at `t = 3 s` in two modes:
- **`reconv`**: control plane (`spraypointd`) recalculates and reconciles FIBs across all routers immediately.
- **`blackhole`**: link goes down with **no `spraypointd` control-plane reconvergence**—Linux `NETDEV_DOWN` automatically prunes dead local `NHA_OIF` entries on the **two incident switches**, while all **upstream/remote routers remain unreconverged** (creating remote `Pointing` blackholes when an upstream router still forwards toward an incident switch whose table `10001` lost its sole parent for a destination).

| Campaign | CC | Pattern | Treatment | Mode | Avg (Mbps) | 1s Goodput Timeline (Mbps, cut at `t=3s`) |
| :--- | :--- | :--- | :--- | :--- | ---: | :--- |
| `failure-16` (25M) | CUBIC | `elephant-pairs` | `static-1` | `blackhole` | 65.4 | `84,82,84,86, 63,63,65,63,65` (-25% drop on affected pair) |
| `failure-16` (25M) | CUBIC | `elephant-pairs` | `flowcut-ecn-only` | `blackhole` | **72.7** | `80,76,82,82, 76,78,82,78,76` (+11% vs `static-1`) |
| `failure-16` (25M) | CUBIC | `elephant-pairs` | `mptcp-4-ecn-25ms` | `blackhole` | **114.9** | `120,136,107,124, 124,136,143,138,153` (**1.76× `static-1`**) |
| `failure-16` (25M) | CUBIC | `skewed-perm` | `flowcut-ecn-only` | `reconv` | **224.9** | `252,245,260, 229,237,243,237,243,243` (1s blip only) |
| `failure-16` (25M) | DCTCP | `skewed-perm` | `static-1` | `blackhole` | 166.5 | `203,214,214,218, 174,168,168,159,170` |
| `failure-16` (25M) | DCTCP | `skewed-perm` | `flowcut-ecn-25ms` | `blackhole` | **214.0** | `226,245,241,245, 241,240,237,233,233` (+29% vs `static-1`) |
| `failure-32` (15M) | CUBIC | `elephant-pairs` | `static-1` | `blackhole` | 34.9 | `50,52,50,48, 45,40,36,38,36` |
| `failure-32` (15M) | CUBIC | `elephant-pairs` | `flowcut-ecn-25ms` | `blackhole` | **46.6** | `52,59,52,55, 55,52,55,55,55` (+34%, flat; +48% in `reconv`) |
| `failure-32` (15M) | CUBIC | `elephant-pairs` | `mptcp-4-ecn-25ms` | `blackhole` | **96.5** | `113,124,111,126, 122,117,113,96,107` (**2.77× `static-1`**) |
| `failure-32` (15M) | BBR | `skewed-perm` | `flowcut-ecn-only` | `blackhole` | **222.1** | `277,273,271,283, 258,262,266,262,279` (+13% vs `195.8` `static-1`) |

Without `spraypointd` reconvergence across upstream routers, FlowCut recovers
`+11%–34%` where `static-1` hits an unreconverged remote path (and stays within
`-8%` to `+3%` where `static-1` misses it), while CUBIC `mptcp-4-ecn-25ms` hits
`1.76×–2.77×` `static-1` (`mptcp-8` dipped `-29%` on BBR `failure-16`
`elephant-pairs`).

---

## Campaign 6 — AQM (`ce_threshold` × Cooldown × Gap) & High-BDP (`100M` / `250M`)

### AQM Threshold Sweep (`regular/16/6`, 25 Mbit/s, SprayPoint DCTCP)

| AQM Config | `flowcut-ecn-only` `skewed-perm` (Mbps / Util / Retx / RTT) | `flowcut-ecn-cd50` `skewed-perm` (Mbps / Retx / RTT) | `mptcp-8-ecn-only` `elephant-pairs` (Mbps / Retx / RTT) |
| :--- | ---: | ---: | ---: |
| `ce_threshold = 250 us` | 222.0 / 0.408 / **183** / 9.0 ms | **239.8 / 105 / 7.8 ms** | 87.4 / 140 / 78.0 ms |
| `ce_threshold = 500 us` | 220.2 / 0.442 / **177** / 10.1 ms | 236.1 / **106** / 8.3 ms | 111.6 / **102** / **16.9 ms** |
| `ce_threshold = 1000 us` | 225.2 / 0.487 / **251** / 9.3 ms | 239.8 / 231 / 9.0 ms | 107.8 / 134 / 32.4 ms |
| `ce_threshold = 2000 us` | 222.3 / 0.484 / 341 / 10.3 ms | 244.6 / 275 / 10.5 ms | 104.7 / 158 / 62.4 ms |
| Plain `codel` (no `ce_threshold`) | 251.1 / 0.471 / **1,129** / 9.2 ms | 249.0 / **1,112** / 10.8 ms | **68.2** / 206 / **134.4 ms** |

- **Cooldown sweep (`5 / 15 / 50 ms`):** `cd5` (`5 ms`) over-switched and hurt
  goodput across every threshold (`200–219 Mbps` vs. `236–250 Mbps` for
  `cd15–cd50`); **`15–50 ms`** cooldown with **`25–50 ms`** fallback gap is the
  stable optimum (e.g., `ce1000` + `mptcp-8-ecn-50ms` hit `262.3 Mbps` DCTCP on
  `skewed-permutation`).
- **High-BDP (`100 Mbit/s` & `250 Mbit/s`, 14 vCPUs):**
  - At **`100 Mbit/s` (`ce=250us`)**, SprayPoint `flowcut-ecn-only` / `-25ms`
    reached **`459–470 Mbps`** on `skewed-permutation` (`0.26–0.30` peak util
    vs. `0.61–0.72` for `static-1`, `10–13 ms` RTT) and `15–25` retransmits on
    `elephant-pairs`; SPF/ECMP reached `645–656 Mbps`.
  - At **`250 Mbit/s` (`ce=150us`)**, aggregate throughput plateaued near
    `~750 Mbps` (`peak_util = 0.25–0.50`), documenting the software non-GSO
    `veth` per-packet ceiling inside a single KVM guest (`100 Mbit/s` is the
    upper link-bound rate with GSO disabled).

---

## Campaign 7 — Real-Kernel Degree Sweep (`regular/32/{4,6,8}`, 15 Mbit/s)

| Degree (Links) | Strategy | Pattern | CC | `static-1` (Mbps) | `flowcut-ecn-only` (Mbps / Util) | `mptcp-8-static` (Mbps / Retx) | `static-16` (Mbps) |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: |
| `d=4` (64 links) | `spraypoint` | `elephant-pairs` | CUBIC | 48.9 | 49.5 / 0.643 | **104.3** (12 retx) | 116.3 (`2.25×` SPF) |
| `d=6` (96 links) | `spraypoint` | `elephant-pairs` | CUBIC | 49.2 | 50.9 / 0.527 | **138.5** (8 retx) | 167.3 (`3.18×` SPF) |
| `d=8` (128 links) | `spraypoint` | `elephant-pairs` | CUBIC | 49.3 | 49.2 / 0.509 | **155.3** (10 retx) | **226.3 (`4.30×` SPF)** |
| `d=4` (64 links) | `spraypoint` | `skewed-perm` | BBR | 142.3 (`0.792`) | **187.7 (+32%) / 0.774** | 138.4 | 91.9 |
| `d=6` (96 links) | `spraypoint` | `skewed-perm` | BBR | 217.0 (`0.922`) | **244.5 (+13%) / 0.636** | 166.1 | 121.1 |
| `d=8` (128 links) | `spraypoint` | `skewed-perm` | BBR | 230.0 (`0.929`) | **269.4 (+17%) / 0.533** | 187.3 | 171.9 |

Higher radix (`d=4 → 6 → 8`) translates cleanly into real-kernel multipath
capacity: on `elephant-pairs`, `static-16` scales from `2.25× → 3.18× → 4.30×`
SPF/ECMP while single-socket `mptcp-8-static` scales `104.3 → 138.5 → 155.3 Mbps`
with ≤12 retransmits.

---

## Campaign 8 — Weighted SprayPoint (`NHA_GROUP` WCMP: `16:4:1` Hop-Decay vs. `8:1` Shortest-Bias)

Unweighted SprayPoint (`1:1:1:1:1:1`) sends ~83% of first-hop packets on
adjacent pairs onto 2–3 hop detours (`2.33 hops/byte` vs. `1.0`), creating the
`20%–30%` gap on dense `skewed-permutation` / `all-pairs` and `Ring-AllReduce`.
Campaign 8 (`seed = 1`, `reps = 2`; multi-seed $K = 5$ WCMP validation follows in
Campaign 9) installs zero-traffic-matrix Linux `NHA_GROUP` WCMP weights derived
directly from exact `Pointing`-DAG path lengths (`spraypoint_d4`: geometric
`HopDecay { max_weight: 16, decay: 4 }` = `16 : 4 : 1` for `0 / +1 / +2+` extra
hops; `spraypoint_w8`: `ShortestBias { shortest: 8, detour: 1 }`), tested
head-to-head inside the same KVM boots against unweighted `spraypoint` and
`spf_ecmp`.

### Throughput & Hop-Tax Showdown (`campaign-8-wcmp-16` @ 25 Mbit/s & `campaign-8-wcmp-scale-32` @ 15 Mbit/s)

| Fabric & Pattern | CC (Treatment) | Unweighted `spraypoint` | **`spraypoint_d4` (`16:4:1`)** | `spraypoint_w8` (`8:1`) | `spf_ecmp` |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `regular/16/6` `skewed-perm` | CUBIC (`flowcut-ecn-25ms`) | 222.5 (`0.506`) | **282.4 (+27%, `0.582`, 75% gap erased)** | 268.2 (`0.683`) | 302.1 (`0.921`) |
| `regular/16/6` `skewed-perm` | CUBIC (`mptcp-8-ecn-25ms`) | 248.8 (`0.587`) | **292.3 (+17%, `0.630`, beats SPF)** | 286.8 (`0.687`) | 287.3 (`0.769`) |
| `regular/16/6` `skewed-perm` | DCTCP (`flowcut-ecn-25ms`) | 231.5 (`0.465`) | **286.1 (+24%, `0.669`, 73% gap erased)** | 274.6 (`0.653`) | 306.3 (`0.914`) |
| `regular/16/6` `skewed-perm` | BBR (`flowcut-ecn-only`) | 240.0 (`0.549`) | **286.7 (+19%, `0.715`, 86% gap erased)** | **287.4 (+20%)** | 294.1 (`0.921`) |
| `regular/16/6` `all-pairs` | CUBIC (`flowcut-ecn-only`) | 277.4 (`517 MB` TX) | **340.0 (`475 MB` TX, 65% erased)** | **344.2 (+24%, 69% erased)** | 373.7 (`432 MB` TX) |
| `regular/16/6` `all-pairs` | DCTCP (`static-1` / `flowcut`) | 279.1 / 262.3 | **354.0 / 338.6 (+27% / +29%, 74% / 63% erased)** | 331.5 / 323.3 | 379.9 / 383.3 |
| `regular/16/6` `all-pairs` | BBR (`flowcut-ecn-only`) | 322.9 (`613 MB` TX) | **380.8 (`531 MB` TX, 47% erased)** | **384.3 (+19%, 50% erased)** | 446.1 (`501 MB` TX) |
| **`regular/32/6` `skewed-perm`** | **BBR (`flowcut-ecn-only`)** | 252.3 (`527 MB` TX) | **321.0 (+27%, `479 MB` TX, 68% erased)** | 302.6 | 353.3 (`0.947`) |
| **`regular/32/6` `skewed-perm`** | **DCTCP (`flowcut-ecn-only`)** | 237.2 (`454 MB` TX) | **313.6 (+32%, `442 MB` TX, 71% erased)** | 280.8 | 345.6 (`0.929`) |
| **`regular/32/6` `skewed-perm`** | **CUBIC (`flowcut-ecn-only`)** | 227.6 (`446 MB` TX) | **297.1 (+31%, `423 MB` TX, 61% erased)** | 294.6 | 342.3 (`0.926`) |
| `regular/16/6` `elephant-pairs` | DCTCP (`mptcp-8-static`) | 124.2 (`204 MB` TX) | **149.9 (+21%, `1.70×` SPF)** | 140.8 | 88.1 |
| `regular/16/6` `elephant-pairs` | CUBIC (`mptcp-8-static`) | 151.0 (`228 MB` TX) | **153.5 (`1.74×` SPF, `-27%` TX)** | 136.4 | 88.4 |
| `regular/32/6` `elephant-pairs` | CUBIC (`mptcp-8-ecn-25ms` / `static`) | 112.8 / 132.7 | **121.0 (+7%) / 113.5 (-14.5%, `2.20×` SPF, `-41%` TX)** | 109.2 / 113.4 | 51.8 / 51.6 |
| `regular/32/6` `elephant-pairs` | DCTCP (`mptcp-8-static`) | 146.8 (`229 MB` TX) | **112.0 (-23.7%, `2.11×` SPF, `-40%` TX)** | 94.4 | 53.2 |
| `regular/32/6` `elephant-pairs` | BBR (`mptcp-8-static`) | 85.1 | **118.3 (+39%, `2.58×` SPF)** | 111.9 | 45.9 |

- At 32 switches, `regular/32/6` + `spraypoint_d4` (`321.0 Mbps` across 32
  uniform 7-port switches / 96 cables) wins by **`1.72×` per cable** (`3.34`
  vs. `1.94 Mbps/cable`) and reaches per-box parity (`10.03` vs. `9.81
  Mbps/switch`) against 2-tier `clos(32,6)` (32 7-port leaves + 6 32-port
  spines, 192 cables).

### Collective `Ring-AllReduce` & 64 KB Mouse Tail FCT (`campaign-8-wcmp-fct-16`)

| Workload & Metric | CC (Treatment) | Unweighted `spraypoint` | **`spraypoint_d4` (`16:4:1`)** | `spf_ecmp` |
| :--- | :--- | ---: | ---: | ---: |
| `Ring-AllReduce` barrier | CUBIC (`flowcut-ecn-only`) | 2,571 ms (`0.489`) | **2,052 ms (-20%, `0.550`, 62% gap erased)** | 1,730 ms (`0.902`) |
| `Ring-AllReduce` barrier | DCTCP (`flowcut-ecn-only`) | 2,527 ms (`0.455`) | **1,996 ms (-21%, `0.599`, 57% gap erased)** | 1,598 ms (`0.834`) |
| `Ring-AllReduce` barrier | BBR (`flowcut-ecn-only`) | 2,761 ms (`0.498`) | **2,088 ms (-24%, `0.624`, 67% gap erased)** | 1,754 ms (`0.831`) |
| `tcp-mixed-fct` mice p50/p95/p99 | CUBIC (`flowcut-ecn-only`) | 46.5 / 84.8 / 111.0 ms | **34.6 / 64.7 / 84.4 ms (-24% p99)** | 30.0 / 49.1 / 70.4 ms |
| `tcp-mixed-fct` mice p50/p95/p99 | DCTCP (`flowcut-ecn-25ms`*) | 47.0 / 92.1 / 119.0 ms | **36.0 / 77.3 / 93.7 ms (-21% p99)** | 30.7 / 57.4 / 80.1 ms |
| `tcp-mixed-fct` mice p50/p95/p99 | BBR (`flowcut-ecn-25ms`*) | 46.0 / 65.7 / 75.8 ms | **37.5 / 58.9 / 71.3 ms** (`68.3 ms` on `w8`) | 30.8 / 50.5 / 61.4 ms |

*\*Under pure `flowcut-ecn-only` on `tcp-mixed-fct`, DCTCP p99 dropped `114.3 → 97.5 ms` (vs. `80.2 ms` SPF) and BBR p99 dropped `82.2 → 70.3 ms` (vs. `58.7 ms` SPF).*

---

## Campaign 9 — Hop-Class Multiplicity Normalization, $\gamma \in \{2,3,4,6,8,16\}$ Sweep, & 5-Seed Validation

Dividing class budget `252` by hop-class candidate count $c_\Delta$
(`NormalizedHopDecay { class_budget: 252, decay }`) prevents high-radix detour
multiplicity from swamping shortest paths:

- **Cross-radix 32-switch sweep (`campaign-9-sweep-32-d{4,6,8}`, 15 Mbit/s):**
  - At $d = 8$, `spraypoint_nd4` beat unnormalized `d4` by **`+10.7%` DCTCP**
    (`338.7` vs. `306.1 Mbps`, and `+5.3%` over 8-bit unnormalized `u252_d4`'s
    `321.7 Mbps`) and **`+6.8%` CUBIC** (`336.5` vs. `315.1 Mbps`), while
    **`spraypoint_nd8` beat `spf_ecmp` outright** on `skewed-permutation`
    (`357.4` vs. `354.0 Mbps` DCTCP; `350.2` vs. `348.7 Mbps` BBR).
  - At $d = 6$, `spraypoint_nd6` / `nd8` pushed BBR `skewed-permutation` to
    **`338.8–339.3 Mbps`** (`3.53 Mbps/cable` = `1.82×` 2-tier `clos(32,6)` per
    cable, and `10.60 Mbps/switch` = `+8.1%` per box with 7-port switches vs.
    32-port Clos spines).
- **5-seed validation (`campaign-9-seed{1,3,4,5,6}`, $K = 5$ independent graph seeds $\times$ 3 within-seed reps = 15 runs/cell; mean $\pm$ between-seed SD across the 5 seed means):**
  - `spraypoint_nd6` narrowed the `skewed-permutation` (`flowcut-ecn-only`) gap
    vs. `spf_ecmp` to **`-3.5%` BBR** (`306.7 ± 18.1` vs. `317.9 ± 15.8 Mbps`),
    **`-4.3%` DCTCP** (`303.6 ± 15.4` vs. `317.2 ± 15.0 Mbps`), and **`-4.5%`
    CUBIC** (`297.2 ± 16.2` vs. `311.3 ± 12.0 Mbps`), while preserving
    **`1.55×–1.70×`** single-socket `mptcp-8` elephant breakouts (`6.5–8.5 ms` RTT).
- **Collectives & 64 KB mouse p99 FCT (`campaign-9-fct-norm-16`):**
  - Under matched `flowcut-ecn-only`, `nd8` cut `Ring-AllReduce` barriers to
    **`1,737 ms` CUBIC** (vs. `1,646 ms` SPF = `+5.5%`; `1,706` vs. `1,586 ms` =
    `+7.6%` on `flowcut-ecn-25ms`), **`1,702 ms` DCTCP** (vs. `1,614 ms` SPF =
    `+5.5%`), and **`1,754 ms` BBR** (vs. `1,578 ms` SPF = `+11.2%`; `1,761` vs.
    `1,640 ms` = `+7.4%` on `flowcut-ecn-25ms`). `nd6` cut 64 KB mouse p99 FCT
    to **`72.7 ms` CUBIC** (vs. `71.6 ms` SPF) and **`65.3 ms` BBR** (vs. `63.4 ms` SPF).

### Campaign 9A Full Matrix: $\gamma \in \{2, 3, 4, 6, 8, 16\}$ Across $d = 4, 6, 8$ (`32` Switches, `15 Mbit/s`)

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

---

## Campaign 10 — Router-Local Loop-Free Adaptive Decay (`AdaptiveHopDecay`)

Each `spraypointd` daemon polls local `AF_NETLINK` `IFLA_STATS64` byte counters
every `100 ms`, computes local hottest egress $u_{\max}$ and non-$k^*$
flow-conservation ingress ratio $\rho_r = U_{\text{rx,other}} / \max(I_{\text{host}}, 0.55)$,
and updates pre-cached `SPRAY_TABLE` `NHA_GROUP` weights via RCU `PutGroup`
(`NLM_F_REPLACE`, `0` route edits, 100% loop-free without cross-router signaling;
verifying hitless hardware offload on ConnectX eSwitch and SAI switch silicon is
open future work).

- **3-phase non-stationary shift (`campaign-10-adaptive-phaseshift-16`, `Hotspot 0–4s -> Diffuse 4–8s -> Hotspot 8–12s`):**
  - `spraypoint_ad` (`[2..16]`) **beat `spf_ecmp` by `+22%–41%` on multipath
    transports and topped every static strategy (`nd2`, `nd4`, `nd6`, `nd16`,
    unweighted)** across CUBIC (`200.0 Mbps` `mptcp-4`, `199.4 Mbps` `mptcp-8`,
    `271.3 Mbps` `static-16`), DCTCP (`190.8 Mbps` `mptcp-4`, `197.4 Mbps`
    `mptcp-8`, `271.0 Mbps` `static-16`), and BBR (`179.5 Mbps` `mptcp-8`,
    `244.5 Mbps` `static-16`, `171.2 Mbps` `flowcut-ecn-25ms`), matching
    `spf_ecmp` goodput in `P2 Diffuse` (`366.8 vs 366.7` BBR, `404.8 vs 402.9` CUBIC,
    `386.2 vs 385.2` DCTCP) while surging `1.5×–2.2×` on `P1` & `P3` hotspots.
- **32-switch cross-radix scale (`campaign-10-adaptive-32-d{4,6,8}`, zero retuning):**
  - On `regular/32/8`, `spraypoint_ad` beat `nd16` on BBR permutations (`358.0`
    vs. `357.7 Mbps`) *and* beat `nd2` on `mptcp-8` elephants (`114.4` vs.
    `101.4 Mbps`, `2.54×` SPF); on `regular/32/6`, it delivered `341.5 Mbps` BBR
    (`10.67 Mbps/switch`, `1.84×` `clos(32,6)` per cable) + `99.8–127.3 Mbps`
    `mptcp-8` elephants (`2.2×–2.5×` SPF); on `regular/32/4`, it matched `nd16`
    permutations (`269.7` BBR, `255.5` DCTCP) + `96–99 Mbps` elephants (`1.8×–2.0×` SPF).
- **Collectives & mixed mice + elephants (`campaign-10-adaptive-fct-16`):**
  - `spraypoint_ad` beat `spf_ecmp` on CUBIC `Ring-AllReduce` (`1,773` vs.
    `1,824 ms`) and BBR/DCTCP `mptcp-4` (`2,304 vs 2,574 ms` / `2,058 vs 2,108 ms`),
    and beat every static `nd2/4/8` on CUBIC 64 KB mouse p99 FCT (`75.6 ms` at
    `0.693` peak util vs. `0.905` SPF).
- **3-seed validation (`campaign-10-adaptive-seed{1,3,4}`, $K = 3$ independent graph seeds $\times$ 3 within-seed reps = 9 runs/cell; mean $\pm$ between-seed SD across the 3 seed means):**
  - `spraypoint_ad` stayed within **`-2.3%` BBR** (`307.3 ± 10.3` vs.
    `314.4 ± 9.1 Mbps`), **`-3.0%` DCTCP** (`303.1 ± 9.6` vs. `312.5 ± 11.8 Mbps`),
    and **`-3.2%` CUBIC** (`294.1 ± 7.4` vs. `303.9 ± 9.2 Mbps`) of `spf_ecmp`
    on `skewed-permutation` (`403.4 ± 29.8 Mbps` on BBR `all-pairs`, matching
    `nd16`'s `402.6 ± 32.9`), while matching or beating *both* `nd2` and `nd16`
    on `elephant-pairs` `mptcp-8` (`126.6 ± 9.0` BBR = `1.53×` SPF, `157.1 ± 9.0`
    CUBIC = `1.78×` SPF, `138.3 ± 4.3` DCTCP `mptcp-8-ecn-25ms` = `1.60×` SPF,
    `ad12` `159.9 ± 19.9` = `1.80×` SPF).

### Campaign 10 Full Reference Tables

#### Campaign 10A: 12-Second 3-Phase Shift (`Hotspot 0–4s -> Diffuse 4–8s -> Hotspot 8–12s`, `regular/16/6`, 3-rep mean)

| CC & Treatment | **`spraypoint_ad` (`[2..16]`)** (`P1 → P2 → P3` Mbps) | Live Router $\gamma_r$ (`P1 → P2 → P3`) | Static (`nd2` / `nd4` / `nd6` / `nd16`) | Unweighted `spraypoint` | `spf_ecmp` (`P1 → P2 → P3`) | `ad` vs. `spf_ecmp` |
| :--- | :---: | :---: | :---: | :---: | :---: | ---: |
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

#### Campaign 10C: 32-Switch Cross-Radix Scale (`d = 4, 6, 8`, `15 Mbit/s`, 2 reps/cell)

| 32-Switch Fabric & CC | Metric / Workload | Static `nd2` | Static `nd16` | **`spraypoint_ad` (`[2..16]`)** | `spf_ecmp` |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **`regular/32/4` BBR** | `skewed-perm` (`flowcut`) / `elephant` (`static-16`) | `231.6` / `108.0` | `271.0` / `73.9` | **`269.7` / `96.2 Mbps`** | `288.7` / `55.3` |
| **`regular/32/4` CUBIC** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `218.1` / `91.8` | `254.9` / `50.7` | `245.9` / `90.4` (`ad12`: **`255.2 / 92.7`**) | `270.5` / `52.4` |
| **`regular/32/4` DCTCP** | `skewed-perm` (`flowcut`) / `elephant` (`static-16`) | `222.2` / `98.8` | `255.9` / `73.4` | **`255.5` / `98.5 Mbps`** | `269.1` / `54.1` |
| **`regular/32/6` BBR** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `306.8` / `75.0` | `347.4` / `54.6` | **`341.5` / `99.8 Mbps`** | `354.4` / `45.1` |
| **`regular/32/6` CUBIC** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `290.7` / `121.1` | `340.5` / `61.9` | **`321.9` / `110.8 Mbps`** (`ad12`: `328.2`) | `338.5` / `51.6` |
| **`regular/32/6` DCTCP** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `295.1` / `135.5` | `343.4` / `68.1` | **`335.9` / `127.3 Mbps`** | `344.1` / `51.4` |
| **`regular/32/8` BBR** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `323.2` / `101.4` | `357.7` / `76.1` | **`358.0` / `114.4 Mbps`** | `362.2` / `45.1` |
| **`regular/32/8` CUBIC** | `skewed-perm` (`flowcut`) / `elephant` (`mptcp-8-static`) | `312.8` / `123.8` | `350.8` / `73.9` | `339.1` / **`126.5`** (`ad12`: `344.8` / **`135.1`**) | `348.6` / `52.5` |
| **`regular/32/8` DCTCP** | `skewed-perm` (`static-1` / `flowcut`) / `elephant` (`mptcp-8`) | `305.8` / `312.6` / `132.1` | `351.5` / `361.7` / `67.0` | `350.6` / `338.8` / `129.7` (`ad12`: **`360.3 / 134.0`**) | `329.5` / `358.9` / `52.5` |

#### Campaign 10D & 10B: Mixed FCT, `Ring-AllReduce`, and $K = 3$ Multi-Seed (`regular/16/6`, 25 Mbit/s)

| Workload & Metric | CC | Static `nd2` | Static `nd4` | Static `nd8` / `nd16` | **`spraypoint_ad` (`[2..16]`)** | `spf_ecmp` |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `Ring-AllReduce` (`flowcut-ecn-25ms`) | CUBIC | `2,145 ms` | `1,891 ms` | `1,753 ms` (`nd8`) | `1,773 ms` (`0.752` util) | `1,824 ms` (`0.863`) |
| `Ring-AllReduce` (`flowcut-ecn-25ms`) | DCTCP | `2,193 ms` | `1,861 ms` | `1,792 ms` (`nd8`) | `1,652 ms` (`0.764` util) | **`1,563 ms`** (`0.819`) |
| `Ring-AllReduce` (`flowcut-ecn-only`) | BBR | `2,144 ms` | `2,106 ms` | `1,762 ms` (`nd8`) | `1,746 ms` (`0.849` util) | **`1,687 ms`** (`0.775`) |
| `Ring-AllReduce` (`mptcp-4-ecn-25ms`) | BBR / DCTCP | `2,679` / `2,634` | `2,444` / `2,328` | `2,351` / `2,168` (`nd8`) | **`2,304` / `2,058 ms`** | `2,574` / `2,108` |
| `tcp-mixed-fct` 64 KB mice p99 (`ecn-only`) | CUBIC | `97.1 ms` | `84.1 ms` | `77.0 ms` (`nd8`) | `75.6 ms` (`0.693` util) | **`65.5 ms`** (`0.905`) |
| `tcp-mixed-fct` 64 KB mice p99 (`ecn-only`) | BBR | `75.0 ms` | `70.1 ms` | `64.0 ms` (`nd8`) | `64.2 ms` (`0.785` util) | **`58.0 ms`** (`0.965`) |
| `tcp-mixed-fct` 64 KB mice p99 (`ecn-25ms`) | DCTCP | `103.2 ms` | `92.5 ms` | `84.4 ms` (`nd8`) | `88.7 ms` (`0.763` util) | **`81.6 ms`** (`0.928`) |
| $K=3$ seeds `skewed-perm` (`ecn-only`) | BBR | `268.9 ± 5.8` | — | `308.4 ± 9.8` (`nd16`) | `307.3 ± 10.3 Mbps` | **`314.4 ± 9.1`** |
| $K=3$ seeds `all-pairs` (`ecn-only`) | BBR | `350.7 ± 29.3` | — | `402.6 ± 32.9` (`nd16`) | `403.4 ± 29.8 Mbps` | **`422.5 ± 43.6`** |
| $K=3$ seeds `elephant-pairs` (`mptcp-8-static`) | BBR | `122.2 ± 10.6` | — | `104.9 ± 7.7` (`nd16`) | **`126.6 ± 9.0 Mbps`** | `82.6 ± 1.1` |
| $K=3$ seeds `skewed-perm` (`ecn-25ms`) | CUBIC | `257.5 ± 8.3` | — | `299.4 ± 6.1` (`nd16`) | `294.1 ± 7.4 Mbps` | **`303.9 ± 9.2`** |
| $K=3$ seeds `elephant-pairs` (`mptcp-8-static`) | CUBIC | `156.7 ± 14.4` | — | `119.7 ± 5.7` (`nd16`) | **`157.1 ± 9.0 Mbps`** | `88.5 ± 0.2` |
| $K=3$ seeds `skewed-perm` (`ecn-only`) | DCTCP | `271.5 ± 8.6` | — | `308.5 ± 10.6` (`nd16`) | `303.1 ± 9.6 Mbps` | **`312.5 ± 11.8`** |
| $K=3$ seeds `elephant-pairs` (`mptcp-8-ecn-25ms` / `static`) | DCTCP | `122.5` / `154.1` | — | `116.3` / `108.0` (`nd16`) | **`138.3 ± 4.3`** / `152.3 ± 4.4` (`ad12`: **`159.9`**) | `86.6` / `88.9` |

---

## Campaign 11 — IBTA RoCEv2 (`rdma_rxe` on Linux `7.3.7`), Multi-QP Striping & Pure Collision-Escape

Bumping the KVM kernel to **Linux `7.3.7`** (`rdma-core 65.0`, exclusive-netns
`rdma_rxe` moved per-host via `rdma dev set rxe_hX netns hX`) and pairing
`spraypoint-roce-bench` (`IBV_QPT_RC` RDMA Write / Send-Recv) with IBTA `BTH` +
`AETH` parsing and ICRC-invariant `BTH.BECN` echoing in `flowlet.bpf.c`
isolated the strict in-order IBTA RC Go-Back-N boundary over lossy ECN-marked
expanders (hardware ConnectX DCQCN and ConnectX-7 DDP / UEC out-of-order
placement remain open physical-testbed work):

- **3-seed RoCEv2 matrix (`campaign-11-roce-seed{1,3,4}`, $K = 3$ independent graph seeds $\times$ 3 within-seed reps = 9 runs/cell; mean $\pm$ between-seed SD across the 3 seed means) & 32-switch scale (`campaign-11-roce-32-d6`, 15 Mbit/s):**
  - **Packet spraying collapses Go-Back-N:** `roce-1qp-per-packet` drops
    `elephant-pairs` to **`1.0 ± 0.0 Mbps` (`spraypoint`), `3.1 ± 1.2 Mbps`
    (`nd4`), `7.5 ± 2.9 Mbps` (`ad`)** (`91%–99%` loss vs. `72.7–85.0 Mbps`
    static) and `skewed-permutation` to **`3.9–13.6 Mbps`**.
  - **Multi-QP (`4–8 QP`) turns `spf_ecmp`'s self-collapse into `2.3×–4.0×`
    breakouts and `#1` permutation goodput:** On `elephant-pairs`, adding QPs
    degrades `spf_ecmp` (`84.7 → 78.4 → 61.4 ± 0.3 Mbps` at 16r; `51.5 → 40.9 →
    30.6 ± 0.4 Mbps` at 32r, `-41%`), whereas `spraypoint_ad` reaches
    **`130.8 ± 13.7` (`4qp`) / `142.1 ± 10.9 Mbps` (`8qp`, `2.31×` SPF)** at
    16r (`spraypoint`: **`165.3 ± 11.6 Mbps`, `2.69×`**) and **`99.4 ± 0.6` /
    `114.0 ± 1.0 Mbps` (`3.73×` SPF; `spraypoint` `121.2 ± 0.9 Mbps`, `3.96×`)**
    at 32r. On `skewed-permutation`, **`spraypoint_ad` + `roce-4qp-static`
    (`356.3 ± 15.6 Mbps`) beats `spf_ecmp` (`346.9 ± 15.0 Mbps`)** at 16r and
    matches within `0.2%` at 32r (`337.6` vs. `338.4 Mbps`).
  - **Low-frequency collision-escape (`roce-{1,4,8}qp-escape`, `gap = 0, cd = 50 ms`):**
    Eliminating idle-gap re-rolls lifted `1 QP` goodput over `flowcut-cnp` by
    **`+48%–53%` on `elephant-pairs`** (`51.4 → 75.9 ± 0.3 Mbps` `ad`) and
    **`+25%–27%` on `skewed-permutation`** (`184.6 → 233.5 ± 4.9 Mbps` `ad`),
    cut `1 QP` between-seed SD **7×** vs. `1qp-static` (`± 34.6 → ± 4.9 Mbps`),
    and cut 32-switch NAKs **33%** (`1,730 → 1,166`), while pinned `4qp-static`
    remained `14%–17%` ahead of `4qp-escape` on pure continuous bulk writes.
- **Collectives, 64 KB RPC mice + elephants, and 12s 3-phase shifts (`campaign-11-roce-fct-16`, 3 reps/cell):**
  - **`Ring-AllReduce`:** `per-packet` timed out (`0.0–0.6 Mbps`), whereas
    `1qp-escape` beat `1qp-static` across all SprayPoint variants (`51.4 → 59.0
    Mbps` / `5,788 ms` `ad`; `47.3 → 66.2 Mbps` / `5,793 ms` `spraypoint`), and
    `4–8 QPs + escape` cut barriers to **`5,326 ms` (`95.8 Mbps`, `spraypoint`
    `8qp-escape`)**, **`5,568 ms` (`90.6 Mbps`, `nd4`)**, and **`5,725 ms`
    (`83.1 Mbps`, `ad` `4qp-escape`)** vs. `5,773–6,034 ms` on `spf_ecmp`.
  - **`roce-mixed-fct` (`64 KB` RPC mice + elephants):** `1qp-escape` (`0` gap
    switches) kept `spraypoint_ad` mouse `p50` at `22.9 ms` (`-12%` p95, `-9%`
    p99; `-29%` p99 on `spraypoint`), and **`spraypoint_ad` + `8qp-escape`
    delivered `#1` mixed goodput (`188.7 Mbps`) and `#1` mouse p99 FCT
    (`166.5 ms` vs. `175.1–215.6 ms` on `spf_ecmp`)**.
  - **12s 3-phase shift (`Hotspot 0–4s -> Diffuse 4–8s -> Hotspot 8–12s`):**
    `spraypoint_ad` beat `spf_ecmp` and every static strategy on both `4qp`
    (`202.3 Mbps` `escape` / `207.9 Mbps` `flowcut-cnp` vs. `170.0 Mbps` SPF —
    `+64%–68%` in hotspot phases while matching `346–354 vs 352 Mbps` diffuse)
    and `8qp-escape` (`187.4` vs. `142.0 Mbps` SPF, `+32.0%`).

### Campaign 11 Full RoCEv2 Reference Tables

#### Multi-Seed Throughput ($K = 3$, `regular/16/6` @ 25M) and 32-Switch Scale (`regular/32/6` @ 15M)

| Pattern & Fabric | Treatment | `spf_ecmp` | Unweighted `spraypoint` | `spraypoint_nd4` | **`spraypoint_ad` (`[2..16]`)** |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `16r` `elephant-pairs` ($K=3$) | `roce-1qp-per-packet` | `37.0 ± 1.4` | `1.0 ± 0.0` | `3.1 ± 1.2` | `7.5 ± 2.9` |
| `16r` `elephant-pairs` ($K=3$) | `roce-1qp-flowcut-cnp` | `52.2 ± 0.1` | `42.5 ± 0.9` | `50.8 ± 0.7` | `51.4 ± 0.7` |
| `16r` `elephant-pairs` ($K=3$) | `roce-1qp-escape` | **`79.9 ± 0.3`** | `60.9 ± 2.3` | `77.6 ± 0.9` | `75.9 ± 0.3` |
| `16r` `elephant-pairs` ($K=3$) | `roce-1qp-static` | `84.7 ± 0.7` | `72.7 ± 11.9` | **`85.0 ± 1.0`** | `83.8 ± 1.7` |
| `16r` `elephant-pairs` ($K=3$) | `roce-4qp-static` | `78.4 ± 0.4` | **`147.4 ± 21.9`** | `101.9 ± 6.9` (`108.9` esc) | `130.8 ± 13.7` |
| `16r` `elephant-pairs` ($K=3$) | `roce-8qp-static` | `61.4 ± 0.3` | **`165.3 ± 11.6`** | `100.1 ± 4.6` (`103.7` esc) | `142.1 ± 10.9` |
| `16r` `skewed-perm` ($K=3$) | `roce-1qp-flowcut-cnp` | `193.1 ± 4.8` | `132.7 ± 1.3` | `174.7 ± 3.0` | `184.6 ± 4.3` |
| `16r` `skewed-perm` ($K=3$) | `roce-1qp-escape` | **`242.3 ± 9.2`** | `162.0 ± 3.5` | `218.5 ± 6.3` | `233.5 ± 4.9` |
| `16r` `skewed-perm` ($K=3$) | `roce-1qp-static` | `261.5 ± 38.0` | `195.1 ± 27.4` | **`266.6 ± 32.9`** | `259.5 ± 34.6` |
| `16r` `skewed-perm` ($K=3$) | `roce-4qp-escape` | **`313.5 ± 7.4`** | `249.6 ± 2.8` | `304.7 ± 4.6` | `307.2 ± 8.2` |
| `16r` `skewed-perm` ($K=3$) | `roce-4qp-static` | `346.9 ± 15.0` | `281.9 ± 10.4` | `340.9 ± 29.9` | **`356.3 ± 15.6`** |
| `16r` `all-pairs` ($K=3$) | `roce-1qp-static` / `escape` | **`376.7` / `317.1`** | `206.4` / `198.3` | `309.7` / `285.0` | `325.6` / `286.9` |
| `32r` `elephant-pairs` (`15M`) | `roce-1qp` / `4qp` / `8qp-static` | `51.5` / `40.9` / `30.6` | `48.5` / `107.3` / **`121.2`** | `51.4` / `87.5` / `102.5` | `51.0` / `99.4` / `114.0` |
| `32r` `skewed-perm` (`15M`) | `roce-1qp-escape` / `4qp-static` | `278.4` / **`338.4`** | `161.6` / `263.9` | `250.3` / `322.1` | `267.6` / `337.6` |

#### Campaign 11C: `Ring-AllReduce`, Mixed 64 KB RPC Mice, and 12s Phase Shifts (`regular/16/6`, 3-rep mean)

| Workload & Metric | Treatment | `spf_ecmp` | Unweighted `spraypoint` | `spraypoint_nd4` | **`spraypoint_ad` (`[2..16]`)** |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `Ring-AllReduce` goodput / barrier | `roce-1qp-per-packet` | `36.2` / `7,003 ms` | `0.0` / `7,008 ms` | `0.6` / `7,007 ms` | `11.7` / `7,004 ms` |
| `Ring-AllReduce` goodput / barrier | `roce-1qp-static` | `55.8` / `5,834 ms` | `47.3` / `6,304 ms` | **`65.1` / `5,818 ms`** | `51.4` / `6,038 ms` |
| `Ring-AllReduce` goodput / barrier | `roce-1qp-escape` | `58.0` / `5,835 ms` | `66.2` / `5,793 ms` | **`63.9` / `5,678 ms`** | `59.0` / `5,788 ms` |
| `Ring-AllReduce` goodput / barrier | `roce-4qp-static` | `69.1` / `5,988 ms` | **`88.4` / `5,474 ms`** | `85.2` / `5,640 ms` | `77.9` / `5,873 ms` |
| `Ring-AllReduce` goodput / barrier | `roce-4qp-escape` | `76.1` / `5,773 ms` | `82.6` / `5,686 ms` | **`86.4` / `5,693 ms`** | `83.1` / `5,725 ms` |
| `Ring-AllReduce` goodput / barrier | `roce-8qp-escape` | `75.9` / `5,887 ms` | **`95.8` / `5,326 ms`** | `90.6` / `5,568 ms` | `83.2` / `5,854 ms` |
| `roce-mixed-fct` goodput & mice p50/p99 | `roce-1qp-per-packet` | `64.3` (`30.4 / 1465 ms`) | `3.7` (`2162 / 2732 ms`) | `7.6` (`1065 / 2082 ms`) | `15.5` (`435 / 1916 ms`) |
| `roce-mixed-fct` goodput & mice p50/p99 | `roce-1qp-static` | **`199.0`** (`22.5 / 198.9 ms`) | `136.8` (`26.6 / 404.3 ms`) | `171.4` (`24.5 / 236.2 ms`) | `175.1` (`23.5 / 217.1 ms`) |
| `roce-mixed-fct` goodput & mice p50/p99 | `roce-1qp-escape` | **`183.6`** (`22.5 / 180.7 ms`) | `117.3` (`33.8 / 289.0 ms`) | `151.3` (`24.5 / 227.1 ms`) | `168.9` (`22.9 / 198.4 ms`) |
| `roce-mixed-fct` goodput & mice p50/p99 | `roce-4qp-static` | `150.7` (`86.9 / 208.5 ms`) | **`188.2`** (`35.9 / 190.1 ms`) | `179.8` (`57.3 / 198.4 ms`) | `185.2` (`38.3 / 179.9 ms`) |
| `roce-mixed-fct` goodput & mice p50/p99 | `roce-8qp-escape` | `159.3` (`32.0 / 175.1 ms`) | `187.7` (`37.5 / 182.4 ms`) | `186.6` (`30.9 / 170.4 ms`) | **`188.7` (`34.5 / 166.5 ms`)** |
| `12s Phase-Shift` (`P1 / P2 / P3` Mbps) | `roce-4qp-escape` (`0` gap) | `170.0` (`78.7 / 352.6 / 78.7`) | `190.5` (`134.3 / 296.6 / 140.5`) | `187.9` (`108.1 / 347.5 / 108.0`) | **`202.3`** (`128.9 / 346.0 / 131.9`) |
| `12s Phase-Shift` (`P1 / P2 / P3` Mbps) | `roce-4qp-flowcut-cnp` | `170.0` (`79.1 / 352.3 / 78.6`) | `188.6` (`136.5 / 287.6 / 141.7`) | `194.0` (`116.4 / 350.2 / 115.3`) | **`207.9`** (`133.1 / 354.1 / 136.4`) |
| `12s Phase-Shift` (`P1 / P2 / P3` Mbps) | `roce-8qp-escape` (`0` gap) | `142.0` (`65.1 / 296.1 / 64.6`) | **`200.5`** (`148.6 / 289.3 / 163.7`) | `165.3` (`103.2 / 292.8 / 99.9`) | `187.4` (`128.6 / 300.9 / 132.6`) |

---

## Campaign 12 (Mega-Scale Infrastructure & 5 / 5 Smokes) & Campaign 13 — Same-Cable & CapEx RoCEv2 Showdown (`8` & `16` Hosts, 16 / 16 PASSED)

Campaign 12 introduced sub-quantum detour pruning (`prune_subquantum` /
`spraypoint_adp`, dropping `NHA_GROUP` members whose unrounded share falls below
half a bucket quantum so sparse `regular(N, 4..8)` graphs up to `256` switches
stay Shortest-Path-pure at rest), batched `ip -batch` / `tc -batch` + threaded
namespace bringup, and synchronized sharded `roce-moe-alltoall` (`moe-8` hot
experts). All 5 Campaign 12 KVM smoke VMs (`vm-flowlet-smoke`,
`campaign-12-smoke-radix-moe`, `campaign-12-smoke-levels2`,
`campaign-12-smoke-scale-64`, `campaign-12-smoke-clos`) passed on Linux `7.3.7` +
software `rdma_rxe`.

Campaign 13 (`campaign-roce-isocost` + `campaign-roce-physring`, 16 VMs, `832`
Linux `7.3.7` software `rdma_rxe` KVM cells, 2 interleaved reps/cell, `25 Mbit/s`
links, `1 ms` hop delay, `64 KB` tail-drop + `fq_codel ce_threshold = 1000 us`)
evaluated two distinct comparisons on `8` and `16` hosts:

1. **Same-cable physical comparison (primary, price-invariant):** `clos(H, k)`
   vs. `regular(H, 2k)` at identical fabric cables ($Hk$), transceivers ($2Hk$),
   and active ports ($H + 2Hk$), plus a 4-port 3-tier `fat-tree k=4` baseline.
2. **Illustrative CapEx normalization (secondary, price-dependent):** Modular
   (`$2.0k/sw + $0.4k/port + $1.6k/cable + $0.4k/host`) and Uniform-Box
   (`$8.0k/sw + $1.6k/cable + $0.4k/host`). Cheaper copper DACs or LPO optics
   increase how many extra cables saved spine boxes can buy; pricier long-reach
   optics reduce that cable headroom. All `goodput/$` ratios below divide
   **measured wall-clock goodput (`Mbps`)** by Uniform-Box CapEx (`(SP Mbps / SP
   Box $) / (Clos Mbps / Clos Box $)`).

### Same-Cable Identity, Port Counts, & Illustrative 400G CapEx

| Budget Tier | Fabric | Switches (Spines) | Ports / Switch | Cables (`2×` Optics) | Active Ports | Modular CapEx (`$k`) | Uniform-Box CapEx (`$k`) |
| :--- | :--- | ---: | :--- | ---: | ---: | ---: | ---: |
| `8h / 16L` | `regular(8,4)` | `8 (0)` | `5p (1 host + 4 fab)` | `16 (32)` | `40` | `$60.8k` | `$92.8k` |
| `8h / 16L` | `clos(8,2)` | `10 (2)` | `3p leaf / 8p spine` | `16 (32)` | `40` | `$64.8k` | `$108.8k` |
| `8h / 24L` | `regular(8,6)` | `8 (0)` | `7p (1 host + 6 fab)` | `24 (48)` | `56` | `$80.0k` | `$105.6k` |
| `8h / 24L` | `clos(8,3)` | `11 (3)` | `4p leaf / 8p spine` | `24 (48)` | `56` | `$86.0k` | `$129.6k` |
| `8h / 32L (3-tier)` | `fat-tree k=4` | `20 (12)` | `4p (edge 3, agg/core 4)` | `32 (64)` | `72` | `$123.2k` | `$214.4k` |
| `16h / 32L` | `regular(16,4)` | `16 (0)` | `5p (1 host + 4 fab)` | `32 (64)` | `80` | `$121.6k` | `$185.6k` |
| `16h / 32L` | `clos(16,2)` | `18 (2)` | `3p leaf / 16p spine` | `32 (64)` | `80` | `$125.6k` | `$201.6k` |
| `16h / 48L` | `regular(16,6)` | `16 (0)` | `7p (1 host + 6 fab)` | `48 (96)` | `112` | `$160.0k` | `$211.2k` |
| `16h / 48L` | `clos(16,3)` | `19 (3)` | `4p leaf / 16p spine` | `48 (96)` | `112` | `$166.0k` | `$235.2k` |
| `16h / 64L` | `regular(16,8)` | `16 (0)` | `9p (1 host + 8 fab)` | `64 (128)` | `144` | `$198.4k` | `$236.8k` |
| `16h / 64L` | `clos(16,4)` | `20 (4)` | `5p leaf / 16p spine` | `64 (128)` | `144` | `$206.4k` | `$268.8k` |

### Key Empirical Findings (`832` Linux `7.3.7` Software `rdma_rxe` KVM Cells, `n = 2` Interleaved Repeats)

*(Host-to-rack-switch `veth` attachments are unshaped to model aggregate rack
injection, while switch-to-switch fabric links are shaped at `25 Mbit/s`, `1 ms`
delay, `64 KB` tail-drop + `fq_codel ce_threshold = 1000 us`.)*

1. **Three-way same-cable centerpiece at `16h / 64L` (`regular(16,8)` vs.
   `clos(16,4)`, `n = 2` `[r0, r1]`):**
   - **Routing gain (`elephant-4`, `4qp-static`):** `spraypoint_adp` achieves
     **`113.1 Mbps` `[116.2, 110.0]`** vs. **`63.3 Mbps` `[64.7, 61.9]`** on
     `regular(16,8)` `spf_ecmp` (**`+79%` non-overlapping routing uplift**),
     overlapping `clos(16,4)` (`108.2 Mbps` `[98.8, 117.7]`, **`1.19×`
     goodput/$**; `1qp-static` `74.9` `[73.7, 76.1]` vs. Clos `68.7` `[65.7,
     71.8]`).
   - **Mesh-topology gain (`moe-8`, `8qp-escape`):** Mesh `spf_ecmp` has the
     lowest observed barrier at **`1,224 ms` `[1,209, 1,238]`** (`162.4 Mbps`),
     followed by `spraypoint_adp` at **`1,249 ms` `[1,244, 1,254]`** (`154.4
     Mbps`, **`1.17×` goodput/$**) and `clos(16,4)` at **`1,312 ms` `[1,311,
     1,313]`** (`149.2 Mbps`)—the flat mesh beats Clos under either routing
     policy (`0` repeat overlap).
   - **Claim boundary (`Ring-AllReduce` & `4qp` shuffles):** On `Ring-AllReduce`,
     `spraypoint_adp` improves over `regular(16,8)` `spf_ecmp` (`2,001` `[1,850,
     2,152]` vs. `2,224 ms` `[2,519, 1,929]` on `1qp`; **`2,728` `[2,735, 2,722]`
     vs. `3,942 ms` `[4,331, 3,552]`** on `4qp-static`), while `clos(16,4)`
     still finishes first (`1,896 ms` `[2,050, 1,742]` `1qp`; `2,198 ms` `[2,315,
     2,082]` `4qp-static`) and holds a `5%` raw edge on `4qp-static`
     `skewed-permutation` (`331.7` `[336.2, 327.2]` vs. `314.7 Mbps` `[324.7,
     304.8]`, `1.08×` SP goodput/$). `1qp`/`8qp-escape` shuffles and `4qp-static`
     `mixed-fct` (`174.3` `[159.4, 189.2]` vs. `167.1 Mbps` `[176.7, 157.5]`,
     `p99 191.6` vs. `187.9 ms`) overlap across `n = 2` repeats.
2. **Sharded `MoE-8 All-to-All` across all 5 same-cable tiers & qualified fan-in
   hypothesis:**
   - Across all 5 cable budgets, the flat mesh achieves a lower observed `MoE-8`
     barrier than same-cable Clos (`8h/16L` `8qp-esc` SP `1,129` `[1,060, 1,198]`
     vs. Clos `1,512 ms` `[1,471, 1,553]`, `1.47×` goodput/$; `8h/24L` `4qp` SP
     `1,016` `[1,026, 1,006]` vs. `1,450 ms` `[1,546, 1,354]`, `1.66×/$`, and
     `8qp-esc` Mesh ECMP `870` `[824, 915]` / SP `881` `[820, 942]` vs. Clos
     `1,166 ms`; `16h/32L` `1qp` Mesh ECMP `2,141` / SP `2,290` vs. Clos
     `2,750 ms` and `4qp` SP `1,851` `[1,890, 1,812]` vs. `2,000 ms` `[2,071,
     1,929]`; `16h/48L` `8qp-esc` SP `1,356` `[1,255, 1,457]` vs. `1,462 ms`
     `[1,522, 1,402]`; `16h/64L` `8qp-esc` `1,224` / `1,249` vs. `1,312 ms`).
     Because host `veth` ports are unshaped, doubling rack-facing fabric links
     (`2k` vs. `k` `25 Mbit/s` links) doubles the rack-ingress capacity ceiling,
     making hot-expert fan-in a plausible explanation (cell-level link counters
     average over the `4.5 s` window rather than isolating sub-round downlink
     saturation).
3. **Sparse `d = 4` (`16h/32L`) & single-variable 1-hop `physical-ring`
   experiment (`Campaign 13D`):**
   - On `regular(16,4)` (`seed = 1`), wiring-blind `0→1→…→15` `Ring-AllReduce`
     trails `clos(16,2)` (`3,516–4,886 ms` vs. `2,225–2,673 ms`). Changing *only*
     the rank order to the verified 1-hop Hamiltonian cycle
     `0→3→4→6→1→14→8→7→11→9→15→12→13→5→2→10→0` (`campaign-13-physring-sp-16-d4`;
     note stock Ethernet `NCCL` requires explicit rank placement) cuts fabric hop
     work roughly in half across all four tested rows (`112 → 56 MB`, `136 →
     67 MB`, `165 → 79 MB`, `152 → 76 MB`) and **closes `76%–89%` of the
     original barrier-time gap** (`spf_ecmp` `1qp` `4,354 → 2,464 ms` `[2,294,
     2,635]` = `89%` closed; `spf_ecmp` `4qp` `3,516 → 2,855 ms` = `78%` closed;
     `spraypoint_adp` `4qp-escape` `4,886 → 2,940 ms` `[2,892, 2,988]` = `76%`
     closed; `spraypoint_adp` `4qp-static` `4,782 → 2,954 ms` = `87%` closed),
     while `clos(16,2)` still retains a **`7%–27%` lead** (`2,225` / `2,673` /
     `2,318` / `2,673 ms`, with `4qp-escape` `2,940` vs. `2,318 ms` = `+27%`
     longer).
4. **Secondary multi-variable comparisons (`~$236k` equal-spend & `1`-host/rack
   4-port `fat-tree k=4`):**
   - **Illustrative equal-spend (`~$236k` under `$8k/box + $1.6k/cable`):**
     `regular(16,8)` (`64` cables, `$236.8k`) leads `clos(16,3)` (`48` cables,
     `$235.2k`) on `4qp` `elephant-4` (`113.1` vs. `105.9 Mbps`) and `moe-8`
     (`1,249` vs. `1,462 ms`), while `clos(16,3)` retains `4qp` shuffles (`337.7`
     vs. `314.7 Mbps`) and `1qp` rings (`1,684` vs. `2,001 ms`).
   - **4-port 3-tier `fat-tree k=4` (`20` 4p switches, `32` cables, `$214.4k`
     box, forced to 3 tiers specifically by our `1`-host-per-rack-switch pod
     assumption; varies switch radix, cable count, and topology together):**
     5-port `regular(8,4)` (`8`×5p, `16` cables, `$92.8k` box) achieves `1.65×`
     faster `MoE-8` (`3.41×` goodput/$), `1.69×` shuffle (`3.90×/$`), and `-15%`
     mouse `p99` (`257.6` vs. `303.8 ms`), while 7-port `regular(8,6)` (`8`×7p,
     `24` cables, `$105.6k` box) reaches `2.12×` faster `MoE-8` (`3.71×/$`),
     `2.13×` shuffle (`4.32×/$`), and `-31%` mouse `p99` (`210.9 ms`).

### Campaign 13 Full Per-Repeat Reference Tables (`n = 2` Interleaved `[r0, r1]`)

#### Three-Way Comparison on `16` Racks, `64` Cables (`regular(16,8)` vs. `clos(16,4)`)

| Workload on `16` Racks, `64` Cables (`n = 2` `[r0, r1]`) | Mesh `SPF-ECMP` (`regular(16,8)`) | SprayPoint (`regular(16,8)`) | Leaf-Spine (`clos(16,4)`) |
| :--- | :--- | :--- | :--- |
| **Elephants, `4` static QPs** | `63.3 Mbps` `[64.7, 61.9]` | **`113.1 Mbps` `[116.2, 110.0]`** | `108.2 Mbps` `[98.8, 117.7]` |
| **Elephants, `1` static QP** | **`78.4 Mbps` `[78.7, 78.0]`** | `74.9 Mbps` `[73.7, 76.1]` | `68.7 Mbps` `[65.7, 71.8]` |
| **`MoE-8`, `8` QPs + escape** | **`1,224 ms` `[1,209, 1,238]`** (`162.4M`) | `1,249 ms` `[1,244, 1,254]` (`154.4M`) | `1,312 ms` `[1,311, 1,313]` (`149.2M`) |
| **Ring, `1` static QP** | `2,224 ms` `[2,519, 1,929]` (`108.3M`) | `2,001 ms` `[1,850, 2,152]` (`117.6M`) | **`1,896 ms` `[2,050, 1,742]`** (`123.2M`) |
| **Ring, `4` static QPs** | `3,942 ms` `[4,331, 3,552]` (`62.9M`) | `2,728 ms` `[2,735, 2,722]` (`88.2M`) | **`2,198 ms` `[2,315, 2,082]`** (`107.5M`) |
| **Skewed shuffle, `4` static QPs** | `307.4 Mbps` `[343.1, 271.7]` | `314.7 Mbps` `[324.7, 304.8]` | **`331.7 Mbps` `[336.2, 327.2]`** |
| **Skewed shuffle, `1` static / `8` esc.** | `286.9` `[305, 269]` / `241.7` `[254, 230]` | `271.4` `[300, 243]` / `241.5` `[222, 261]` | `271.8` `[262, 281]` / `225.5` `[243, 208]` |
| **Mixed `64 KB` RPCs, `4` static QPs** | `149.3M` `[141, 158]`, `p99 193 ms` `[198, 187]` | **`174.3M`** `[159, 189]`, `p99 192 ms` `[184, 199]` | `167.1M` `[177, 158]`, `p99 188 ms` `[179, 197]` |

#### Synthetic `MoE-8 All-to-All` Across All 5 Same-Cable Tiers (`n = 2` `[r0, r1]`)

| Same-Cable Tier | Treatment | Leaf-Spine (`Clos`) | Mesh `SPF-ECMP` | SprayPoint (`adp`) | SP Goodput / `$` (Box) |
| :--- | :--- | :--- | :--- | :--- | ---: |
| **8 racks, 16 cables** | `8` QPs + esc. | `1,512 ms` `[1471, 1553]` (`59.6M`) | `1,197 ms` `[1245, 1149]` (`72.3M`) | **`1,129 ms` `[1060, 1198]`** (`74.6M`) | `1.47×` |
| **8 racks, 24 cables** | `4` static / `8` esc. | `1,450` `[1546, 1354]` / `1,166` `[1169, 1163]` | `1,160` `[1318, 1001]` / **`870` `[824, 915]`** | **`1,016` `[1026, 1006]`** / `881` `[820, 942]` | `1.66×` / `1.52×` |
| **16 racks, 32 cables** | `1` static / `4` static | `2,750` `[2660, 2839]` / `2,000` `[2071, 1929]` | **`2,141` `[2044, 2238]`** / `1,905` `[1990, 1820]` | `2,290` `[2233, 2346]` / **`1,851` `[1890, 1812]`** | `1.28×` / `1.14×` |
| **16 racks, 48 cables** | `1` static / `8` esc. | `2,082` `[1941, 2224]` / `1,462` `[1522, 1402]` | `2,190` `[2341, 2039]` / `1,506` `[1658, 1354]` | **`1,810` `[1639, 1982]`** / **`1,356` `[1255, 1457]`** | `1.28×` / `1.22×` |
| **16 racks, 64 cables** | `8` QPs + esc. | `1,312 ms` `[1311, 1313]` (`149.2M`) | **`1,224 ms` `[1209, 1238]`** (`162.4M`) | `1,249 ms` `[1244, 1254]` (`154.4M`) | `1.17×` |

#### `Campaign 13D` 1-Hop `physical-ring` (`16` Racks, `32` Cables, `n = 2` `[r0, r1]`)

| Policy & QPs | Wiring-Blind `0→1→…→15` (`[r0, r1]`, Hop Work) | 1-Hop `physical-ring` (`[r0, r1]`, Hop Work) | Same-Cable `clos(16,2)` (`[r0, r1]`) |
| :--- | :--- | :--- | :--- |
| **Mesh `SPF-ECMP`, `1` static QP** | `4,354 ms` `[4095, 4612]` (`58.2M`, `112 MB`) | `2,464 ms` `[2294, 2635]` (`97.0M`, `56 MB`) | **`2,225 ms` `[2041, 2409]`** (`107.8M`) |
| **Mesh `SPF-ECMP`, `4` static QPs** | `3,516 ms` `[3695, 3338]` (`71.0M`, `136 MB`) | `2,855 ms` `[3038, 2672]` (`86.3M`, `67 MB`) | **`2,673 ms` `[2810, 2536]`** (`91.7M`) |
| **SprayPoint, `4` QPs + escape** | `4,886 ms` `[4890, 4883]` (`50.3M`, `165 MB`) | `2,940 ms` `[2892, 2988]` (`81.9M`, `79 MB`) | **`2,318 ms` `[2349, 2287]`** (`102.3M`) |
| **SprayPoint, `4` static QPs** | `4,782 ms` `[4966, 4599]` (`50.0M`, `152 MB`) | `2,954 ms` `[2777, 3130]` (`82.5M`, `76 MB`) | **`2,673 ms` `[2810, 2536]`** (`91.7M`) |

#### 4-Port 3-Tier Fat-Tree (`fat-tree k=4`) Under `1`-Host-per-Rack-Switch (`n = 2` `[r0, r1]`)

| Workload (`8` Rack Switches) | 4-Port Fat-Tree (`20`×4p, `32` cables, `$214.4k`) | 5-Port SprayPoint (`8`×5p, `16` cables, `$92.8k`) | 7-Port SprayPoint (`8`×7p, `24` cables, `$105.6k`) |
| :--- | :--- | :--- | :--- |
| **`MoE-8`, `8` QPs + escape** | `1,864 ms` `[1732, 1997]` (`50.5M`) | `1,129 ms` `[1060, 1198]` (`74.6M`, `3.41×` / `$`) | **`881 ms` `[820, 942]`** (`92.2M`, `3.71×` / `$`) |
| **Skewed shuffle, `4` static QPs** | `83.3 Mbps` `[76.0, 90.6]` | `140.7 Mbps` `[118.3, 163.1]` (`3.90×` / `$`) | **`177.4 Mbps` `[178.2, 176.6]`** (`4.32×` / `$`) |
| **Mixed `64 KB` RPCs, `4` QPs + esc.** | `61.6M`, `p99 303.8 ms` `[302.5, 305.0]` | `100.9M`, `p99 257.6 ms` `[258.6, 256.7]` (`-15%`) | **`106.9M`, `p99 210.9 ms`** `[231.8, 190.0]` (`-31%`) |

---

## Campaign 14 — Pluggable `PointingDag` Ablation (`ShortestPathDag` & `Slack1Dag`, 8 / 8 PASSED)

Executed via [run-sokk02-dag.sh](../scripts/run-sokk02-dag.sh) (`185` compared cells across 7 expanders + healthy `clos(16, 4)`), paired with offline [`dag_ablation.rs`](../crates/spraypoint-experiments/examples/dag_ablation.rs):

### Offline Admissibility & Multi-Scale Reference Tables (`dag_ablation.rs`)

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

| Fabric & Workload (`ok / seeds`, Experiment C uncapped) | `spf_ecmp` peak (hops) | `wp_uni` rel (hops, fan) | `spf_dag_uni` rel (hops, fan) | `slack1_uni` rel (hops, fan) | `wp_nd4` rel (hops) | `spf_dag_nd4` rel (hops) | `slack1_nd4` rel (hops) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `regular(16, 6)` `perm-16` (`4/5`) | `0.0183` (`1.53h`) | `0.892×` (`2.60h`, `1.54`) | **`0.817×`** (`2.51h`, `1.89`) | `0.899×` (`2.60h`, `2.39`) | `1.031×` (`1.77h`) | `0.949×` (`1.76h`) | **`0.888×`** (`1.81h`) |
| `regular(16, 6)` `all-pairs-4` (`4/5`) | `0.0267` (`1.61h`) | `1.573×` (`2.68h`, `1.54`) | **`1.535×`** (`2.56h`, `1.89`) | `1.758×` (`2.68h`, `2.39`) | `1.180×` (`1.87h`) | **`1.151×`** (`1.84h`) | `1.160×` (`1.87h`) |
| `regular(32, 6)` `perm-16` (`5/5`) | `0.0306` (`2.01h`) | `0.785×` (`3.29h`, `1.51`) | **`0.665×`** (`3.01h`, `1.93`) | `0.685×` (`3.20h`, `2.48`) | `0.912×` (`2.28h`) | **`0.796×`** (`2.26h`) | `0.863×` (`2.24h`) |
| `regular(32, 6)` `all-pairs-4` (`5/5`) | `0.0744` (`2.04h`) | `1.607×` (`3.28h`, `1.51`) | **`1.367×`** (`3.01h`, `1.93`) | `1.443×` (`3.21h`, `2.48`) | `1.108×` (`2.30h`) | **`1.018×`** (`2.28h`) | `1.126×` (`2.27h`) |
| `regular(32, 8)` `perm-16` (`5/5`) | `0.0228` (`1.74h`) | `0.725×` (`3.02h`, `1.64`) | **`0.656×`** (`2.74h`, `2.11`) | `0.696×` (`2.93h`, `3.03`) | `0.851×` (`2.04h`) | `0.898×` (`2.00h`) | **`0.837×`** (`2.03h`) |
| `regular(128, 8)` `perm-16` (`5/5`) | `0.0346` (`2.56h`) | `0.676×` (`3.73h`, `1.53`) | `0.639×` (`3.54h`, `2.23`) | **`0.623×`** (`3.85h`, `3.13`) | `0.935×` (`2.86h`) | **`0.890×`** (`2.79h`) | `0.920×` (`2.81h`) |
| `regular(128, 8)` `hub-16` (`5/5`) | `0.3010` (`2.53h`) | `1.219×` (`3.74h`, `1.53`) | **`1.133×`** (`3.52h`, `2.23`) | `1.243×` (`3.82h`, `3.13`) | `1.104×` (`2.84h`) | **`1.031×`** (`2.76h`) | `1.087×` (`2.78h`) |
| `regular(128, 16)` `perm-16` (`5/5`) | `0.0278` (`1.96h`) | `0.468×` (`3.33h`, `2.98`) | `0.481×` (`2.95h`, `3.19`) | **`0.464×`** (`3.27h`, `5.57`) | `0.808×` (`2.25h`) | `0.808×` (`2.23h`) | **`0.776×`** (`2.26h`) |
| `regular(128, 16)` `hub-16` (`5/5`) | `0.1624` (`1.97h`) | `1.226×` (`3.36h`, `2.98`) | **`1.036×`** (`2.97h`, `3.19`) | `1.169×` (`3.29h`, `5.57`) | `1.021×` (`2.26h`) | **`1.015×`** (`2.24h`) | `1.058×` (`2.26h`) |
| `regular(1000, 64)` `perm-16` (`1/1`) | `0.0200` (`1.95h`) | `0.400×` (`3.65h`, `1.93`) | `0.450×` (`2.95h`, `4.63`) | **`0.350×`** (`3.36h`, `18.26`) | `0.900×` (`2.23h`) | `0.900×` (`2.19h`) | **`0.850×`** (`2.24h`) |
| `regular(1000, 64)` `hub-16` (`1/1`) | `0.3020` (`1.95h`) | `1.368×` (`3.65h`, `1.93`) | **`1.000×`** (`2.95h`, `4.63`) | `1.199×` (`3.36h`, `18.26`) | `1.056×` (`2.23h`) | `1.060×` (`2.18h`) | **`1.030×`** (`2.23h`) |

| Case (Experiment D, `max_fanout = h`) | `spf_ecmp` peak (hops) | `wp_uni` rel (hops, fan) | `spf_dag(h)` rel (hops, fan) | `slack1(h)` rel (hops, fan) | `wp_nd4` rel (hops) | `spf_dag(h)_nd4` rel (hops) | `slack1(h)_nd4` rel (hops) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `regular(128, 8)` `h=2` `perm-16` (`5/5`) | `0.0346` (`2.56h`) | **`0.676×`** (`3.73h`, `1.53`) | `0.681×` (`3.54h`, `1.56`) | `0.690×` (`3.85h`, `1.71`) | `0.935×` (`2.86h`) | **`0.879×`** (`2.79h`) | `0.950×` (`2.83h`) |
| `regular(128, 8)` `h=2` `hub-16` (`5/5`) | `0.3010` (`2.53h`) | `1.219×` (`3.74h`, `1.53`) | **`1.157×`** (`3.52h`, `1.56`) | `1.331×` (`3.82h`, `1.71`) | `1.104×` (`2.84h`) | **`1.038×`** (`2.76h`) | `1.106×` (`2.80h`) |
| `regular(128, 16)` `h=4` `perm-16` (`5/5`) | `0.0278` (`1.96h`) | `0.468×` (`3.33h`, `2.98`) | `0.489×` (`2.95h`, `2.17`) | **`0.463×`** (`3.27h`, `2.89`) | `0.808×` (`2.25h`) | `0.810×` (`2.23h`) | **`0.791×`** (`2.26h`) |
| `regular(128, 16)` `h=4` `hub-16` (`5/5`) | `0.1624` (`1.97h`) | `1.226×` (`3.36h`, `2.98`) | **`1.040×`** (`2.97h`, `2.17`) | `1.200×` (`3.28h`, `2.89`) | `1.021×` (`2.26h`) | **`1.007×`** (`2.24h`) | `1.057×` (`2.26h`) |
| `regular(1000, 64)` `h=2` `perm-16` (`3/3`) | `0.0217` (`1.95h`) | **`0.356×`** (`3.65h`, `1.93`) | `0.432×` (`2.95h`, `1.88`) | `0.385×` (`3.35h`, `1.91`) | `0.820×` (`2.23h`) | `0.820×` (`2.19h`) | **`0.787×`** (`2.24h`) |
| `regular(1000, 64)` `h=2` `hub-16` (`3/3`) | `0.3020` (`1.94h`) | `1.478×` (`3.65h`, `1.93`) | **`1.129×`** (`2.95h`, `1.88`) | `1.226×` (`3.36h`, `1.91`) | `1.053×` (`2.23h`) | **`1.028×`** (`2.18h`) | `1.065×` (`2.24h`) |

### Campaign 14 Per-VM Kernel Results (`8 / 8 PASS`, `185` Cells)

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

---

## Campaigns 15 & 16 — 9-Constructor Pointing-DAG Zoo (`70` Cells) & Damaged Clos / Fat-Tree vs. Google WCMP (`63` Cells)

Executed via [run-sokk02-zoo.sh](../scripts/run-sokk02-zoo.sh) and [run-sokk02-clos-wcmp.sh](../scripts/run-sokk02-clos-wcmp.sh), paired with [`dag_zoo_bench.rs`](../crates/spraypoint-experiments/examples/dag_zoo_bench.rs) and [`clos_wcmp_ablation.rs`](../crates/spraypoint-experiments/examples/clos_wcmp_ablation.rs):

### Campaign 15: 6-DAG Kernel Comparison (`3 / 3 PASS`, `70` Cells vs. AWS `spraypoint_adp`)

| DAG Constructor | `roce-16-d6` (`25c`) | `roce-32-d6` (`24c`) | `tcp-32-d8` (`21c`) | **Grand Total (`70c`)** | Cell Wins |
| :--- | ---: | ---: | ---: | ---: | ---: |
| **`spray_slack1_adp` (`Slack1Dag`)** | **`+0.58%`** (`+5.2%` ele) | `-2.30%` | **`+0.52%`** (`+2.2%` ele) | **`-0.44%`** | **`17`** (AWS: `25`) |
| `spray_bal_adp` (`BalancedSpfDag`, `h = 2`) | `-1.83%` (`-3.7%` mice `p99`) | `-5.05%` | `-1.58%` | `-2.87%` | `9` |
| `spray_srlg_adp` (`SrlgDiverseDag`, `d = 2`) | `+0.05%` (`-0.7%` mice `p99`) | `-6.83%` | `-3.87%` | `-3.53%` | `8` |
| `spray_harm_adp` (`HarmonicDag`) | `-5.36%` (`+4.0%` ele) | `-7.68%` (`-1.5%` ele) | `-12.12%` | `-8.22%` | `6` |
| `spray_mara_adp` (`MaraDag` MC) | `-12.38%` | `-9.07%` | `-22.85%` | `-14.58%` | `5` |

### Offline 20-Seed Fluid-Flow Damaged Clos & Fat-Tree Ablation (`clos_wcmp_ablation.rs`)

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

### Campaign 16: Damaged Clos & Fat-Trees in Linux `7.3.7` KVM (`3 / 3 PASS`, `63` RoCEv2 Cells)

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

---

## Campaign 17 — Two-Counter `Chernoff-MM` (`ChernoffReweight`) on Damaged Clos & Fat-Trees (`3 / 3 PASS`, `756` RoCEv2 Cells)

Executed via [run-sokk02-chernoff-wcmp.sh](../scripts/run-sokk02-chernoff-wcmp.sh) (`252` cells/topology $\times$ 3 damaged fabrics = `756` cells, `n = 2` interleaved reps, `0` QP errors, `0.0000` OOO):

### Static 1-QP & 4-QP Highlights (`rdma_rxe`, `n = 2` Interleaved Reps)

| Topology & Static Cell | `wcmp` | `spf_ecmp` | `cap_d2` | `wcmp_ch` | `spray_ch` | `spray_ch_noisy` (±25%) | Best Ch vs. WCMP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** `skewed-perm / 1qp` (Mbps) | `98.21` | `95.65` | `96.44` | `125.49` | **`127.24`** | `114.23` (`+16.3%`) | **`+29.6%`** |
| **Fat-Tree `k=4`** `ring / 1qp` p50 (ms) | `233.54` | `214.58` | `211.67` | **`183.83`** | `250.01` | `210.04` (`-10.1%`) | **`-21.3%`** |
| **Fat-Tree `k=4`** `mixed-fct / 1qp` mice p99 (ms) | `361.98` | `380.99` | `378.46` | `304.70` | `303.55` | **`270.08`** (`-25.4%`) | `-16.1%` |
| **Fat-Tree `k=4`** `mixed-fct / 4qp` mice p99 (ms) | `273.49` | `274.74` | `285.54` | **`231.17`** | `240.24` | `276.65` | **`-15.5%`** |
| **Fat-Tree `k=4`** `moe-8 / 1qp` p50 (ms) | `297.93` | `314.51` | `311.90` | `322.76` | **`282.37`** | `318.91` | **`-5.2%`** |
| **Clos(16, 4)** `elephant-4 / 4qp` (Mbps) | `127.68` | `130.30` | `132.71` | `129.30` | **`148.99`** | `133.12` | **`+16.7%`** |
| **Clos(16, 4)** `ring / 4qp` p50 (ms) | `313.94` | `312.88` | `269.19` | `353.92` | **`253.98`** | `279.39` | **`-19.1%`** |
| **Clos(16, 4)** `mixed-fct / 1qp` mice p99 (ms) | `250.49` | `194.59` | `235.29` | **`188.28`** | `262.82` | `230.42` | **`-24.8%`** |
| **Clos(16, 4)** `skewed-perm / 4qp` (Mbps) | `413.73` | **`428.00`** | `383.18` | `325.37` | `286.76` | `232.77` | `-21.4%` *(elastic cap)* |
| **Fat-Tree `k=6`** `moe-8 / 1qp` p50 (ms) | `503.09` | `467.72` | `507.40` | **`460.62`** | `519.56` | `511.37` | **`-8.4%`** |
| **Fat-Tree `k=6`** `ring / 1qp` p50 (ms) | `650.15` | `651.35` | `628.81` | **`616.63`** | `620.57` | `675.85` | **`-5.2%`** |
| **Fat-Tree `k=6`** `skewed-perm / 4qp` (Mbps) | `355.40` | `357.83` | **`371.77`** | `244.51` | `252.14` | `238.46` | `-29.1%` *(elastic cap)* |

### Means Across All 252 Cells per Topology (Static + FlowCut Escape Combined)

| Topology | Strategy | Write Mbps | Ring p50 ms | MoE p50 ms | Mixed Mice p99 ms | Peak Util |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** | `wcmp` | `105.68` | `286.66` | **`262.90`** | `304.28` | `0.661` |
| **Fat-Tree `k=4`** | `spray_spf_cap_d2` | `104.45` | `277.55` | `264.67` | `312.50` | `0.666` |
| **Fat-Tree `k=4`** | `wcmp_chernoff` | `110.87` (`+4.9%`) | **`271.61`** (`-5.2%`) | `294.16` | `262.53` (`-13.7%`) | `0.669` |
| **Fat-Tree `k=4`** | **`spray_spf_chernoff`** | **`113.02`** (`+6.9%`) | `292.23` | `269.22` | **`262.29`** (`-13.8%`) | `0.665` |
| **Clos(16, 4)** | `wcmp` | **`224.49`** | `326.75` | **`201.88`** | `201.49` | `0.645` |
| **Clos(16, 4)** | `spray_spf_cap_d2` | `216.61` | **`303.41`** | `207.42` | **`197.48`** | `0.649` |
| **Clos(16, 4)** | `wcmp_chernoff` | `197.22` | `361.72` | `293.88` | `205.18` | `0.677` |
| **Clos(16, 4)** | `spray_spf_chernoff` | `181.69` | `307.05` | `257.84` | `252.90` | `0.657` |
| **Fat-Tree `k=6`** | `wcmp` | `190.03` | `366.01` | `325.86` | **`230.62`** | `0.688` |
| **Fat-Tree `k=6`** | `spray_spf_cap_d2` | **`191.66`** | **`349.78`** | `330.76` | `232.94` | `0.693` |
| **Fat-Tree `k=6`** | `wcmp_chernoff` | `162.57` | `359.71` (`-1.7%`) | **`316.65`** (`-2.8%`) | `247.57` | `0.730` |
| **Fat-Tree `k=6`** | `spray_spf_chernoff` | `163.92` | `366.11` | `329.69` | `239.44` | `0.723` |

### Campaign 17b — Per-QP Elastic Moment & `FlowCut` Backup-Port Validation (`72` Linux `7.3.7` KVM Cells, `0` QP Errors)

Fixing `nix/tests/flowlet.py` to stream per-QP moments (`effective_streams = flows_per_pair * qps_per_flow`, $n_{\text{eff}} = Q$), matching `roce-write` equal-rate pair volumes, retaining `1`-quantum backup nexthops (`prune_subquantum = false`) under `MODE_FLOWCUT`, and adding `LogSumExp` softmax plateau tie-breaking + shortest-hop uniform multi-start (`multi_starts = 2`) in `crates/chernoff-mm` (`campaign-17b-elastic-{clos-16-4,fattree-k4,fattree-k6}-dmg`, `skewed-permutation / roce-write`, `duration_ms = 3000`, `n = 2` interleaved `[rep 0, rep 1]`):

| Damaged Topology (`downLinks`) | Treatment | `wcmp` `[r0, r1]` | `spray_spf_cap_d2` | `wcmp_chernoff` `[r0, r1]` | **`spray_spf_chernoff`** `[r0, r1]` | Best Ch vs. WCMP |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** (`4` Agg–Core, `25M`) | `roce-1qp-static` | `64.6` `[66.2, 63.0]` | `61.2` | `110.5` `[108.7, 112.3]` | **`112.7`** `[114.6, 110.8]` | **`+74.5%`** |
| **Fat-Tree `k=4`** (`4` Agg–Core, `25M`) | `roce-4qp-static` | **`117.1`** `[115.0, 119.3]` | `119.0` | `115.1` `[114.6, 115.6]` | `116.2` `[117.5, 115.0]` | `-0.8%` *(tie)* |
| **Fat-Tree `k=4`** (`4` Agg–Core, `25M`) | `roce-4qp-escape` | `111.0` `[112.6, 109.4]` | `111.3` | `112.8` `[111.0, 114.6]` | **`115.6`** `[115.0, 116.2]` | **`+4.1%`** |
| **Fat-Tree `k=6`** (`45` sw, `6` cuts, `20M`) | `roce-1qp-static` | `232.8` `[229.6, 236.1]` | `227.2` | **`243.7`** `[241.4, 246.0]` | `237.5` `[238.4, 236.6]` | **`+4.7%`** |
| **Fat-Tree `k=6`** (`45` sw, `6` cuts, `20M`) | `roce-4qp-static` | **`282.4`** `[281.9, 282.9]` | `281.6` | `276.8` `[272.4, 281.2]` | `278.2` `[275.3, 281.1]` | `-1.5%` *(tie)* |
| **Fat-Tree `k=6`** (`45` sw, `6` cuts, `20M`) | `roce-4qp-escape` | `258.5` `[255.0, 262.0]` | `260.5` | `265.3` `[266.1, 264.5]` | **`270.2`** `[268.7, 271.7]` | **`+4.5%`** |
| **Clos(16, 4)** (`8` leaf–spine, `25M`) | `roce-1qp-static` | `291.9` `[288.1, 295.7]` | `250.8` | `291.8` `[289.2, 294.3]` | **`293.5`** `[292.9, 294.1]` | **`+0.5%`** |
| **Clos(16, 4)** (`8` leaf–spine, `25M`) | `roce-4qp-static` | **`388.4`** `[377.8, 399.0]` | `354.5` | `373.2` `[372.2, 374.3]` | `346.3` `[341.1, 351.5]` | `-3.9%` *(overlaps)* |
| **Clos(16, 4)** (`8` leaf–spine, `25M`) | `roce-4qp-escape` | **`354.2`** `[347.1, 361.2]` | `329.4` | `346.8` `[340.0, 353.6]` | `340.5` `[339.5, 341.6]` | `-2.1%` *(overlaps)* |

---

## Reproducing

Run any single campaign via Nix:

```sh
nix build .#campaign-1-seed1 -L
nix build .#campaign-2-fattree-k6 -L
nix build .#campaign-3-scale-128 -L
nix build .#campaign-4-fct-expander -L
nix build .#campaign-5-failure-16 -L
nix build .#campaign-6-aqm-ce500 -L
nix build .#campaign-7-deg8 -L
nix build .#campaign-8-wcmp-16 -L
nix build .#campaign-9-sweep-32-d8 -L
nix build .#campaign-10-adaptive-phaseshift-16 -L
nix build .#campaign-11-roce-seed1 -L
nix build .#campaign-11-roce-fct-16 -L
nix build .#campaign-12-smoke-scale-64 -L
nix build .#campaign-13-isocost-sp-16-d8 -L
nix build .#campaign-13-isocost-clos-16-4 -L
nix build .#campaign-13-physring-sp-16-d4 -L
```

Or run the wave schedulers and aggregate all results into a unified Markdown
report:

```sh
./scripts/run-sokk02-campaigns.sh /path/to/repo /var/lib/spraypoint-campaigns/results
./scripts/run-sokk02-wcmp.sh /path/to/repo /var/lib/spraypoint-campaigns/results
./scripts/run-sokk02-batch-a.sh /path/to/repo /var/lib/spraypoint-campaigns/results
./scripts/run-sokk02-batch-b.sh /path/to/repo /var/lib/spraypoint-campaigns/results
./scripts/run-sokk02-roce.sh /path/to/repo /var/lib/spraypoint-campaigns/results
./scripts/run-local-c13.sh /path/to/repo /var/lib/spraypoint-campaigns/results
./scripts/run-epyc-c12.sh /path/to/repo /var/lib/spraypoint-campaigns/results
python3 scripts/aggregate_campaigns.py /var/lib/spraypoint-campaigns/results CAMPAIGN_REPORT.md
```

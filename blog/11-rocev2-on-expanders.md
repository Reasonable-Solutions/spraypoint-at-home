# Part 11: RoCEv2 on Flat Expanders — Linux 7.3, `rdma_rxe`, BTH PSN FlowCut, and Why Packet Spraying Collapses Go-Back-N

*Part 11 of [SprayPoint at Home](./). Previous: [Part 10: Breaking the Static WCMP Pareto Wall](10-adaptive-wcmp.md). Next: [Part 12: Same Cables, Zero Spines](12-same-budget-zero-spines.md).*

Parts 8–10 tested forgiving transports: TCP with SACK + RACK-TLP absorbs moderate packet reordering, and MPTCP tracks separate sequence spaces per subflow. Standard **IBTA Reliable Connection (`IBV_QPT_RC`) RoCEv2 (`UDP/4791`)** enforces a much stricter contract:

1. **Strict 24-bit `ePSN` ordering and Go-Back-N:** Without NIC out-of-order Direct Data Placement silicon (ConnectX-7 DDP or Ultra Ethernet), a responder QP compares every incoming packet’s 24-bit `BTH.PSN` against a single expected `ePSN`. One early packet from a shorter path triggers a `PSN Sequence Error` NAK (`AETH` syndrome `0x60`), drops out-of-sequence payloads, and forces the requester to retransmit its entire in-flight window.
2. **Differential expander path delay:** On a 1 ms/hop `regular/16/6` or `regular/32/6` fabric, a +1- or +2-hop detour adds 1–4 ms of differential latency over a direct link.
3. **Lossy ECN queues (no PFC):** Our testbed runs 64 KB tail-drop `tbf` buffers + shallow 1 ms RFC 6040 ECN (`fq_codel`) without lossless PFC pause frames.

We upgraded the repository flake from Linux 6.18 to **Linux 7.3.7** (`rdma-core` 65.0, VPP 26.10, DPDK 26.07, `rustc` 1.99.1), wrote an 860-line `libibverbs` RC RDMA Write / Send-Recv benchmark ([`nix/flowlet/roce_bench.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/roce_bench.c)), extended [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) to parse IBTA `BTH` + `AETH` headers and echo ICRC-invariant `BTH.BECN` marks, and ran **5 KVM RoCEv2 suites on `sokk-02`** (**Campaign 11**, >1,500 cells; full tables in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)).

> **Terminology — *SprayPoint* (router FIB) vs. *packet spraying* (host entropy):** SprayPoint switches do not spray individual packets round-robin. SprayPoint is the two-table router FIB (`SPRAY_TABLE` `10000` on hop 1 $\to$ `POINTING_TABLE` `10001` thereafter) programmed into standard 5-tuple ECMP/WCMP `NHA_GROUP`s. A single QP with a fixed `udp.sport` stays pinned to one path in order. How `udp.sport` varies—static multi-QP (4–8 fixed ports), PSN-drained collision escape (`roce-*qp-escape`), or per-packet mutation (`MODE_PER_PACKET`)—is a separate host choice.

**Scope of `rdma_rxe`:** Linux’s software RoCEv2 driver executes the real kernel IBTA RC state machine, `uverbs` `ibv_post_send` / `ibv_poll_cq` path, `ICRC` validation, and `0x60` Go-Back-N recovery, without hardware ConnectX DCQCN rate limiters, PFC, or ConnectX-7 DDP out-of-order placement.

---

## 1. Linux 7.3.7 Upgrade and Three `rdma_rxe` Namespace Traps

### 1.1 TCP AccECN (RFC 9768) and `netem -> tbf` Ordering

Upgrading [`flake.lock`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/flake.lock) to Linux 7.3.7 surfaced two kernel changes during regression checks:

1. **TCP Accurate ECN (`AccECN`, RFC 9768):** In Linux 7.x, the 3-bit `(AE, CWR, ECE)` TCP header field (`ACE`) becomes a modulo-8 counter of received `CE` packets rather than a sticky `TH_ECE` bit—causing a naive `tcph->ece` check to fire falsely on odd `ACE` counts (`1, 3, 5, 7`) and miss even increments. We updated `flowlet_ingress` in [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) to track `AccECN` SYN/SYN-ACK negotiation (`AE == 1` fallback) and trigger `FlowCut` on modulo-8 increments $\Delta_{\text{CE}} = (\text{ace} - \text{last\_ace}) \bmod 8 \in [1, 4]$, keeping classic `tcph->ece` for RFC 3168 peers.
2. **Inverted `tbf -> netem` qdisc reordering:** On `vm-flowlet-smoke`, non-ECN `overhead-static-1` dropped from 126.8 Mbps (0 reordering on 6.18) to 60.4 Mbps (98 reordered packets on 7.3.7) because the `ecn = false` branch attached `tbf` above `netem delay`, reordering batched dequeues under 7.3.7. Matching the `ecn = true` hierarchy (`netem` root $\to$ `tbf` child) restored 154.0 Mbps with zero reordering.

### 1.2 Isolating 32 `rdma_rxe` Host Stacks Inside One VM

Running 16–32 isolated RDMA hosts (`h0..h31`) inside one NixOS VM required handling three `rdma_rxe` namespace quirks:

1. **`rdma system set netns exclusive` vs. `opensm`:** Linux defaults to `shared` RDMA device mode across namespaces, which would short-circuit the fabric over loopback RDMA. Switching to `exclusive` must run before creating namespaces, and NixOS’s `hardware.infiniband.enable = true` starts `opensm` in `init_net` (blocking `exclusive` with `EBUSY`). [`nix/tests/flowlet.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.nix) instead loads `rdma_rxe` + `ib_uverbs` directly and links `/etc/libibverbs.d` from `rdma-core`.
2. **Split netdev vs. IB device registration:** `ip netns exec h0 rdma link add rxe_h0 type rxe netdev eth0` binds `h0`’s `eth0`, but registers `rxe_h0` inside `init_net` until moved explicitly via `rdma dev set rxe_h0 netns h0`.
3. **Zero-sysfs GID and counter queries:** Because child namespaces inherit the root `/sys/class/infiniband` mount, [`roce_bench.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/roce_bench.c) queries IPv4-mapped RoCEv2 GIDs via `ibv_query_gid_table` (`/dev/infiniband/uverbs*`), pre-connects $Q \in \{1, 4, 8\}$ `IBV_QPT_RC` QPs per flow with distinct `grh.flow_label` entropy (`ECT(0)`), verifies an `"RDMW"` DMA canary in the responder’s `ibv_mr`, and reads `out_of_seq_request`, `rcvd_seq_err`, and `duplicate_request` deltas via RDMA netlink (`rdma statistic show -j`).

---

## 2. IBTA BTH PSN `FlowCut`, ICRC-Invariant `BECN`, and Collision-Escape

In [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c), when `flowlet_egress` / `flowlet_ingress` sees inner `UDP/4791`, it pulls the 12-byte IBTA `BTH` (and 4-byte `AETH` on `RC_ACKNOWLEDGE` `0x11`) into linear `skb` data *(wrapping `UDP/4791` in outer `UDP/4799` via host `tc` eBPF works because software `rdma_rxe` emits kernel `skb`s; kernel-bypass hardware NICs like ConnectX `mlx5` bypass host `tc` and would instead rotate the QP’s native RoCEv2 `udp.sport` / `flow_label` via `ibv_modify_qp` or NIC eSwitch rules)*:

- **Control-frame pinning:** Returning `RC_ACKNOWLEDGE` (`0x11`) and `CNP` (`0x80` / `0x81`) packets keep `flowlet_id = 0` with zero EDT delay.
- **ICRC-invariant `BTH.BECN` echoing:** Hardware NICs emit `CNP` (`0x81`) in firmware on IP `CE`, whereas software `rdma_rxe` does not. Per IBTA Annex A17, RoCEv2’s 32-bit Invariant CRC (`ICRC`) masks `IP.TTL`, `IP.TOS`, `UDP.Checksum`, `BTH.FECN`, and `BTH.BECN` (bit 6 of `bth[4]`, `0x40`) to 1s. When responder `flowlet_ingress` decapsulates an outer packet carrying RFC 6040 `CE`, responder `flowlet_egress` sets `bth[4] |= 0x40` on the next returning `RC_ACKNOWLEDGE` (`uh->check == 0`), closing the ECN loop in under one RTT without recomputing `ICRC`.
- **24-bit `pipe_drained` check:** On our first `roce-allreduce-ring` test, 221/258 cuts hit `cut_timeout` because `last_ack_psn` had already caught up to `max_psn_sent` at the end of a WQE burst, leaving `FC_DRAINING` waiting for an ACK that had already arrived. Checking `pipe_drained = dup_acks && psn_geq(last_ack_seq, max_seq_sent)` (signed 24-bit modular `((a - b) & 0x800000) == 0`) switches immediately with zero EDT hold whenever no un-ACKed PSNs remain in flight, while Go-Back-N retransmissions (`!is_fresh_psn`) bypass EDT holds unconditionally. In `roce_verify`, BTH PSN `FlowCut` reached 97.9% ACK-confirmed drains and cut `PSN Seq Err` NAKs by 90.6% relative to byte-switched flowlets.
- **Why `gap = 10 ms` hurt RPC mice and motivated `escape` (`gap = 0, cd = 50 ms`):** With a 10 ms idle timer (`roce-4qp-flowcut-cnp`), 64 KB RDMA RPC mice with 25 ms inter-RPC think time triggered 5,000–10,300 idle-gap switches per cell, re-rolling uncongested shortest-path mice onto elephant-congested links and nearly doubling mouse p50 FCT (25.6 to 47.8 ms). Setting `gap_ns = 0, max_bytes = 0, cooldown_ns = 50 ms` (`roce-{1,4,8}qp-escape`) keeps uncongested QPs pinned across arbitrary think times (`gap_switches = 0`) and switches only on `BTH.BECN` or `0x60` NAKs:

```mermaid
flowchart LR
    Pkt["Outgoing RoCEv2 Request (UDP/4791, BTH.PSN)"] --> Check{"cong_pending == 1? (gap_ns = 0, max_bytes = 0)"}
    Check -->|"No"| Keep["Keep Current flowlet_id (0 Idle-Gap Re-Rolls)"]
    Check -->|"Yes & pipe_drained"| Instant["Increment flowlet_id Immediately (0 EDT Hold) + 50ms Cooldown"]
    Check -->|"Yes & PSNs In Flight"| Drain["Increment flowlet_id + Hold Until ACK(cut_seq) + 50ms Cooldown"]
    Feedback["Returning RC_ACK (BTH.BECN / AETH 0x60 NAK) or CNP"] -->|"now - last_cut_ns ≥ 50ms"| Arm["Set cong_pending = 1 + 60–450us ECN Pacing"]
    Arm -.-> Check
```

---

## 3. Campaign 11 Results Across 1,500+ RoCEv2 Cells

Combining $K = 3$ graph seeds $\times$ 3 reps on `regular/16/6` (25 Mbit/s), 32-switch `regular/32/6` (15 Mbit/s), collectives, mixed 64 KB RPC mice, and 12s phase shifts (full cell matrices in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Workload & Fabric | RoCEv2 Treatment | `SPF-ECMP` | Unweighted SprayPoint | Static `nd4` | **Adaptive `spraypoint_ad`** |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **16r `elephant-pairs`** ($K=3$, Mbps) | `1qp-per-packet` | 37.0 ± 1.4 | 1.0 ± 0.0 | 3.1 ± 1.2 | 7.5 ± 2.9 |
| **16r `elephant-pairs`** ($K=3$, Mbps) | `1qp-static` | 84.7 ± 0.7 | 72.7 ± 11.9 | **85.0 ± 1.0** | 83.8 ± 1.7 |
| **16r `elephant-pairs`** ($K=3$, Mbps) | **`8qp-static`** | 61.4 ± 0.3 | **165.3 ± 11.6** | 100.1 ± 4.6 | **142.1 ± 10.9** (2.31× SPF) |
| **32r `elephant-pairs`** (15M, Mbps) | **`8qp-static`** *(vs. `1qp` 51.5)* | 30.6 (-41%) | **121.2** (3.96×) | 102.5 | **114.0** (3.73× SPF) |
| **16r `skewed-perm`** ($K=3$, Mbps) | `1qp-static` | 261.5 ± 38.0 | 195.1 ± 27.4 | **266.6 ± 32.9** | 259.5 ± 34.6 |
| **16r `skewed-perm`** ($K=3$, Mbps) | `1qp-escape` (`gap = 0`) | **242.3 ± 9.2** | 162.0 ± 3.5 | 218.5 ± 6.3 | 233.5 ± **4.9** (7× tighter SD) |
| **16r `skewed-perm`** ($K=3$, Mbps) | **`4qp-static`** *(32r: 337.6 vs 338.4)* | 346.9 ± 15.0 | 281.9 ± 10.4 | 340.9 ± 29.9 | **356.3 ± 15.6** (#1 overall) |
| **16r `Ring-AllReduce` barrier** (ms) | `4qp` / **`8qp-escape`** | 5,773 / 5,887 | 5,686 / **5,326** | 5,693 / 5,568 | 5,725 / 5,854 |
| **16r `roce-mixed-fct`** (Mbps / mice p99) | **`8qp-escape`** *(`1qp-esc` p50: 22.9 ms)* | 159.3 / 175.1 ms | 187.7 / 182.4 ms | 186.6 / 170.4 ms | **188.7 / 166.5 ms** (#1 both) |
| **16r `12s Phase-Shift`** (Mbps) | **`4qp-escape`** / `8qp-escape` | 170.0 / 142.0 | 190.5 / **200.5** | 187.9 / 165.3 | **202.3** (+19%) / 187.4 (+32%) |

Five mechanics drive the results:

1. **Per-packet spraying collapses in-order RoCEv2 (-91% to -99%):** `roce-1qp-per-packet` drops from 73–85 Mbps to 1.0–7.5 Mbps (and times out `Ring-AllReduce` at 0.0–0.6 Mbps) as shorter-path packets trigger continuous `0x60` Go-Back-N rewinds.
2. **Multi-QP self-collapse under `SPF-ECMP`:** Collective libraries (NCCL, UCC) open 4–8 QPs per peer assuming ECMP can spread them across spines. Between adjacent switches on a flat expander, there is only one 1-hop shortest path: opening 8 QPs pushes eight RDMA requester rings into one 64 KB queue, raising `PSN Seq Err` NAKs 40× (38 to 1,519 at 16 switches) and dropping `SPF-ECMP` goodput by 28% at 16 switches and 41% at 32. Under `spraypoint_ad`, the four congested ingress switches drop to $\gamma_r = 2$ and spread those QPs across detours (2.31× SPF at 16 switches, 3.73× at 32).
3. **`1qp-escape` cuts `1qp-static` seed variance 7×:** On 16-switch `skewed-permutation`, `roce-1qp-escape` beats 10 ms `flowcut-cnp` by +26.5% (+48–53% on `elephant-pairs`), narrows between-seed SD from ±34.6 to ±4.9 Mbps, and cuts 32-switch NAKs by 33% (1,730 to 1,166).
4. **Static `4qp-static` vs. `4qp-escape` on continuous bulk writes:** Once 4 QPs already spread static entropy across 4 paths, `roce-4qp-static` leads `roce-4qp-escape` by 14–17% on continuous `roce-write` (356.3 vs. 307.2 Mbps at 16r) because 2–4 ms PSN drain holds briefly idle 25% of a pair’s QPs without adding steady-state spatial diversity.
5. **The `8qp-escape` $\rho_r$ tradeoff and mixed RPC wins:** When all 16 ranks transmit concurrently (`Ring-AllReduce` and Phase 2 of `12s Phase-Shift`), transit $\rho_r \ge 1.35$ tightens `spraypoint_ad` toward $\gamma_r = 16$, helping `4qp` diffuse goodput while leaving 8 QPs fewer wide-open detours than unweighted SprayPoint (5,326 vs. 5,854 ms on `8qp-escape` Ring). On `roce-mixed-fct`, splitting each 64 KB RPC into eight 8 KB single-burst QP writes gives `spraypoint_ad` + `8qp-escape` the best combined goodput and mouse p99 in the suite (188.7 Mbps, 166.5 ms vs. 175–216 ms across all `SPF-ECMP` modes).

---

## 4. One Router Control Plane Across TCP, MPTCP, and RoCEv2

Nothing inside `spraypointd` changed for Campaign 11: the unmodified `spraypoint_ad` (`[2..16]`) binary from [Part 10](10-adaptive-wcmp.md) governed CUBIC, DCTCP, BBR, MPTCP, and Go-Back-N RoCEv2 concurrently because L2/L3 byte conservation ($\rho_r \approx f \cdot \bar{L}$) cancels link rate, switch radix, and sender pacing regardless of L4 protocol. Switches own 100 ms spatial weights and a single 1 ms `fq_codel` ECN queue (zero L4 inspection, zero per-flow state, zero PFC); endpoints pick the entropy mode their L4 sequence check tolerates:

| Workload Class | TCP / MPTCP Host Mode ([Parts 8–10](10-adaptive-wcmp.md)) | In-Order RoCEv2 Host Mode (Part 11) | Mechanism |
| :--- | :--- | :--- | :--- |
| **Per-packet spraying** | Avoid (TCP reordering overhead) | Never use (91–99% Go-Back-N collapse) | `ePSN` receivers NAK shorter-path overtakes without DDP/UEC hardware |
| **Bulk elephants & permutations** | `mptcp-4/8-static` or `mptcp-8-ecn-25ms` | `roce-4qp-static` (perm) / `roce-8qp-static` (elephants) | 4–8 independent subflow/QP hashes fill detours with zero drain pauses |
| **Single-QP / single-socket RPCs** | `flowcut-ecn-only` (`cd = 15 ms`) | `roce-1qp-escape` (`gap = 0, cd = 50 ms`) | Zero idle-gap re-rolls keep shortest-path mice pinned while escaping collisions |
| **Collectives & mixed mice + elephants** | `flowcut-ecn-only` | `roce-4qp-escape` / `roce-8qp-escape` (`gap = 0, cd = 50 ms`) | Multi-QP striping + PSN-drained collision cuts |

Next, [Part 12](12-same-budget-zero-spines.md) puts flat SprayPoint expanders head-to-head against Leaf-Spine Clos at identical cable budgets in software RoCEv2, while physical ConnectX NIC and switch-ASIC offload remain open hardware milestones.

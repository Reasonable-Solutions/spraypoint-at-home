# Part 11: RoCEv2 on Flat Expanders — Linux 7.3, `rdma_rxe`, BTH PSN FlowCut, and Why Packet Spraying Collapses Go-Back-N

*Part 11 of [SprayPoint at Home](./). Previous: [Part 10: Breaking the Static WCMP Pareto Wall](10-adaptive-wcmp.md). Next: [Part 12: Same Cables, Zero Spines](12-same-budget-zero-spines.md).*

Parts 8–10 tested forgiving transports: TCP with SACK + RACK-TLP absorbs moderate packet reordering, and MPTCP tracks separate sequence spaces per subflow. Standard **IBTA Reliable Connection (`IBV_QPT_RC`) RoCEv2 (`UDP/4791`)** enforces a much stricter contract:

1. **Strict 24-bit `ePSN` ordering and Go-Back-N:** Without NIC out-of-order Direct Data Placement silicon (ConnectX-7 DDP or Ultra Ethernet), a responder QP compares every incoming packet’s 24-bit `BTH.PSN` against a single expected `ePSN`. One early packet from a shorter path triggers a `PSN Sequence Error` NAK (`AETH` syndrome `0x60`), drops out-of-sequence payloads, and forces the requester to retransmit its entire in-flight window.
2. **Differential expander path delay:** On a `1 ms/hop` `regular/16/6` or `regular/32/6` fabric, a $+1$- or $+2$-hop detour adds `1–4 ms` of differential latency over a direct link.
3. **Lossy ECN queues (no PFC):** Our testbed runs tail-drop `tbf` (`64 KB`) + shallow RFC 6040 ECN (`fq_codel ce_threshold = 1000 us`) without lossless PFC pause frames.

We upgraded the repository flake from Linux `6.18` to **Linux `7.3.7`** (`rdma-core 65.0`, `vpp 26.10`, `dpdk 26.07`, `rustc 1.99.1`), wrote an 860-line `libibverbs` RC RDMA Write / Send-Recv benchmark ([`nix/flowlet/roce_bench.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/roce_bench.c)), extended [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) to parse IBTA `BTH` + `AETH` headers and echo ICRC-invariant `BTH.BECN` marks, and ran **5 full-VM KVM RoCEv2 suites on `sokk-02`** (**Campaign 11**, [`scripts/run-sokk02-roce.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-sokk02-roce.sh), >1,500 cells; 52/52 cumulative campaigns passed).

> **Terminology — *SprayPoint* (router FIB) vs. *packet spraying* (host entropy):** SprayPoint switches do not spray individual packets round-robin. SprayPoint is the two-table router FIB (`SPRAY_TABLE` `10000` on hop 1 $\to$ `POINTING_TABLE` `10001` thereafter) programmed into standard 5-tuple ECMP/WCMP `NHA_GROUP`s. A single QP with a fixed `udp.sport` stays pinned to one path in order. How `udp.sport` varies—static multi-QP (`4–8` fixed ports), PSN-drained collision escape (`roce-*qp-escape`), or per-packet mutation (`MODE_PER_PACKET`)—is a separate host choice.

**Scope of `rdma_rxe`:** Linux’s software RoCEv2 driver executes the real kernel IBTA RC state machine, `uverbs` `ibv_post_send` / `ibv_poll_cq` path, `ICRC` validation, and `0x60` Go-Back-N recovery, without hardware ConnectX DCQCN rate limiters, PFC, or ConnectX-7 DDP out-of-order placement.

---

## 1. Linux `7.3.7` Upgrade and Three `rdma_rxe` Namespace Traps

### 1.1 TCP AccECN (RFC 9768) and `netem -> tbf` Ordering

Upgrading [`flake.lock`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/flake.lock) to Linux `7.3.7` surfaced two kernel changes during regression checks:

1. **TCP Accurate ECN (`AccECN`, RFC 9768):** In Linux `7.x`, the 3-bit `(AE, CWR, ECE)` TCP header field (`ACE`) becomes a modulo-8 counter of received `CE` packets rather than a sticky `TH_ECE` bit—causing a naive `tcph->ece` check to fire falsely on odd `ACE` counts (`1, 3, 5, 7`) and miss even increments. We updated `flowlet_ingress` in [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) to track `AccECN` SYN/SYN-ACK negotiation (`AE == 1` fallback) and trigger `FlowCut` on modulo-8 increments $\Delta_{\text{CE}} = (\text{ace} - \text{last\_ace}) \bmod 8 \in [1, 4]$, keeping classic `tcph->ece` for RFC 3168 peers.
2. **Inverted `tbf -> netem` qdisc reordering:** On `vm-flowlet-smoke`, non-ECN `overhead-static-1` dropped from `126.8 Mbps` (`0` reordering on `6.18`) to `60.4 Mbps` (`reord = 98` on `7.3.7`) because the `ecn = false` branch attached `tbf` above `netem delay`, reordering batched dequeues under `7.3.7`. Matching the `ecn = true` hierarchy (`netem (root) -> tbf (child)`) restored `154.0 Mbps` with zero reordering.

### 1.2 Isolating 32 `rdma_rxe` Host Stacks Inside One VM

Running 16–32 isolated RDMA hosts (`h0..h31`) inside one NixOS VM required handling three `rdma_rxe` namespace quirks:

1. **`rdma system set netns exclusive` vs. `opensm`:** Linux defaults to `shared` RDMA device mode across namespaces, which would short-circuit the fabric over loopback RDMA. Switching to `exclusive` must run before creating namespaces, and NixOS’s `hardware.infiniband.enable = true` starts `opensm` in `init_net` (blocking `exclusive` with `EBUSY`). [`nix/tests/flowlet.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.nix) instead loads `rdma_rxe` + `ib_uverbs` directly and links `/etc/libibverbs.d` from `${pkgs.rdma-core}/etc/libibverbs.d`.
2. **Split netdev vs. IB device registration:** `ip netns exec h0 rdma link add rxe_h0 type rxe netdev eth0` binds `h0`’s `eth0`, but registers `rxe_h0` inside `init_net` until moved explicitly via `rdma dev set rxe_h0 netns h0`.
3. **Zero-sysfs GID and counter queries:** Because child namespaces inherit the root `/sys/class/infiniband` mount, [`roce_bench.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/roce_bench.c) queries IPv4-mapped RoCEv2 GIDs via `ibv_query_gid_table` (`/dev/infiniband/uverbs*`), pre-connects $Q \in \{1, 4, 8\}$ `IBV_QPT_RC` QPs per flow with distinct `grh.flow_label` entropy (`grh.traffic_class = 0x02` `ECT(0)`), verifies a `"RDMW"` DMA canary in the responder’s `ibv_mr`, and reads `out_of_seq_request`, `rcvd_seq_err`, and `duplicate_request` deltas via RDMA netlink (`rdma statistic show -j`).

---

## 2. IBTA BTH PSN `FlowCut`, ICRC-Invariant `BECN`, and Collision-Escape

### 2.1 Parsing `UDP/4791` BTH + AETH Without Breaking `ICRC`

In [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c), when `flowlet_egress` / `flowlet_ingress` sees inner `UDP/4791`, it pulls the 12-byte IBTA `BTH` (and 4-byte `AETH` on `RC_ACKNOWLEDGE` `0x11`) into linear `skb` data *(wrapping `UDP/4791` in outer `UDP/4799` via host `tc` eBPF works because software `rdma_rxe` emits kernel `skb`s; kernel-bypass hardware NICs like ConnectX `mlx5` bypass host `tc` and would instead rotate the QP’s native RoCEv2 `udp.sport` / `flow_label` via `ibv_modify_qp` or NIC eSwitch rules)*:

- **Control-frame pinning:** Returning `RC_ACKNOWLEDGE` (`0x11`) and `CNP` (`0x80` / `0x81`) packets keep `flowlet_id = 0` with zero EDT delay.
- **ICRC-invariant `BTH.BECN` echoing:** Hardware NICs emit `CNP` (`0x81`) in firmware on IP `CE`, whereas software `rdma_rxe` does not. Per IBTA Annex A17, RoCEv2’s 32-bit Invariant CRC (`ICRC`) masks `IP.TTL`, `IP.TOS`, `UDP.Checksum`, `BTH.FECN`, and `BTH.BECN` (`bit 6` of `bth[4]`, `0x40`) to `1`s. When responder `flowlet_ingress` decapsulates an outer packet carrying RFC 6040 `CE`, responder `flowlet_egress` sets `bth[4] |= 0x40` on the next returning `RC_ACKNOWLEDGE` (`uh->check == 0`), closing the ECN loop in under one RTT without recomputing `ICRC`.
- **24-bit `pipe_drained` check:** On our first `roce-allreduce-ring` test, `221/258` cuts hit `cut_timeout` because `last_ack_psn` had already caught up to `max_psn_sent` at the end of a WQE burst, leaving `FC_DRAINING` waiting for an ACK that had already arrived. Checking `pipe_drained = dup_acks && psn_geq(last_ack_seq, max_seq_sent)` (signed 24-bit modular `((a - b) & 0x800000) == 0`) switches immediately with zero EDT hold whenever no un-ACKed PSNs remain in flight, while Go-Back-N retransmissions (`!is_fresh_psn`) bypass EDT holds unconditionally. In `roce_verify`, BTH PSN `FlowCut` reached `97.9%` ACK-confirmed drains and cut `PSN Seq Err` NAKs by `90.6%` relative to byte-switched flowlets.

### 2.2 Why `gap = 10 ms` Hurt RPC Mice and Motivated `escape` (`gap = 0, cd = 50 ms`)

In `roce-4qp-flowcut-cnp` (`gap_ns = 10 ms, cooldown_ns = 10 ms`), `64 KB` RDMA RPC mice with `25 ms` inter-RPC think time triggered `5,000–10,300` idle-gap switches per cell (`25 ms > 10 ms`), re-rolling uncongested shortest-path mice onto elephant-congested links and nearly doubling mouse `p50` FCT (`25.6 → 47.8 ms`).

Setting **`gap_ns = 0, max_bytes = 0, cooldown_ns = 50 ms`** (`roce-{1,4,8}qp-escape`) keeps uncongested QPs pinned across arbitrary RPC think times (`gap_switches = 0`) and switches only on `ECN CE -> BTH.BECN` or `0x60` NAKs at most 20 times/second:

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

### 3.1 Multi-Seed Throughput (`K = 3`, `regular/16/6`) and 32-Switch Scale (`regular/32/6`)

`campaign-11-roce-seed{1,3,4}` ran $K = 3$ graph seeds $\times$ 3 reps (`9` runs/cell, reporting mean $\pm$ between-seed SD) at `25 Mbit/s` alongside `campaign-11-roce-32-d6` (`32` switches, `15 Mbit/s`, `2` reps/cell):

| Pattern & Fabric | Treatment | `spf_ecmp` | Unweighted `spraypoint` | `spraypoint_nd4` | **`spraypoint_ad` (`[2..16]`)** | Summary |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| **`16r` `elephant-pairs`** ($K=3$) | `roce-1qp-per-packet` | `37.0 ± 1.4` | `1.0 ± 0.0` | `3.1 ± 1.2` | `7.5 ± 2.9` | 91%–99% Go-Back-N spraying collapse |
| **`16r` `elephant-pairs`** ($K=3$) | `roce-1qp-flowcut-cnp` | `52.2 ± 0.1` | `42.5 ± 0.9` | `50.8 ± 0.7` | `51.4 ± 0.7` | 10ms cooldown over-pauses `1 QP` (`668` cuts) |
| **`16r` `elephant-pairs`** ($K=3$) | `roce-1qp-escape` | **`79.9 ± 0.3`** | `60.9 ± 2.3` | `77.6 ± 0.9` | `75.9 ± 0.3` | `+48%–53%` over `flowcut-cnp`, `-56%` cuts |
| **`16r` `elephant-pairs`** ($K=3$) | `roce-1qp-static` | `84.7 ± 0.7` | `72.7 ± 11.9` | **`85.0 ± 1.0`** | `83.8 ± 1.7` | Single-QP line-rate ceiling (`~4 × 21 Mbps`) |
| **`16r` `elephant-pairs`** ($K=3$) | **`roce-4qp-static`** | `78.4 ± 0.4` | **`147.4 ± 21.9`** | `101.9 ± 6.9` (`108.9` esc) | `130.8 ± 13.7` | `1.67×–1.88×` SPF (`spf_ecmp` drops `-7%`) |
| **`16r` `elephant-pairs`** ($K=3$) | **`roce-8qp-static`** | `61.4 ± 0.3` | **`165.3 ± 11.6`** | `100.1 ± 4.6` (`103.7` esc) | `142.1 ± 10.9` | `2.31×–2.69×` SPF (`spf_ecmp` drops `-28%`) |
| **`16r` `skewed-perm`** ($K=3$) | `roce-1qp-flowcut-cnp` | `193.1 ± 4.8` | `132.7 ± 1.3` | `174.7 ± 3.0` | `184.6 ± 4.3` | `0.650` peak util (`-30%` vs `1qp-static`) |
| **`16r` `skewed-perm`** ($K=3$) | `roce-1qp-escape` | **`242.3 ± 9.2`** | `162.0 ± 3.5` | `218.5 ± 6.3` | `233.5 ± 4.9` | `+26.5%` vs `flowcut-cnp`, 7× tighter SD than static |
| **`16r` `skewed-perm`** ($K=3$) | `roce-1qp-static` | `261.5 ± 38.0` | `195.1 ± 27.4` | **`266.6 ± 32.9`** | `259.5 ± 34.6` | High seed variance (`±33–38 Mbps`) |
| **`16r` `skewed-perm`** ($K=3$) | `roce-4qp-escape` | **`313.5 ± 7.4`** | `249.6 ± 2.8` | `304.7 ± 4.6` | `307.2 ± 8.2` | `0` gap switches (vs. `7,047` on `flowcut-cnp`) |
| **`16r` `skewed-perm`** ($K=3$) | **`roce-4qp-static`** | `346.9 ± 15.0` | `281.9 ± 10.4` | `340.9 ± 29.9` | **`356.3 ± 15.6`** | `#1` overall, beats `spf_ecmp` |
| **`16r` `all-pairs`** ($K=3$) | `roce-1qp-static` / `escape` | **`376.7` / `317.1`** | `206.4` / `198.3` | `309.7` / `285.0` | `325.6` / `286.9` | `ad` erases 70% of unweighted `all-pairs` hop tax |
| **`32r` `elephant-pairs`** (`15M`) | `roce-1qp` / `4qp` / **`8qp-static`** | `51.5` / `40.9` / `30.6` | `48.5` / `107.3` / **`121.2`** | `51.4` / `87.5` / `102.5` | `51.0` / `99.4` / `114.0` | `3.73×–3.96×` SPF at `8qp` (`spf_ecmp` drops `-41%`) |
| **`32r` `skewed-perm`** (`15M`) | `roce-1qp-escape` / **`4qp-static`** | `278.4` / **`338.4`** | `161.6` / `263.9` | `250.3` / `322.1` | `267.6` / `337.6` | `ad` matches `spf_ecmp` (`-0.2%`), `-33%` NAKs on `1qp-esc` |

Four results drive the table:

1. **Per-packet spraying collapses in-order RoCEv2 (`-91%` to `-99%`):** `roce-1qp-per-packet` drops from `72.7–85.0 Mbps` to `1.0–7.5 Mbps` as shorter-path packets trigger continuous `0x60` Go-Back-N rewinds.
2. **Multi-QP self-collapse under `spf_ecmp`:** Collective libraries (NCCL, UCC) open 4–8 QPs per peer assuming ECMP can spread them across spines. Between adjacent switches on a flat expander, there is only one 1-hop shortest path: opening 8 QPs pushes eight RDMA requester rings into one 64 KB queue, raising `PSN Seq Err` NAKs 40× (`38 → 1,519` at 16 switches) and dropping `spf_ecmp` goodput by `28%` at 16 switches and `41%` at 32. Under `spraypoint_ad`, the four congested ingress switches drop to $\gamma_r = 2$ and spread those QPs across detours (`2.31×` SPF at 16 switches, `3.73×` at 32).
3. **`1qp-escape` cuts `1qp-static` seed variance 7×:** On `16r skewed-permutation`, `roce-1qp-escape` narrows between-seed SD from `±34.6 Mbps` (`1qp-static`) to `±4.9 Mbps` while cutting 32-switch NAKs by `33%` (`1,730 → 1,166`).
4. **Static `4qp-static` vs. `4qp-escape` on continuous bulk writes:** Once 4 QPs already spread static entropy across 4 paths, `roce-4qp-static` leads `roce-4qp-escape` by `14%–17%` on continuous `roce-write` (`356.3` vs. `307.2 Mbps` at 16r) because `2–4 ms` PSN drain holds briefly idle 25% of a pair’s QPs without adding steady-state spatial diversity.

### 3.2 Campaign 11C: `Ring-AllReduce`, Mixed 64 KB RPC Mice, and 12s Phase Shifts

| Workload & Metric (`regular/16/6`, 3-rep mean) | Treatment | `spf_ecmp` | Unweighted `spraypoint` | `spraypoint_nd4` | **`spraypoint_ad` (`[2..16]`)** |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **`Ring-AllReduce` goodput / barrier** | `roce-1qp-per-packet` | `36.2` / `7,003 ms` | `0.0` / `7,008 ms` | `0.6` / `7,007 ms` | `11.7` / `7,004 ms` |
| **`Ring-AllReduce` goodput / barrier** | `roce-1qp-static` | `55.8` / `5,834 ms` | `47.3` / `6,304 ms` | **`65.1` / `5,818 ms`** | `51.4` / `6,038 ms` |
| **`Ring-AllReduce` goodput / barrier** | `roce-1qp-escape` | `58.0` / `5,835 ms` | `66.2` / `5,793 ms` | **`63.9` / `5,678 ms`** | `59.0` / `5,788 ms` |
| **`Ring-AllReduce` goodput / barrier** | `roce-4qp-static` | `69.1` / `5,988 ms` | **`88.4` / `5,474 ms`** | `85.2` / `5,640 ms` | `77.9` / `5,873 ms` |
| **`Ring-AllReduce` goodput / barrier** | `roce-4qp-escape` | `76.1` / `5,773 ms` | `82.6` / `5,686 ms` | **`86.4` / `5,693 ms`** | `83.1` / `5,725 ms` |
| **`Ring-AllReduce` goodput / barrier** | **`roce-8qp-escape`** | `75.9` / `5,887 ms` | **`95.8` / `5,326 ms`** | `90.6` / `5,568 ms` | `83.2` / `5,854 ms` |
| **`roce-mixed-fct` goodput & mice p50/p99** | `roce-1qp-per-packet` | `64.3` (`30.4 / 1465 ms`) | `3.7` (`2162 / 2732 ms`) | `7.6` (`1065 / 2082 ms`) | `15.5` (`435 / 1916 ms`) |
| **`roce-mixed-fct` goodput & mice p50/p99** | `roce-1qp-static` | **`199.0`** (`22.5 / 198.9 ms`) | `136.8` (`26.6 / 404.3 ms`) | `171.4` (`24.5 / 236.2 ms`) | `175.1` (`23.5 / 217.1 ms`) |
| **`roce-mixed-fct` goodput & mice p50/p99** | `roce-1qp-escape` | **`183.6`** (`22.5 / 180.7 ms`) | `117.3` (`33.8 / 289.0 ms`) | `151.3` (`24.5 / 227.1 ms`) | `168.9` (`22.9 / 198.4 ms`) |
| **`roce-mixed-fct` goodput & mice p50/p99** | `roce-4qp-static` | `150.7` (`86.9 / 208.5 ms`) | **`188.2`** (`35.9 / 190.1 ms`) | `179.8` (`57.3 / 198.4 ms`) | `185.2` (`38.3 / 179.9 ms`) |
| **`roce-mixed-fct` goodput & mice p50/p99** | **`roce-8qp-escape`** | `159.3` (`32.0 / 175.1 ms`) | `187.7` (`37.5 / 182.4 ms`) | `186.6` (`30.9 / 170.4 ms`) | **`188.7` (`34.5 / 166.5 ms`)** |
| **`12s Phase-Shift` (`P1 / P2 / P3` Mbps)** | **`roce-4qp-escape`** (`0` gap) | `170.0` (`78.7 / 352.6 / 78.7`) | `190.5` (`134.3 / 296.6 / 140.5`) | `187.9` (`108.1 / 347.5 / 108.0`) | **`202.3`** (`128.9 / 346.0 / 131.9`) |
| **`12s Phase-Shift` (`P1 / P2 / P3` Mbps)** | `roce-4qp-flowcut-cnp` | `170.0` (`79.1 / 352.3 / 78.6`) | `188.6` (`136.5 / 287.6 / 141.7`) | `194.0` (`116.4 / 350.2 / 115.3`) | **`207.9`** (`133.1 / 354.1 / 136.4`) |
| **`12s Phase-Shift` (`P1 / P2 / P3` Mbps)** | **`roce-8qp-escape`** (`0` gap) | `142.0` (`65.1 / 296.1 / 64.6`) | **`200.5`** (`148.6 / 289.3 / 163.7`) | `165.3` (`103.2 / 292.8 / 99.9`) | `187.4` (`128.6 / 300.9 / 132.6`) |

- **`Ring-AllReduce` and the `8qp-escape` $\rho_r$ tradeoff:** On `1 QP`, `escape` reduced barriers across every SprayPoint policy (`-140` to `-511 ms`), and `8qp-escape` beat every `spf_ecmp` cell (`5,326–5,854 ms` vs. `5,773–6,034 ms`). Notice why unweighted `spraypoint` (`5,326 ms`) and `nd4` (`5,568 ms`) finished ahead of `spraypoint_ad` (`5,854 ms`) on `8qp-escape` Ring (and `200.5` vs. `187.4 Mbps` on `8qp-escape` Phase-Shift): when all 16 ranks transmit concurrently, transit $\rho_r \ge 1.35$ tightens `spraypoint_ad` toward $\gamma_r = 16$, which helps `4qp` diffuse goodput (`202.3` vs. `190.5 Mbps`) but leaves 8 QPs fewer wide-open detours to escape straggler collisions.
- **Mixed 64 KB RPC mice + elephants:** `roce-1qp-escape` held `spraypoint_ad` mouse `p50` at `22.9 ms` (matching `spf_ecmp`’s `22.5 ms`), while `spraypoint_ad` + `roce-8qp-escape` posted the best combined result in the suite (`188.7 Mbps` goodput and `166.5 ms` mouse `p99`, ahead of every `spf_ecmp` cell at `175.1–215.6 ms`) because splitting each `64 KB` RPC into eight `8 KB` single-burst QP writes lets collided slices drain or escape in one RTT.

---

## 4. One Router Control Plane Across TCP, MPTCP, and RoCEv2

Nothing inside `spraypointd` (`crates/spraypoint-core`, `crates/spraypoint-linux`, `crates/spraypointd`) changed for Campaign 11: the exact `spraypoint_ad` (`[2..16]`) binary from [Part 10](10-adaptive-wcmp.md) governed five distinct transport loops without L4 packet inspection or parameter retuning:

| Transport Stack (`sokk-02` Campaigns 10 & 11) | Congestion / Ordering Mechanics | `16r` 12s Phase-Shift (`ad` vs. `spf_ecmp`) | `16r` $K=3$ `skewed-perm` (`ad` vs. `spf_ecmp`) | `32r` `regular/32/6` `skewed-perm` (`ad` vs. `spf_ecmp`) | `32r` `regular/32/6` Elephants (`ad` vs. `spf_ecmp`) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **TCP CUBIC + MPTCP** | Loss/ECN AIMD window + subflows | **`200.0` vs. `161.6`** (`+23.8%`, `mptcp-4`) | `294.1` vs. `303.9` (`-3.2%`) | `321.9` vs. `338.5` (`-4.9%`; `ad12` `328.2`) | **`110.8` vs. `51.6` (`2.15×`)** |
| **TCP DCTCP + MPTCP** | Proportional ECN window + subflows | **`190.8` vs. `152.4`** (`+25.2%`, `mptcp-4`) | `303.1` vs. `312.5` (`-3.0%`) | `335.9` vs. `344.1` (`-2.4%`) | **`127.3` vs. `51.4` (`2.48×`)** |
| **TCP BBR + MPTCP** | Model-based rate pacing + subflows | **`179.5` vs. `144.7`** (`+24.1%`, `mptcp-8`) | `307.3` vs. `314.4` (`-2.3%`) | `341.5` vs. `354.4` (`-3.6%`) | **`99.8` vs. `45.1` (`2.21×`)** |
| **RoCEv2 `4–8 QP` Static** | Fixed QP striping + strict `ePSN` Go-Back-N | *(stationary mode)* | **`356.3` vs. `346.9`** (`+2.7%`) | `337.6` vs. `338.4` (`-0.2%`) | **`114.0` vs. `30.6` (`3.73×`)** (`8qp`) |
| **RoCEv2 `4–8 QP` Escape** | `BTH.BECN` + `PSN`-drained collision cuts | **`202.3` vs. `170.0`** (`+19.0%`, `4qp`) / **`187.4` vs. `142.0`** (`+32.0%`, `8qp`) | `307.2` vs. `313.5` (`-2.0%`) | `278.7` vs. `284.1` (`-1.9%`) | **`76.0` vs. `41.5` (`1.83×`)** (`4qp`) |

Two architectural boundaries explain why one daemon covers all five rows:
1. **L2/L3 byte conservation ($\rho_r \approx f \cdot \bar{L}$) is transport-agnostic:** Dividing non-$k^*$ fabric ingress by host injection cancels link rate $C$, switch radix $d$, and sender pacing $g$ whether traffic comes from BBR, MPTCP, or `IBV_WR_RDMA_WRITE` rings.
2. **Timescale separation (switches own `100 ms` spatial weights; endpoints own nanosecond L4 ordering):** Switches inspect zero L4 headers, maintain zero per-flow state, and run one shallow `1 ms` `fq_codel` ECN queue with no lossless PFC silos. Each endpoint picks the entropy schedule its L4 sequence check tolerates:

| Workload Class | TCP / MPTCP Host Mode ([Parts 8–10](10-adaptive-wcmp.md)) | In-Order RoCEv2 Host Mode (Part 11) | Mechanism |
| :--- | :--- | :--- | :--- |
| **Per-packet spraying (`MODE_PER_PACKET`)** | Avoid (TCP reordering overhead) | Never use (`91%–99%` Go-Back-N collapse) | `ePSN` receivers NAK shorter-path overtakes without DDP/UEC hardware |
| **Bulk elephants & permutations** | `mptcp-4/8-static` or `mptcp-8-ecn-25ms` (`1.6×–3.0×` SPF) | `roce-4qp-static` (permutations) or `roce-8qp-static` (elephants, `2.3×–4.0×` SPF) | 4–8 independent QP `flow_label` hashes fill detours with zero drain pauses |
| **Single-QP / single-socket RPCs** | `flowcut-ecn-only` (`cd = 15 ms`) | `roce-1qp-escape` (`gap = 0, cd = 50 ms`) | Zero idle-gap re-rolls keep shortest-path mice pinned (`22.9 ms` p50) while escaping collisions |
| **Collectives & mixed mice + elephants** | `flowcut-ecn-only` (`1,652–1,773 ms` barrier) | `roce-4qp-escape` / `roce-8qp-escape` (`gap = 0, cd = 50 ms`) | Multi-QP striping + PSN-drained collision cuts (`188.7 Mbps`, `166.5 ms` mouse `p99`) |

Next, [Part 12](12-same-budget-zero-spines.md) puts flat SprayPoint expanders head-to-head against Leaf-Spine Clos at identical cable budgets in software RoCEv2, while physical ConnectX NIC and switch-ASIC offload remain open hardware milestones.

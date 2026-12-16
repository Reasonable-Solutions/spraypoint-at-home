# Part 8: Ordered Chaos at Home — Flowlets, FlowCut, RFC 6040 ECN, and MPTCP in 638 Lines of `tc` eBPF

*Part 8 of [SprayPoint at Home](./). Previous: [Part 7: Changing Engines in Mid-Air](07-changing-engines-in-mid-air.md). Next: [Part 9: Killing the Hop Tax](09-killing-the-hop-tax.md).*

Parts 3–7 converged on two fixed-demand results:
- Unweighted SprayPoint pays a ~50–70% hop-work tax, so uniform `all-pairs` traffic loses.
- On sparse permutations and colliding elephant pairs, SprayPoint cuts expected bottleneck concentration 2–3×, yet a single pinned flow per pair still loses because an indivisible stream hashes onto one path.

In simulation, passing `--flows-per-pair 16` fixes that in one flag. Real applications open a single TCP socket (`iperf3`, storage replication, single-ring `nccl`) and stream back-to-back segments that 5-tuple ECMP pins to one path.

To test single-socket and multi-subflow transports over unmodified Linux 6.18 router FIBs, we implemented idle/byte flowlets, ACK-confirmed **FlowCut** drain-and-switch ([*FlowCut Switching*, 2026](https://spcl.inf.ethz.ch/Publications/.pdf/Flowcut_Latest.pdf)), and packet spraying ([*Ordered Chaos*, Bonato et al., SC26](https://spcl.inf.ethz.ch/Publications/.pdf/bonato-ordered-chaos.pdf); [*Rondo*, arXiv:2611.04594](https://arxiv.org/abs/2611.04594)) in 638 lines of host-side `tc` eBPF ([`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c)) alongside Linux 6.18 MPTCP, and evaluated UDP, CUBIC, DCTCP, and BBR across 16- and 32-router degree-6 KVM fabrics ([`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md), [`docs/literature.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/literature.md)).

---

## 1. Host-Only Entropy Over Unmodified Router FIBs (`flowlet.bpf.c`)

All routers in the KVM fabric (`regular/16/6`, $p = 2, h = 2, \ell = 1$) run unmodified Linux 6.18 kernel FIBs programmed by `spraypointd` (tables `10000` / `10001`, shared `NHA_GROUP`s, `fib_multipath_hash_policy=1`). Each *host* namespace attaches [`flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) to `eth0` via `tc clsact`:

1. **`tc/egress`:** Looks up the inner IPv4 5-tuple in a 65,536-entry LRU map, updates `flowlet_id` per active mode (`STATIC`, `FLOWLET`, `PER_PACKET`, or `FLOWCUT`), prepends a 28-byte outer IPv4+UDP header (`dport = 4799`, `sport = 0x8000 | (mix64(seed, flowlet_id, 5-tuple) & 0x7fff)`), copies inner ECN bits (`outer_ip->tos = inner_tos & 0x03`) per **RFC 6040**, and calls `bpf_set_hash_invalid(skb)` so routers hash the outer UDP source port.
2. **`tc/ingress`:** Strips the outer header on `dport = 4799`, folds outer `CE` (`0x03`) marks onto the inner IPv4 header with incremental `bpf_l3_csum_replace`, and tracks returning TCP `ACK`s in the shared `flow_map`.

Sharing `flow_map` across egress and ingress lets eBPF drive ACK-clocked **FlowCut** (`MODE_FLOWCUT`) without patching the kernel TCP stack: when a cut triggers—by byte threshold or congestion feedback (`FC_FLAG_ECN_TRIGGER` on TCP `ECE` / `FC_FLAG_DUPACK_TRIGGER` on 3 pure dup-ACKs, 15 ms cooldown)—egress records `cut_seq = max_seq_sent`, rotates `flowlet_id`, enters `FC_DRAINING`, and holds post-cut segments via Linux `sch_fq` Earliest Departure Time (`bpf_skb_set_tstamp`) using an in-BPF EWMA RTT estimate until ingress sees `ack_seq >= cut_seq`.

To prevent virtual `veth` artifacts, [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py) enforces five controls across this and all subsequent KVM campaigns:
- **1-MSS segments:** `gso_max_segs 1` and `tso/gso/gro/tx/rx off` on all endpoints.
- **Zero fragmentation:** `veth` MTU 1560 with host routes locked to `mtu lock 1460 advmss 1420`.
- **Shaped bottlenecks:** `tc tbf` rate shaping (100 Mbit/s for UDP bursts; 25 Mbit/s at 16 switches and 15 Mbit/s at 32 switches for closed-loop TCP/RDMA) plus 1 ms/hop `netem` delay ($\Delta\text{RTT} \approx 2\text{–}4\text{ ms}$).
- **Packet-capture verification:** `tcpdump` across all router namespaces verifies against `spraypointctl dump` that one inner 5-tuple uses 1 first hop (0.00% OOO) in `static` mode and all 6 permitted first hops (0.00% OOO) under gap and byte rotation.

---

## 2. UDP Bursts and the `netem` Bufferbloat Trap

On 100 Mbit/s `regular/16/6`, paced **UDP bursts** matched the fixed-demand simulator directly:
- **`SPF-ECMP` (`skewed-permutation`):** Bottleneck links hit peak utilization 0.89–0.90 and dropped 9.6–10.4% of packets.
- **SprayPoint `gap-2ms`:** Flowlets cut peak utilization to 0.36–0.40 and delivered 0.00% loss.
- **`all-pairs` negative control:** SprayPoint transmitted 25–30% more fabric bytes and trailed `SPF-ECMP`.

Switching to **saturated bulk TCP (25 Mbit/s links)** initially exposed the queueing pathology analyzed in *Rondo* (`arXiv:2611.04594`): `netem` inherited a 2,000-packet queue limit (~960 ms of standing bufferbloat), blowing $\Delta\text{RTT}$ past Linux’s reordering window whenever a flow changed paths and dropping CUBIC byte-cut goodput below 100 Mbps. Bounding queue depth and enabling shallow `fq_codel` ECN marking (`ce_threshold = 1000 us`, ~2–3 packets at 25 Mbit/s) let Linux 6.18’s RACK-TLP absorb SprayPoint’s 2–3 ms hop-length spread.

---

## 3. Colliding TCP Elephants: FlowCut vs. MPTCP

All measurements in Part 8 are single-seed (`seed = 1, n = 1`) exploratory runs; multi-seed $K = 5 \times 3$ replication follows in [Part 9](09-killing-the-hop-tax.md), and full CUBIC / DCTCP / BBR breakdown tables live in [`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md). On four colliding adjacent `elephant-pairs` (`regular/16/6`, 25 Mbit/s, 1 ms ECN):

| Treatment (`elephant-pairs`, `regular/16/6`) | SprayPoint CUBIC | SprayPoint DCTCP | `SPF-ECMP` CUBIC | SprayPoint Peak Util |
| --- | ---: | ---: | ---: | ---: |
| **`static-1`** (1 pinned TCP socket) | 64.6 Mbps | 88.3 Mbps | 89.6 Mbps | 0.96 |
| **`gap-5ms`** (idle-gap flowlets) | 79.5 Mbps | — | 89.4 Mbps | 0.75 |
| **`flowcut-256k`** (blind byte-triggered EDT drain) | 70.7 Mbps | — | 89.4 Mbps | 0.39 |
| **`mptcp-4-ecn-only`** (5 ms CoDel, `gap=0`: HoL stall) | 67.1 Mbps | 85.0 Mbps | 88.8 Mbps | 0.74 |
| **`mptcp-4-ecn-25ms`** (1 ms ECN + 25 ms fallback) | **134.6 Mbps** (1.57×) | **125.9 Mbps** (1.44×) | 85.9 Mbps | 0.69 |
| **`mptcp-8-static`** (8 subflows, 1 socket, 1 ms ECN) | **175.3 Mbps** (1.97×) | **159.2 Mbps** (1.83×) | 89.1 Mbps | 0.84 |
| **`static-16`** (16 parallel sockets, 1 ms ECN) | **211.3 Mbps** (2.47×) | **207.0 Mbps** (2.42×) | 85.5 Mbps | 0.89 |

*(BBR tracked the same ordering: 112.0 Mbps on `mptcp-4-ecn-25ms`, 118.8 Mbps on `mptcp-8-ecn-only`, and 183.8 Mbps on `static-16`, up to 232.5 Mbps / 3.24× in `tcp-sat-bbr`; without ECN, 16 uncoordinated BBR probe cycles collided and dropped `static-16` to 76.9 Mbps.)*

Four mechanisms govern these numbers:

1. **`SPF-ECMP` saturates near 85–90 Mbps:** Opening 16 TCP sockets or 8 MPTCP subflows adds zero throughput on `SPF-ECMP` because every subflow hashes onto the same 1-hop bottleneck (peak utilization 0.95–0.99).
2. **Migration $\neq$ aggregation:** Continuously backlogged TCP rarely idles for 5 ms (`gap-5ms` switched only 123 times), and while single-stream `FlowCut` cuts bottleneck utilization from 0.96 to 0.39, a single TCP stream occupies at most one 25 Mbit/s path at any instant and pauses during each EDT drain.
3. **Shallow 1 ms ECN + 25 ms fallback gap unlock single-socket MPTCP:** Under default 5 ms CoDel, delayed `CE` marks caused 3–16× more DCTCP retransmits and let `mptcp-4-ecn-only` stall when a subflow pinned onto a congested link without fresh `CE` transitions. Marking at 1 ms and adding a 25 ms idle fallback (`*-ecn-25ms`) eliminated those stalls across CUBIC, DCTCP, and BBR.
4. **2× fabric scale (`regular/32/6`, 96 links):** Doubling the fabric to 32 routers kept `SPF-ECMP` capped at 81–91 Mbps while lifting single-socket `mptcp-8-static` to 173.2 Mbps CUBIC (1.97×), 162.5 Mbps DCTCP (1.84×), and 156.4 Mbps BBR (1.92×—doubling from 16 switches once 96 links gave 8 subflows disjoint queues).

---

## 4. `skewed-permutation`: ECN-Only FlowCut vs. Elastic TCP Hop Tax

When all 16 pairs transfer concurrently (`skewed-permutation`, 20% heavy pairs, 80% lighter pairs), fabric concurrency is already high without extra subflows:

| Treatment (`skewed-permutation`, `regular/16/6`, 1 ms ECN) | CUBIC | DCTCP | BBR | CUBIC Peak Util |
| --- | ---: | ---: | ---: | ---: |
| **SprayPoint `flowcut-64k`** (blind byte cuts) | 71.3 Mbps | — | 198.0 Mbps | 0.17 |
| **SprayPoint `flowcut-ecn`** (5 ms idle gap + ECN) | 194.3 Mbps | 187.3 Mbps | 220.2 Mbps | 0.43 |
| **SprayPoint `flowcut-ecn-only`** (`gap = 0`, ECN only) | **214.1 Mbps** | **222.2 Mbps** | **239.4 Mbps** | 0.46 |
| **SprayPoint `mptcp-8-static`** (8 subflows/host) | 178.7 Mbps | 159.6 Mbps | 161.4 Mbps | 0.66 |
| **`SPF-ECMP` `flowcut-ecn-only`** | **278.3 Mbps** | **282.7 Mbps** | **294.4 Mbps** | 0.87 |

- **ECN-only FlowCut (`gap_ns = 0`) leads every SprayPoint mode:** Blind byte cuts pause uncongested streams, and a 5 ms idle timer triggers 4,400–5,500 gratuitous re-hashes per run. Disabling idle-gap switches (`flowcut-ecn-only`) outperformed 8-subflow MPTCP across all three CCs (and did the same on 32-switch `regular/32/6`, cutting BBR retransmits 11×).
- **Why `SPF-ECMP` still leads aggregate goodput by 20–30%:** Fixed-demand peak utilization measures headroom before the *first* link saturates; closed-loop elastic TCP does not offer fixed demand. Under `SPF-ECMP`, uncongested 1-hop pairs expand their windows to fill spare links at 1.0 hop/byte even while colliding pairs bottleneck at 0.96 utilization. Under unweighted 1:1 SprayPoint, every detour packet consumes ~2.6 fabric hops of shared bandwidth, taxing every other active pair.

[Part 9](09-killing-the-hop-tax.md) scales this KVM harness across 5 graph seeds, Clos/Fat-Tree baselines, 64 KB RPC mice, `Ring-AllReduce`, mid-run link blackholes, and 128 Linux routers—then programs topology-only `NHA_GROUP` WCMP weights to cut that hop tax directly in the router FIB.

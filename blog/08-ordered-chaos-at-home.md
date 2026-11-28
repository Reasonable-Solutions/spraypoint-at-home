# Part 8: Ordered Chaos at Home — Flowlets, FlowCut, RFC 6040 ECN, and MPTCP in 638 Lines of `tc` eBPF

*Part 8 (Finale) of [SprayPoint at Home](./). Previous: [Part 7: Changing Engines in Mid-Air](07-changing-engines-in-mid-air.md).*

Across Parts 3–7, millions of flow simulations converged on one sharp thesis:

- SprayPoint’s extra paths carry a ~50–70% hop-work tax, so **all-pairs traffic always loses** under equal weights.
- On **sparse permutation or colliding elephant pairs**, SprayPoint has 2–3× lower bottleneck concentration *in expectation*—**but a single pinned flow per pair (`1 flow ID`) loses anyway**, because an indivisible elephant lands on one path while finite-flow variance inflates the peak!

In simulation, changing `--flows-per-pair` from `1` to `16` or `64` fixes that instantly. In a real datacenter or homelab cluster, applications open **one TCP socket** (`iperf3`, `nccl` single-ring, storage replication, `ssh`) and blast a continuous stream of bytes. Five-tuple ECMP pins every packet of that socket to one path.

So for the finale of this project, I took three 2026 multipath transport ideas—**idle/byte flowlets**, **ACK-confirmed FlowCut drain-and-switch** ([*FlowCut Switching*, 2026](https://spcl.inf.ethz.ch/Publications/.pdf/Flowcut_Latest.pdf)), and **ordered multipath subflows / queue-bounded packet spraying** ([*Ordered Chaos*, Bonato et al., SC26](https://spcl.inf.ethz.ch/Publications/.pdf/bonato-ordered-chaos.pdf); [*Rondo*, arXiv:2611.04594](https://arxiv.org/abs/2611.04594))—implemented them in **638 lines of host-side `tc` eBPF** ([`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c)) plus Linux 6.18 MPTCP, and threw real UDP, TCP CUBIC, DCTCP, and BBR traffic across 16- and 32-router degree-6 KVM fabrics ([`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md), [`docs/literature.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/literature.md)).

The results simultaneously **validated** our simulator’s elephant/all-pairs physics—reaching **3.24× `SPF-ECMP` with 16 sockets**, **1.97× on a single 8-subflow MPTCP socket with shallow ECN**, and **1.68× on a single sprayed TCP socket**—and **exposed a crucial divergence between fixed-demand headroom and closed-loop elastic TCP**.

---

## Zero-router-change entropy: how `flowlet.bpf.c` works

I didn’t want to cheat by replacing router forwarding with eBPF. All 16 routers in the KVM fabric (`regular/16/6, seed=1, p=2, h=2, levels=1`) run **100% unmodified Linux 6.18 kernel FIBs** programmed by `spraypointd` (tables `10000` / `10001`, shared nexthop groups, `fib_multipath_hash_policy=1`).

Instead, each *host* namespace attaches [`flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) to `eth0` via `tc clsact` (always returning `TC_ACT_OK`):

1. **`tc/egress`:** Looks up the inner IPv4 5-tuple in a 65,536-entry LRU BPF map, updates `flowlet_id` according to the active switching mode (`STATIC`, `FLOWLET`, `PER_PACKET`, or `FLOWCUT`), prepends a 28-byte outer IPv4+UDP header (`dport = 4799`, `sport = 0x8000 | (mix64(seed, flowlet_id, 5-tuple) & 0x7fff)`), copies inner ECN bits (`outer_ip->tos = inner_tos & 0x03`) per **RFC 6040** so router `fq_codel` queues can mark Congestion Experienced (`CE`), and calls `bpf_set_hash_invalid(skb)` so downstream routers hash the new outer UDP source port!
2. **`tc/ingress`:** Strips the 28-byte outer IPv4+UDP header on `dport = 4799`, propagates any outer `CE` mark (`0x03`) back onto the inner IPv4 header with incremental checksum update (`bpf_l3_csum_replace`), and inspects returning TCP `ACK`s against the shared `flow_map`!

Sharing `flow_map` between `tc/egress` and `tc/ingress` lets host eBPF run **stateful, ACK-clocked FlowCut (`MODE_FLOWCUT`)** without touching the kernel TCP stack:
- When a cut triggers—either by byte threshold (`max_bytes`) or **congestion feedback** (`FC_FLAG_ECN_TRIGGER` on returning TCP `ECE` / `FC_FLAG_DUPACK_TRIGGER` on 3 pure dup-ACKs, gated by a 15 ms cooldown)—egress records `cut_seq = max_seq_sent`, rotates `flowlet_id`, enters `FC_DRAINING`, and paces post-cut segments via Linux `sch_fq` **Earliest Departure Time** (`bpf_skb_set_tstamp(skb, drain_until_ns, BPF_SKB_CLOCK_MONOTONIC)`) using an in-BPF per-flow EWMA RTT estimator (`est_rtt_ns`).
- The moment `tc/ingress` sees a returning TCP ACK with `ack_seq >= cut_seq`, the old path is proven drained in-order and `fc_state` flips back to `FC_ACTIVE` early!

### Controlling virtual-fabric confounders

Virtual `veth` benchmarks are notorious for measuring GSO super-packets or host CPU instead of network behavior. Before recording a single throughput number, the harness (`nix/tests/flowlet.py`) enforces five strict controls:
- **True 1-MSS packets:** `gso_max_segs 1` and `ethtool -K tso/gso/gro/tx/rx off` on every endpoint so `tc/egress` counts real packets, not 64 KB GSO blobs.
- **Zero fragmentation:** `veth` MTU `1560` with host routes locked to `mtu lock 1460 advmss 1420` across both `passthrough` and encapsulated runs.
- **Calibrated link bottlenecks:** Hardware-independent `tc tbf` rate shaping (`100 Mbit/s` or `25 Mbit/s`) + `1 ms/hop` propagation delay (`ΔRTT ≈ 2–4 ms` between shortest paths and SprayPoint detours).
- **Packet-capture path proof:** Before every run, `tcpdump` captures outer UDP `4799` across all 16 router namespaces and proves against `spraypointctl dump` that one inner 5-tuple uses **1 first hop** (`[1]`, `0.00%` OOO) in `static` mode and **all 6 permitted first hops** (`[1, 2, 3, 6, 9, 10]`) in `gap-2ms` (`173` switches, `0.00%` OOO) and `bytes-16k` (`358` switches).

---

## Finding 1: UDP bursts & bufferbloat confirm the physics verbatim

On our 100 Mbit/s `regular/16/6` run (`result-flowlet-regular-16`), paced **UDP burst** workloads (`skewed-permutation`) behaved *exactly* like our fixed-demand flow simulations:
- Under **`SPF-ECMP`**, colliding pairs saturated shortest-path bottlenecks (`Peak Util = 0.89–0.90`) and **dropped 9.6–10.4% of packets**.
- Under **SprayPoint `gap-2ms`**, idle-gap flowlets rotated across 3,956–3,969 bursts, slashed `Peak Util` from `0.83–0.88` down to **`0.355–0.403`**, and achieved **`0.00%` packet loss**!
- Meanwhile, **`all-pairs`** kept its negative-control promise: SprayPoint burned ~25–30% more fabric hop-work (`495–538 MB` vs. `395–412 MB`) and trailed `SPF-ECMP` across the board.

Then we switched to **link-saturated bulk TCP (`25 Mbit/s` links)**—and walked straight into the exact phenomenon *Rondo* (`arXiv:2611.04594`, Nov 2026) warns about: **transient queue bufferbloat vs. persistent hop-delay skew.**

In our first 25 Mbit/s run (`result-flowlet-tcp-sat`), `netem` inherited a 2,000-packet queue limit (~960 ms of standing bufferbloat!). Whenever a flow switched paths or sprayed packets across a bloated queue and an empty queue, $\Delta\text{RTT}$ blew past Linux’s reordering window, collapsing CUBIC byte-cut goodput to `78–99 Mbps`. Once we bounded queue depth (`42` packets $\approx 20\text{ ms}$ in `result-flowlet-tcp-sat-bbr` and ECN-enabled `fq_codel` in `result-flowlet-flowcut`), Linux 6.18’s **RACK-TLP** absorbed SprayPoint’s persistent 2–3 ms hop-count difference cleanly!

---

## Finding 2: Colliding TCP elephants — up to 1.97× single-socket (and 3.24× multi-socket) wins, and why FlowCut $\neq$ MPTCP

Look at what happens on **`elephant-pairs`** (colliding heavy TCP senders on `regular/16/6` with `25 Mbit/s` links) across our initial [`flowlet-regular-16-flowcut`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md) matrix and subsequent tuning matrices (`ordered-chaos` and shallow-ECN `dctcp-mptcp`):

| Treatment (`elephant-pairs`, CUBIC, 25 Mbit/s ECN links) | SprayPoint Goodput | `SPF-ECMP` Goodput | SprayPoint Peak Util | SprayPoint Retx / Reord |
| --- | ---: | ---: | ---: | --- |
| **`static-1`** (1 pinned TCP socket) | `64.62 Mbps` | `89.61 Mbps` | `0.960` | `124 retx / reord=29` |
| **`gap-5ms`** (idle-gap flowlets) | `79.49 Mbps` | `89.44 Mbps` | `0.750` | `103 retx` *(only 123 switches!)* |
| **`flowcut-256k`** (EDT pause + ACK drain) | `70.65 Mbps` | `89.42 Mbps` | `0.393` | `198 retx` *(127 cuts / 52 ACK-drained)* |
| **`flowcut-ecn`** (RFC 6040 CE/ECE cuts) | `77.88 Mbps` | `89.68 Mbps` | `0.682` | `150 retx` *(110 ECN triggers)* |
| **`mptcp-4-static`** (4 subflows, 1 socket!) | **`128.75 Mbps`** (**`1.44× SPF`**) | `88.76 Mbps` | `0.876` | **`115 retx / reord=29`** |
| **`per-packet`** (1 socket + RACK-TLP) | **`135.10 Mbps`** (**`1.57× SPF`**) | `86.14 Mbps` | `0.820` | `232 retx / reord=173` *(151.4 Mbps on BBR!)* |
| **`mptcp-8-ecn-only`** (8 subflows + ECN FlowCut) | **`144.60 Mbps`** (**`1.63× SPF`**) | ~`89 Mbps` | — | *14× fewer retx, 6.6× less reord than `static-16`!* |
| **`mptcp-8-static` + shallow ECN (`1 ms`)** | **`175.30 Mbps`** (**`1.97× SPF`**) | ~`89 Mbps` | — | **`16 retx`** *(159.2 Mbps / 25 retx on DCTCP!)* |
| **`static-16`** (16 parallel sockets) | **`193.21 Mbps`** (**`2.26× SPF`**) | `85.52 Mbps` | `0.891` | `901 retx` *(**232.5 Mbps / 3.24× SPF** in `tcp-sat-bbr`!)* |

Every mechanism in this table tells a clear physical story:

1. **`SPF-ECMP` hits an unbreakable shortest-path wall (`~72–90 Mbps`).** Even opening 16 parallel TCP streams (`static-16`) or enabling 4–8 MPTCP subflows (`88.8 Mbps`) buys **zero** throughput on `SPF-ECMP`, because shortest paths between those pairs bottleneck on the same links (`Peak Util = 0.96–0.99`).
2. **SprayPoint `static-1` (`64.6 Mbps`) reproduces our simulator’s single-elephant reversal**, while **`static-16` (`193–232.5 Mbps`, up to `3.24× SPF`)** proves the unmodified Linux SprayPoint FIB genuinely holds >3× the usable path capacity! *(Fun transport footnote: in `tcp-sat-bbr`, BBR `static-16` imploded to `76.9 Mbps` with `15,889` retransmits as 16 uncoordinated BBR bandwidth probes collided!)*.
3. **Why `gap-5ms` (`79.5 Mbps`) and single-stream `FlowCut` (`70.7–77.9 Mbps`) can’t unlock multi-link elephant throughput alone:**
   - A continuously backlogged bulk TCP socket almost never goes idle for 5 ms (`gap-5ms` fired only **123** times across the entire run!).
   - FlowCut **does** cut `Peak Util` (`0.960 → 0.393`) and keeps reordering low (`reord=29–35`), **but FlowCut is a *single-path migration* primitive, not a multi-link aggregator**: at any instant $t$, a single TCP flow occupies *at most one 25 Mbit/s path*, and pays an EDT drain pause every time it hops!
4. **How a single application socket actually reaches 1.44×–1.97× `SPF-ECMP` ("Ordered Chaos at home"):**
   - **Linux 6.18 MPTCP + Shallow-Queue ECN (`ce_threshold = 1000us`):** Switching router `fq_codel` to mark ECN instantaneously at `1 ms` (~2–3 packets at 25 Mbit/s) slashed DCTCP retransmits 3×–16× (`159.2 Mbps` / `25 retx` on `mptcp-8-static`) and lifted **CUBIC `mptcp-8-static` to `175.3 Mbps` (`1.97× SPF-ECMP` with just `16` retransmits)** and `mptcp-8-ecn-25ms` to **`161.8 Mbps`** (`9.6 ms` RTT)! Adding a gentle **`25 ms` fallback idle gap** eliminated `mptcp-4` head-of-line subflow stalls across CUBIC, DCTCP, and BBR (`+48%` to `+179%`) with near-zero churn on active flows (`0–64` gap switches vs. `4,400–5,800` at `5 ms`).
   - **2× fabric scale (`regular/32/6`, 32 routers / 96 links):** Scaling the fabric up 2× pushed single-socket `elephant-pairs` wins right along with it: **`160.0 Mbps`** on CUBIC (`mptcp-4-ecn-25ms`), **`156.4 Mbps`** on BBR (`mptcp-8-static`), and **`143.8 Mbps`** on DCTCP (`mptcp-8-ecn-25ms`).
   - With bounded queues (`fq_codel` / 42-pkt `netem`), **single-socket `per-packet` spraying + Linux 6.18 RACK-TLP** also reaches **`135.1–151.4 Mbps` (`1.57–1.68× SPF`)** without MPTCP!

---

## Finding 3: Pure ECN-only `FlowCut` wins the switching crown—and elastic TCP pushes back

Now look at **`skewed-permutation`** ([`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md)), where all 16 pairs transfer simultaneously (20% heavy elephant pairs, 80% lighter pairs sharing the same 25 Mbit/s fabric):

- **Within SprayPoint, pure ECN-only FlowCut (`gap_ns = 0`) beats *every* other mode—including `static-16` and MPTCP—across CUBIC, DCTCP, and BBR!**
  - Blind byte-triggered `flowcut-64k` pauses healthy flows constantly and collapses SprayPoint CUBIC goodput from `173.52 Mbps` (`static-1`) down to **`71.25 Mbps`**.
  - Hybrid `flowcut-ecn` (`gap_ns = 5ms` + ECN) jumped to **`201.49 Mbps`** (CUBIC) and **`227.77 Mbps`** (BBR), and **disabling the 5 ms idle-gap timer completely (`flowcut-ecn-only`, `gap_ns = 0`)** eliminated 4,400–5,800 gratuitous idle-gap churn switches per run—lifting single-socket `skewed-permutation` goodput to **`240.0 Mbps` on BBR** (`+23%` vs. `static-1`, `0.598` vs. `0.959` peak util, 2.5× fewer retransmits), **`219.5 Mbps` on CUBIC** (`0.523` peak util), and **`222.2 Mbps` on shallow-ECN DCTCP** (`10.1 ms` RTT)! When 16 pairs are already active, `flowcut-ecn-only` also beats MPTCP (`212–240` vs. `151–166 Mbps`) because extra subflows add MPTCP head-of-line coordination overhead without adding fabric concurrency.
- **And yet—across every VM run—`SPF-ECMP` still achieves higher *aggregate* `skewed-permutation` TCP goodput (`266–294 Mbps` in `flowcut`, `328–362 Mbps` in `tcp-sat-bbr`)!**

Why did SprayPoint halve `Peak Util` (`0.432` vs. `SPF-ECMP`’s `0.842–0.896`) and *still* trail `SPF-ECMP` on sum-of-all-pairs TCP goodput?

Because **closed-loop elastic TCP does not offer a fixed demand matrix!**

In every simulator study (Parts 4–6), we repeated the warning: *peak directional utilization under fixed offered demand measures headroom before the **first** link saturates—not closed-loop TCP throughput.* When 16 greedy bulk-TCP pairs share a saturated fabric without application rate-pacing or collective barriers:
1. Non-bottleneck 1-hop mouse pairs under `SPF-ECMP` expand their congestion windows to fill spare links at `1.0 hop/byte`, boosting *aggregate* goodput even while congested elephant pairs starve at `Peak Util = 0.96`.
2. Under SprayPoint, **every byte sprayed onto a 2.6-hop detour consumes 1.6× more shared fabric link bandwidth**, taxing the remaining pairs’ elastic windows across the fabric!

---

## So: Should you run SprayPoint at home?

After eight parts, three router dataplanes, 12,112 exact small graphs, 950 cross-scale topologies, thousands of LP/QP/MILP certificates, and real Linux 6.18 eBPF/MPTCP experiments, here is my honest verdict:

1. **There is no magic switch count where SprayPoint suddenly "turns good."** Even at 8–24 switches, SprayPoint works cleanly *when* local ring geometry avoids `G - N[d]` obstructions (`p >= 2, ℓ = 1` helps massively; deeper `ℓ` mostly hurts small graphs) and traffic is sparse/colliding rather than uniform all-to-all.
2. **Never run unweighted SprayPoint if your workload is uniform all-pairs or single-socket bulk TCP without multipath transport.** Uniform spray weights burn ~50–70% extra hop-capacity work (`C`); on dense matrices there is no concentration win (`Q`) to pay that tax back, and on pinned 1-socket elephants you get worse tail collisions than shortest-path ECMP.
3. **When hot rack-to-rack pairs collide (`elephant-pairs` or synchronous bursts), SprayPoint + subflow splitting (`MPTCP` / multi-QP / bounded-queue RACK spraying) crushes `SPF-ECMP` (`1.44×–3.24×`)**, and **RFC 6040 ECN-gated `FlowCut`** cleanly outperforms blind flowlet/byte switching whenever single flows must migrate without reordering.
4. **The biggest unlocked prize still sitting on the workbench is *weighted* SprayPoint in the real kernel.** [Part 5](05-the-flat-optimum-trap.md) proved that SprayPoint’s *permitted path set* matches the physical optimum ($A/P = 1.000$) even on all-pairs, and that hop-minimal + variance-coarsened weights eliminate unnecessary detours *and* tame elephant placement variance. Teaching `spraypoint-linux` (`NHA_GROUP` bucket weights) and `spraypoint-vpp` to install unequal weights—and re-running `flowlet-regular-16-flowcut`—is the natural Chapter 9.

All code, raw datasets, Nix VM tests, and replay receipts are right here in the repository. Pick any claim, run `replay` or `nix build`, and try to break it.

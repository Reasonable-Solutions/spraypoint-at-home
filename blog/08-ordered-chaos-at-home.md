# Part 8: Ordered Chaos at Home — Flowlets, FlowCut, RFC 6040 ECN, and MPTCP in 638 Lines of `tc` eBPF

*Part 8 of [SprayPoint at Home](./). Previous: [Part 7: Changing Engines in Mid-Air](07-changing-engines-in-mid-air.md). Next: [Part 9: Killing the Hop Tax](09-killing-the-hop-tax.md).*

Across Parts 3–7, millions of flow simulations converged on one sharp thesis:

- SprayPoint’s extra paths carry a ~50–70% hop-work tax, so **all-pairs traffic always loses** under equal weights.
- On **sparse permutation or colliding elephant pairs**, SprayPoint has 2–3× lower bottleneck concentration *in expectation*—**but a single pinned flow per pair (`1 flow ID`) loses anyway**, because an indivisible elephant lands on one path while finite-flow variance inflates the peak!

In simulation, changing `--flows-per-pair` from `1` to `16` or `64` fixes that instantly. In a real datacenter or homelab cluster, applications open **one TCP socket** (`iperf3`, `nccl` single-ring, storage replication, `ssh`) and blast a continuous stream of bytes. Five-tuple ECMP pins every packet of that socket to one path.

So for the next phase of this project, I took three 2026 multipath transport ideas—**idle/byte flowlets**, **ACK-confirmed FlowCut drain-and-switch** ([*FlowCut Switching*, 2026](https://spcl.inf.ethz.ch/Publications/.pdf/Flowcut_Latest.pdf)), and **ordered multipath subflows / queue-bounded packet spraying** ([*Ordered Chaos*, Bonato et al., SC26](https://spcl.inf.ethz.ch/Publications/.pdf/bonato-ordered-chaos.pdf); [*Rondo*, arXiv:2611.04594](https://arxiv.org/abs/2611.04594))—implemented them in **638 lines of host-side `tc` eBPF** ([`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c)) plus Linux 6.18 MPTCP, and threw real UDP, TCP CUBIC, DCTCP, and BBR traffic across 16- and 32-router degree-6 KVM fabrics ([`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md), [`docs/literature.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/literature.md)).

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

Look at what happens on **`elephant-pairs`** (colliding heavy TCP senders on `regular/16/6` with `25 Mbit/s` links; all Part 8 tables report single-seed `seed = 1, n = 1` exploratory matrices, replicated across $K = 5$ independent graph seeds $\times 3$ interleaved repetitions in [Part 9](09-killing-the-hop-tax.md)) across our initial [`flowlet-regular-16-flowcut`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md) matrix, the pure-ECN [`ordered-chaos`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md) matrix, and the instantaneous shallow-ECN (`ce_threshold = 1000us`) [`dctcp-mptcp`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md) matrix:

| Treatment (`elephant-pairs`, CUBIC, `regular/16/6`, 25 Mbit/s ECN links) | SprayPoint Goodput | `SPF-ECMP` Goodput | SprayPoint Peak Util | SprayPoint Retx / Reord |
| --- | ---: | ---: | ---: | --- |
| **`static-1`** (1 pinned TCP socket) | `64.62 Mbps` | `89.61 Mbps` | `0.960` | `124 retx / reord=29 (7.3ms)` |
| **`gap-5ms`** (idle-gap flowlets) | `79.49 Mbps` | `89.44 Mbps` | `0.750` | `103 retx / reord=29` *(only 123 switches!)* |
| **`flowcut-256k`** (EDT pause + ACK drain) | `70.65 Mbps` | `89.42 Mbps` | `0.393` | `198 retx / reord=35` *(127 cuts / 52 ACK-drained)* |
| **`flowcut-ecn`** (RFC 6040 CE/ECE + 5 ms gap) | `77.88 Mbps` | `89.68 Mbps` | `0.682` | `150 retx / reord=29` *(110 ECN triggers)* |
| **`mptcp-4-static`** (4 subflows, 1 socket) | **`128.75 Mbps`** (**`1.45× SPF`**) | `88.76 Mbps` | `0.876` | **`115 retx / reord=29 (10.0ms)`** |
| **`mptcp-4-ecn-25ms` (`1 ms` ECN)** | **`134.62 Mbps`** (**`1.57× SPF`**) | `85.88 Mbps` | `0.686` | **`37 retx / reord=24 (9.3ms)`** *(272/653 ACK-drained)* |
| **`per-packet`** (1 socket + RACK-TLP) | **`135.10 Mbps`** (**`1.57× SPF`**) | `86.14 Mbps` | `0.820` | `232 retx / reord=173` *(151.37 Mbps / 1.68× on BBR!)* |
| **`mptcp-8-ecn-only`** (8 subflows + ECN FlowCut) | **`144.55 Mbps`** (**`1.63× SPF`**) | `88.51 Mbps` | `0.715` | **`62 retx / reord=14 (13.1ms)`** *(462/997 ACK-drained)* |
| **`mptcp-8-ecn-25ms` (`1 ms` ECN)** | **`161.79 Mbps`** (**`1.87× SPF`**) | `86.30 Mbps` | `0.693` | **`74 retx / reord=18 (9.6ms)`** *(920/1,499 ACK-drained)* |
| **`mptcp-8-static` (`1 ms` ECN)** | **`175.28 Mbps`** (**`1.97× SPF`**) | `89.10 Mbps` | `0.835` | **`16 retx / reord=24 (12.1ms)`** *(up from 128.44 Mbps @ 5 ms CoDel)* |
| **`static-16`** (16 parallel sockets) | **`193.21 Mbps`** (**`2.26× SPF`**) | `85.52 Mbps` | `0.891` | `901 retx / reord=103` *(**211.33 Mbps / 185 retx** @ `1 ms` ECN; **232.48 Mbps / 3.24×** in `tcp-sat-bbr`!)* |

Every mechanism in this table tells a clear physical story:

1. **`SPF-ECMP` hits an unbreakable shortest-path wall (`~72–90 Mbps`).** Even opening 16 parallel TCP streams (`static-16`) or enabling 4–8 MPTCP subflows (`85.9–89.1 Mbps`) buys **zero** throughput on `SPF-ECMP`, because shortest paths between those pairs bottleneck on the same links (`Peak Util = 0.95–0.99`).
2. **SprayPoint `static-1` (`57.4–64.8 Mbps` on CUBIC) reproduces our simulator’s single-elephant reversal**, while **`static-16` (`193.2–232.5 Mbps`, up to `3.24× SPF`)** proves the unmodified Linux SprayPoint FIB genuinely holds >3× the usable path capacity! *(Fun transport footnote: in `tcp-sat-bbr`, BBR `static-16` imploded to `76.91 Mbps` with `15,889` retransmits as 16 uncoordinated BBR bandwidth probes collided!)*.
3. **Why `gap-5ms` (`79.49 Mbps`) and single-stream `FlowCut` (`70.65–77.88 Mbps`) can’t unlock multi-link elephant throughput alone:**
   - A continuously backlogged bulk TCP socket almost never goes idle for 5 ms (`gap-5ms` fired only **123** times across the entire run!).
   - FlowCut **does** cut `Peak Util` (`0.960 → 0.393`) and keeps reordering low (`reord=17–35`), **but FlowCut is a *single-path migration* primitive, not a multi-link aggregator**: at any instant $t$, a single TCP flow occupies *at most one 25 Mbit/s path*, and pays an EDT drain pause every time it hops!
4. **How a single application socket reaches `1.45×–1.97× SPF-ECMP` across CUBIC, DCTCP, and BBR ("Ordered Chaos at home"):**
   Under default `fq_codel` (`5 ms` CoDel target in `ordered-chaos`), ECN marks arrived only after sustained sojourn delay—hurting DCTCP (`106–1,448` retransmits) and letting `mptcp-4-ecn-only` stall whenever one subflow pinned onto a shared link without fresh `CE` edges (`67.08 Mbps` / `45.1 ms` RTT on CUBIC, `40.11 Mbps` / `65.8 ms` RTT on BBR). Two surgical tweaks in `flowlet-regular-16-dctcp-mptcp` fixed both across all three congestion control algorithms:
   - **Instantaneous `1 ms` shallow-queue ECN (`ce_threshold = 1000us`, ~2–3 packets at 25 Mbit/s):** Slashed DCTCP retransmits **3×–16×** (`1,448 → 135 retx` on `static-16`, `106 → 25 retx` on `mptcp-8-static`) and lifted 8-subflow single-socket goodput to **`175.28 Mbps` (`1.97× SPF`, `16 retx`) on CUBIC** and **`159.18 Mbps` (`1.83× SPF`, `25 retx`) on DCTCP**.
   - **A `25 ms` fallback idle gap (`*-ecn-25ms`):** Rescued stalled `mptcp-4` subflows across every CC (**`+101%` on CUBIC**, **`+48%` on DCTCP**, **`+179%` on BBR**) while firing `0–4` times on active single-stream elephants!

| `elephant-pairs` on `regular/16/6` (`ordered-chaos` 5 ms CoDel $\to$ `dctcp-mptcp` `1 ms` ECN) | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| **`SPF-ECMP` ceiling** (`static-1` / `mptcp-8-static` @ `1 ms` ECN) | `80.48` / `89.10 Mbps` | `89.18` / `87.02 Mbps` | `90.37` / `78.90 Mbps` |
| **SprayPoint `static-1`** (`1 ms` ECN) | `57.42 Mbps` (`21 retx`) | `88.31 Mbps` (`29 retx`) | `90.41 Mbps` (`427 retx`) |
| **SprayPoint `mptcp-4-ecn-only`** (`5 ms` CoDel, `gap=0`: HoL stall) | `67.08 Mbps` (`45.1ms`) | `84.95 Mbps` (`17.7ms`) | `40.11 Mbps` (`65.8ms`) |
| **SprayPoint `mptcp-4-ecn-25ms`** (`1 ms` ECN + `25 ms` fallback) | **`134.62 Mbps`** (**`1.57×`**, `9.3ms`) | **`125.90 Mbps`** (**`1.44×`**, `11.8ms`) | **`111.99 Mbps`** (**`1.35×`**, `22.0ms`) |
| **SprayPoint `mptcp-8-ecn-only`** (`5 ms` CoDel, `gap=0`) | **`144.55 Mbps`** (**`1.63×`**, `62 retx`) | `112.80 Mbps` (**`1.39×`**, `143 retx`) | **`118.80 Mbps`** (**`1.59×`**, `163 retx`) |
| **SprayPoint `mptcp-8-static`** (`5 ms` CoDel $\to$ **`1 ms` ECN**) | `128.44 →` **`175.28 Mbps`** (**`1.97×`**, `16 retx`) | `126.79 →` **`159.18 Mbps`** (**`1.83×`**, `25 retx`) | `75.36 →` **`104.60 Mbps`** (**`1.33×`**) |
| **SprayPoint `static-16`** (`5 ms` CoDel $\to$ **`1 ms` ECN**) | `190.44 →` **`211.33 Mbps`** (`185 retx`) | `174.75 →` **`207.01 Mbps`** (`135 retx`) | `154.14 →` **`183.80 Mbps`** (`9,147 retx`) |

---

## Finding 3: Pure ECN-only `FlowCut` wins the switching crown—and elastic TCP pushes back

Now look at **`skewed-permutation`** ([`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md)), where all 16 pairs transfer simultaneously (20% heavy elephant pairs, 80% lighter pairs sharing the same 25 Mbit/s fabric):

| `skewed-permutation` on `regular/16/6` (Goodput / Peak Util / Retx) | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| **SprayPoint `flowcut-64k`** (`flowcut`, blind byte cuts) | `71.25 Mbps` / `0.174` / `597` | — | `197.97 Mbps` / `0.452` / `2,865` |
| **SprayPoint `flowcut-ecn`** (`ordered-chaos`, `5 ms` gap + ECN) | `194.31 Mbps` / `0.426` / `941` (`g=4,798`) | `187.26 Mbps` / `0.490` / `1,576` (`g=5,496`) | `220.21 Mbps` / `0.454` / `3,154` (`g=4,410`) |
| **SprayPoint `flowcut-ecn-only`** (`ordered-chaos`, `gap=0`) | **`219.51 Mbps`** / `0.523` / `629` (`g=0`) | **`211.78 Mbps`** / `0.469` / `1,247` (`g=0`) | **`239.98 Mbps`** / `0.598` / `1,280` (`g=0`) |
| **SprayPoint `flowcut-ecn-only` (`1 ms` ECN)** (`dctcp-mptcp`) | **`214.06 Mbps`** / `0.459` / **`81`** (`9.1ms`) | **`222.17 Mbps`** / `0.440` / **`310`** (`10.1ms`) | **`239.43 Mbps`** / `0.514` / **`345`** (`15.1ms`) |
| **SprayPoint `flowcut-ecn-25ms` (`1 ms` ECN)** (`dctcp-mptcp`) | **`213.90 Mbps`** / `0.501` / `122` (`g=52`, `8.1ms`) | **`222.14 Mbps`** / `0.509` / **`286`** (`g=64`, `9.4ms`) | **`230.03 Mbps`** / `0.493` / `368` (`g=256`, `12.8ms`) |
| **SprayPoint `mptcp-8-static` (`1 ms` ECN)** (`dctcp-mptcp`) | `178.72 Mbps` / `0.661` / `80` | `159.57 Mbps` / `0.626` / `66` | `161.42 Mbps` / `0.519` / `575` |
| **SprayPoint `static-16` (`1 ms` ECN)** (`dctcp-mptcp`) | `178.48 Mbps` / `0.543` / `526` | `193.42 Mbps` / `0.481` / `735` | `185.30 Mbps` / `0.889` / `8,355` |
| **`SPF-ECMP` `static-1` / `flowcut-ecn-only` (`1 ms` ECN)** | `291.51` / `278.32 Mbps` (`0.82–0.87`) | `290.28` / `282.71 Mbps` (`0.86–0.91`) | `272.14` / `294.36 Mbps` (`0.92–0.97`) |

- **Within SprayPoint, pure ECN-only FlowCut (`gap_ns = 0`) beats *every* other mode—including `static-16` and MPTCP—across CUBIC, DCTCP, and BBR!**
  - Blind byte-triggered `flowcut-64k` pauses healthy flows constantly and collapses SprayPoint CUBIC goodput from `173.52 Mbps` (`static-1`) down to **`71.25 Mbps`**.
  - Disabling the 5 ms idle-gap timer (`flowcut-ecn-only`, `gap_ns = 0`) eliminated **4,410–5,496 gratuitous idle-gap churn switches** per run—lifting single-socket `skewed-permutation` goodput to **`239.98 Mbps` on BBR** (`+23%` vs. `static-1`'s `194.55 Mbps`, `0.598` vs. `0.959` peak util), **`219.51 Mbps` on CUBIC**, and—once paired with `1 ms` shallow ECN—**`222.17 Mbps` (`10.1 ms` RTT, 4× fewer retransmits) on DCTCP** and **`345` retransmits on BBR** (7× fewer than `static-1`'s `2,415`, cutting RTT in half from `30.2 ms` to `15.1 ms`).
  - When all 16 pairs are already active, `flowcut-ecn-only` also beats 4- and 8-subflow MPTCP (`214–240` vs. `160–179 Mbps`) because extra subflows add MPTCP head-of-line coordination overhead without adding new fabric concurrency.
- **And yet—across every VM run—`SPF-ECMP` still achieves higher *aggregate* `skewed-permutation` TCP goodput (`272–294 Mbps` in `dctcp-mptcp`, `313–362 Mbps` in `tcp-sat-bbr`)!**

Why did SprayPoint halve `Peak Util` (`0.440–0.514` vs. `SPF-ECMP`’s `0.818–0.966`) and *still* trail `SPF-ECMP` on sum-of-all-pairs TCP goodput?

Because **closed-loop elastic TCP does not offer a fixed demand matrix!**

In every simulator study (Parts 4–6), we repeated the warning: *peak directional utilization under fixed offered demand measures headroom before the **first** link saturates—not closed-loop TCP throughput.* When 16 greedy bulk-TCP pairs share a saturated fabric without application rate-pacing or collective barriers:
1. Non-bottleneck 1-hop mouse pairs under `SPF-ECMP` expand their congestion windows to fill spare links at `1.0 hop/byte`, boosting *aggregate* goodput even while congested elephant pairs starve at `Peak Util = 0.96`.
2. Under SprayPoint, **every byte sprayed onto a 2.6-hop detour consumes 1.6× more shared fabric link bandwidth**, taxing the remaining pairs’ elastic windows across the fabric!

---

## Finding 4: Doubling the fabric (`regular/32/6`, 32 routers / 96 links)

To make sure none of these wins were artifacts of a 16-router topology, `flowlet-regular-32-scale` doubled the KVM fabric to **32 routers and 96 bidirectional 25 Mbit/s links** (`regular/32/6, seed=1, p=2, h=2, levels=1`, `ce_threshold = 1000us`). Packet-capture verification confirmed `static` stays pinned to `[24]` (`0.00%` OOO) while `gap-2ms` rotates cleanly across all 6 permitted first hops (`[4, 24, 25, 26, 30, 31]`, `0.00%` OOO), with up to `224` concurrent MPTCP subflow joins under load:

| Workload & Treatment on `regular/32/6` (`1 ms` ECN, 96 links) | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| **`elephant-pairs` — `SPF-ECMP` ceiling** (`static-1` / `mptcp-8-static`) | `81.90` / `87.71 Mbps` (`0.87–0.98`) | `89.54` / `88.37 Mbps` (`0.96–0.97`) | `90.74` / `81.42 Mbps` (`0.94–0.97`) |
| **`elephant-pairs` — SprayPoint `static-1`** (1 pinned socket) | `76.95 Mbps` (`0.847`, `67 retx`) | `86.65 Mbps` (`0.930`, `3 retx`) | `67.86 Mbps` (`0.989`, `305 retx`, `21.2ms`) |
| **`elephant-pairs` — SprayPoint `flowcut-ecn-only`** (1 stream) | `76.81 Mbps` (`0.536`, `16 retx`) | `82.89 Mbps` (`0.543`, `29 retx`) | **`90.66 Mbps`** (`0.635`, **`8.5ms`**, `+34%` vs `static-1`) |
| **`elephant-pairs` — SprayPoint `mptcp-4-ecn-25ms`** (1 socket) | **`159.99 Mbps`** (**`1.82× SPF`**, `47 retx`) | **`123.65 Mbps`** (**`1.45× SPF`**, `97 retx`) | **`131.57 Mbps`** (**`1.62× SPF`**, **`82 retx`**) |
| **`elephant-pairs` — SprayPoint `mptcp-8-ecn-25ms`** (1 socket) | **`146.94 Mbps`** (**`1.69× SPF`**, `65 retx`) | **`143.81 Mbps`** (**`1.65× SPF`**, `88 retx`) | **`132.85 Mbps`** (**`1.83× SPF`**, `101 retx`) |
| **`elephant-pairs` — SprayPoint `mptcp-8-static`** (1 socket) | **`173.19 Mbps`** (**`1.97× SPF`**, **`13 retx`**) | **`162.53 Mbps`** (**`1.84× SPF`**, **`11 retx`**) | **`156.37 Mbps`** (**`1.92× SPF`**, `+107%` vs 16-rtr!) |
| **`elephant-pairs` — SprayPoint `static-16`** (16 sockets) | **`206.50 Mbps`** (**`2.30× SPF`**, `125 retx`) | **`208.56 Mbps`** (**`2.40× SPF`**, `245 retx`) | **`192.03 Mbps`** (**`5.22× SPF static-16`**) |
| **`skewed-permutation` (32 pairs) — SprayPoint `static-1`** | `217.71 Mbps` (`0.611`, `93 retx`) | `170.50 Mbps` (`0.604`, `55.8ms`) | `207.11 Mbps` (`0.803`, `2,049 retx`, `168.6ms`) |
| **`skewed-permutation` (32 pairs) — SprayPoint `flowcut-ecn-only`** | **`222.55 Mbps`** (**`0.400`**, `107 retx`) | **`222.00 Mbps`** (**`0.382`**, **`25.6ms`**, `+30%`) | **`233.53 Mbps`** (**`0.374`**, **`186 retx`**, `72.0ms`) |

Every physical law from 16 routers carried over—and got sharper—at 32 routers:
- **`SPF-ECMP` `elephant-pairs` remained stuck at `81.3–90.7 Mbps`** (`Peak Util = 0.94–0.99`; `SPF-ECMP` BBR `static-16` even collapsed to `36.76 Mbps` with `7,506` retransmits).
- **Single-socket SprayPoint MPTCP hit `1.82×–1.97× SPF-ECMP` across all three CCs**, with CUBIC `mptcp-4-ecn-25ms` jumping to **`159.99 Mbps`** (`1.82× SPF`), DCTCP `mptcp-8-static` reaching **`162.53 Mbps`** (`11 retx`), and BBR `mptcp-8-static` surging **`+107%`** over 16 routers to **`156.37 Mbps`** (`1.92× SPF`) because 96 links gave 8 BBR subflows genuinely disjoint bottleneck queues.
- **On 32-pair `skewed-permutation`, `flowcut-ecn-only` swept #1 within SprayPoint across CUBIC, DCTCP, and BBR** (`222.0–233.5 Mbps` vs. `140.3–143.6 Mbps` on `mptcp-8-static` and `155.3–178.9 Mbps` on `static-16`), cutting peak link utilization down to **`0.374–0.400`**, halving DCTCP tail RTT (`55.8 → 25.6 ms`), and cutting BBR retransmits **11×** (`2,049 → 186 retx`).

---

## So: Should you run SprayPoint at home?

After eight parts, three router dataplanes, 12,112 exact small graphs, 950 cross-scale topologies, thousands of LP/QP/MILP certificates, and real Linux 6.18 eBPF/MPTCP experiments up to 32 routers / 96 links, here is my honest verdict:

1. **There is no magic switch count where SprayPoint suddenly "turns good."** Even at 8–32 switches, SprayPoint works cleanly *when* local ring geometry avoids `G - N[d]` obstructions (`p >= 2, ℓ = 1` helps massively; deeper `ℓ` mostly hurts small graphs) and traffic is sparse/colliding rather than uniform all-to-all.
2. **Never run unweighted SprayPoint if your workload is uniform all-pairs or single-socket bulk TCP without multipath transport.** Uniform spray weights burn ~50–70% extra hop-capacity work (`C`); on dense matrices there is no concentration win (`Q`) to pay that tax back, and on pinned 1-socket elephants you get worse tail collisions than shortest-path ECMP.
3. **When hot rack-to-rack pairs collide (`elephant-pairs` or synchronous bursts), SprayPoint + subflow splitting (`MPTCP` + `1 ms` shallow ECN + `25 ms` fallback gap, multi-QP, or bounded-queue RACK spraying) crushes `SPF-ECMP` (`1.45×–3.24×`)**, and **pure RFC 6040 ECN-gated `FlowCut` (`gap_ns = 0`)** cleanly outperforms blind flowlet/byte switching whenever single flows must migrate without reordering.
4. **Update — both next chapters are now live in [Part 9: Killing the Hop Tax](09-killing-the-hop-tax.md):**
   - **Broadening the KVM campaign ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):** 29 passing real-kernel campaigns across 5 graph seeds, folded-Clos and $k=6$ Fat-Tree hardware-budget baselines, mixed 64 KB mouse-RPC FCT + 16-node `Ring-AllReduce`, mid-run blackhole vs. reconverging link failures, AQM/BDP sweeps, and 64- to 128-router (`levels=2`) fabrics.
   - **Weighted SprayPoint in the real kernel (`NHA_GROUP` WCMP):** Geometric `16 : 4 : 1` hop-decay weights erased `61%–86%` of the `skewed-permutation` hop tax (`47%–74%` on `all-pairs`), pushed `regular/32/6` ahead of leaf-radix-matched `clos(32,6)` (`2×` cables; matched-cable Clos follows in [Part 12](12-same-budget-zero-spines.md)), cut `Ring-AllReduce` barrier time another `20%–24%`, and boosted single-socket MPTCP elephants.

*Continue to [Part 9: Killing the Hop Tax — 29 Real-Kernel KVM Campaigns, 128-Router Fabrics, and `NHA_GROUP` Weighted SprayPoint](09-killing-the-hop-tax.md).*

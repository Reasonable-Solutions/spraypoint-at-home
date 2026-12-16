# Part 8: Ordered Chaos at Home — Flowlets, FlowCut, RFC 6040 ECN, and MPTCP in 638 Lines of `tc` eBPF

*Part 8 of [SprayPoint at Home](./). Previous: [Part 7: Changing Engines in Mid-Air](07-changing-engines-in-mid-air.md). Next: [Part 9: Killing the Hop Tax](09-killing-the-hop-tax.md).*

Parts 3–7 converged on two fixed-demand results:
- Unweighted SprayPoint pays a ~50–70% hop-work tax, so uniform `all-pairs` traffic loses.
- On sparse permutations and colliding elephant pairs, SprayPoint cuts expected bottleneck concentration 2–3×, yet a single pinned flow per pair (`1` flow ID) still loses because an indivisible stream hashes onto one path.

In simulation, passing `--flows-per-pair 16` fixes that in one flag. Real applications open a single TCP socket (`iperf3`, storage replication, single-ring `nccl`) and stream back-to-back segments that 5-tuple ECMP pins to one path.

To test single-socket and multi-subflow transports over unmodified Linux 6.18 router FIBs, we implemented idle/byte flowlets, ACK-confirmed **FlowCut** drain-and-switch ([*FlowCut Switching*, 2026](https://spcl.inf.ethz.ch/Publications/.pdf/Flowcut_Latest.pdf)), and packet spraying ([*Ordered Chaos*, Bonato et al., SC26](https://spcl.inf.ethz.ch/Publications/.pdf/bonato-ordered-chaos.pdf); [*Rondo*, arXiv:2611.04594](https://arxiv.org/abs/2611.04594)) in 638 lines of host-side `tc` eBPF ([`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c)) alongside Linux 6.18 MPTCP, and ran UDP, CUBIC, DCTCP, and BBR across 16- and 32-router degree-6 KVM fabrics ([`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md), [`docs/literature.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/literature.md)).

---

## 1. Host-Only Entropy Over Unmodified Router FIBs (`flowlet.bpf.c`)

All routers in the KVM fabric (`regular/16/6, seed=1, p=2, h=2, levels=1`) run unmodified Linux 6.18 kernel FIBs programmed by `spraypointd` (tables `10000` / `10001`, shared `NHA_GROUP`s, `fib_multipath_hash_policy=1`). Each *host* namespace attaches [`flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) to `eth0` via `tc clsact`:

1. **`tc/egress`:** Looks up the inner IPv4 5-tuple in a 65,536-entry LRU map, updates `flowlet_id` per active mode (`STATIC`, `FLOWLET`, `PER_PACKET`, or `FLOWCUT`), prepends a 28-byte outer IPv4+UDP header (`dport = 4799`, `sport = 0x8000 | (mix64(seed, flowlet_id, 5-tuple) & 0x7fff)`), copies inner ECN bits (`outer_ip->tos = inner_tos & 0x03`) per **RFC 6040**, and calls `bpf_set_hash_invalid(skb)` so routers hash the outer UDP source port.
2. **`tc/ingress`:** Strips the outer header on `dport = 4799`, folds outer `CE` (`0x03`) marks onto the inner IPv4 header with incremental `bpf_l3_csum_replace`, and tracks returning TCP `ACK`s in the shared `flow_map`.

Sharing `flow_map` across egress and ingress lets eBPF drive ACK-clocked **FlowCut** (`MODE_FLOWCUT`) without patching the kernel TCP stack: when a cut triggers—by byte threshold or congestion feedback (`FC_FLAG_ECN_TRIGGER` on TCP `ECE` / `FC_FLAG_DUPACK_TRIGGER` on 3 pure dup-ACKs, 15 ms cooldown)—egress records `cut_seq = max_seq_sent`, rotates `flowlet_id`, enters `FC_DRAINING`, and holds post-cut segments via Linux `sch_fq` Earliest Departure Time (`bpf_skb_set_tstamp`) using an in-BPF EWMA RTT estimate until ingress sees `ack_seq >= cut_seq`.

To prevent virtual `veth` artifacts, [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py) enforces five controls before every measurement:
- **1-MSS segments:** `gso_max_segs 1` and `tso/gso/gro/tx/rx off` on all endpoints.
- **Zero fragmentation:** `veth` MTU `1560` with host routes locked to `mtu lock 1460 advmss 1420`.
- **Shaped bottlenecks:** `tc tbf` rate shaping (`100 Mbit/s` or `25 Mbit/s`) plus `1 ms/hop` `netem` delay ($\Delta\text{RTT} \approx 2\text{–}4\text{ ms}$).
- **Packet-capture verification:** `tcpdump` across all router namespaces verifies against `spraypointctl dump` that one inner 5-tuple uses `1` first hop (`[1]`, `0.00%` OOO) in `static` mode and all `6` permitted first hops (`[1, 2, 3, 6, 9, 10]`, `0.00%` OOO) in `gap-2ms` (`173` switches) and `bytes-16k` (`358` switches).

---

## 2. UDP Bursts and the `netem` Bufferbloat Trap

On `100 Mbit/s` `regular/16/6` (`result-flowlet-regular-16`), paced **UDP bursts** matched the fixed-demand simulator directly:
- **`SPF-ECMP` (`skewed-permutation`):** Bottleneck links hit `Peak Util = 0.89–0.90` and dropped `9.6–10.4%` of packets.
- **SprayPoint `gap-2ms`:** Flowlets rotated across `3,956–3,969` bursts, cut `Peak Util` to `0.355–0.403`, and delivered `0.00%` loss.
- **`all-pairs` negative control:** SprayPoint transmitted `25–30%` more fabric bytes (`495–538 MB` vs. `395–412 MB`) and trailed `SPF-ECMP`.

Switching to **saturated bulk TCP (`25 Mbit/s` links)** initially exposed the queueing pathology analyzed in *Rondo* (`arXiv:2611.04594`): `netem` inherited a 2,000-packet queue limit (~`960 ms` of standing bufferbloat), blowing $\Delta\text{RTT}$ past Linux’s reordering window whenever a flow changed paths and dropping CUBIC byte-cut goodput to `78–99 Mbps`. Bounding queue depth (`42` packets $\approx 20\text{ ms}$ in `tcp-sat-bbr` and ECN-enabled `fq_codel` in `flowcut`) let Linux 6.18’s RACK-TLP absorb SprayPoint’s 2–3 ms hop-length spread.

---

## 3. Colliding TCP Elephants: FlowCut vs. MPTCP

All tables in Part 8 report single-seed (`seed = 1, n = 1`) exploratory matrices; multi-seed $K = 5 \times 3$ replication follows in [Part 9](09-killing-the-hop-tax.md). Across our `flowcut`, `ordered-chaos` (`5 ms` CoDel target), and `dctcp-mptcp` (`ce_threshold = 1000us` shallow `1 ms` ECN) runs on `elephant-pairs` (`regular/16/6`, `25 Mbit/s`):

| Treatment (`elephant-pairs`, CUBIC, `regular/16/6`, 25 Mbit/s ECN links) | SprayPoint Goodput | `SPF-ECMP` Goodput | SprayPoint Peak Util | SprayPoint Retx / Reord |
| --- | ---: | ---: | ---: | --- |
| **`static-1`** (1 pinned TCP socket) | `64.62 Mbps` | `89.61 Mbps` | `0.960` | `124 retx / reord=29 (7.3ms)` |
| **`gap-5ms`** (idle-gap flowlets) | `79.49 Mbps` | `89.44 Mbps` | `0.750` | `103 retx / reord=29` *(123 switches)* |
| **`flowcut-256k`** (EDT pause + ACK drain) | `70.65 Mbps` | `89.42 Mbps` | `0.393` | `198 retx / reord=35` *(127 cuts / 52 ACK-drained)* |
| **`flowcut-ecn`** (RFC 6040 CE/ECE + 5 ms gap) | `77.88 Mbps` | `89.68 Mbps` | `0.682` | `150 retx / reord=29` *(110 ECN triggers)* |
| **`mptcp-4-static`** (4 subflows, 1 socket) | `128.75 Mbps` (`1.45×`) | `88.76 Mbps` | `0.876` | `115 retx / reord=29 (10.0ms)` |
| **`mptcp-4-ecn-25ms` (`1 ms` ECN)** | `134.62 Mbps` (`1.57×`) | `85.88 Mbps` | `0.686` | `37 retx / reord=24 (9.3ms)` *(272/653 ACK-drained)* |
| **`per-packet`** (1 socket + RACK-TLP) | `135.10 Mbps` (`1.57×`) | `86.14 Mbps` | `0.820` | `232 retx / reord=173` *(151.37 Mbps / 1.68× on BBR)* |
| **`mptcp-8-ecn-only`** (8 subflows + ECN FlowCut) | `144.55 Mbps` (`1.63×`) | `88.51 Mbps` | `0.715` | `62 retx / reord=14 (13.1ms)` *(462/997 ACK-drained)* |
| **`mptcp-8-ecn-25ms` (`1 ms` ECN)** | `161.79 Mbps` (`1.87×`) | `86.30 Mbps` | `0.693` | `74 retx / reord=18 (9.6ms)` *(920/1,499 ACK-drained)* |
| **`mptcp-8-static` (`1 ms` ECN)** | **`175.28 Mbps` (`1.97×`)** | `89.10 Mbps` | `0.835` | `16 retx / reord=24 (12.1ms)` *(128.44 @ 5 ms CoDel)* |
| **`static-16`** (16 parallel sockets) | **`193.21 Mbps` (`2.26×`)** | `85.52 Mbps` | `0.891` | `901 retx / reord=103` *(`211.33` @ `1 ms` ECN; `232.48 / 3.24×` in `tcp-sat-bbr`)* |

Four mechanisms govern these numbers:

1. **`SPF-ECMP` saturates at `~72–90 Mbps`:** Opening 16 TCP sockets (`static-16`) or 8 MPTCP subflows (`85.9–89.1 Mbps`) adds zero throughput on `SPF-ECMP` because every subflow hashes onto the same shortest-path bottleneck (`Peak Util = 0.95–0.99`).
2. **Single-socket reversal vs. multi-path capacity:** SprayPoint `static-1` (`57.4–64.8 Mbps` CUBIC) reproduces the simulator’s single-elephant collision penalty, while `static-16` (`193.2–232.5 Mbps`, up to `3.24×` SPF) confirms that the unmodified Linux SprayPoint FIB exposes >3× usable path capacity. (In `tcp-sat-bbr` without ECN, BBR `static-16` dropped to `76.91 Mbps` with `15,889` retransmits as 16 uncoordinated BBR probe cycles collided.)
3. **Migration $\neq$ aggregation:** Continuously backlogged TCP rarely idles for 5 ms (`gap-5ms` switched only `123` times), and while single-stream `FlowCut` cuts `Peak Util` (`0.960 → 0.393`), a single TCP stream occupies at most one `25 Mbit/s` path at any instant and pauses during each EDT drain.
4. **Shallow `1 ms` ECN + `25 ms` fallback gap unlock single-socket MPTCP across CUBIC, DCTCP, and BBR:** Under default `5 ms` CoDel (`ordered-chaos`), delayed `CE` marks caused `106–1,448` DCTCP retransmits and let `mptcp-4-ecn-only` stall when a subflow pinned onto a congested link without fresh `CE` transitions (`40.1–67.1 Mbps`). Lowering `ce_threshold` to `1000 us` (~2–3 packets at 25 Mbit/s) cut DCTCP retransmits 3×–16× and lifted `mptcp-8-static` to `175.28 Mbps` (`1.97×` SPF), while adding a `25 ms` idle fallback (`*-ecn-25ms`) unstuck `mptcp-4` across all three CCs:

| `elephant-pairs` on `regular/16/6` (`ordered-chaos` 5 ms CoDel $\to$ `dctcp-mptcp` `1 ms` ECN) | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| **`SPF-ECMP` ceiling** (`static-1` / `mptcp-8-static` @ `1 ms` ECN) | `80.48` / `89.10 Mbps` | `89.18` / `87.02 Mbps` | `90.37` / `78.90 Mbps` |
| **SprayPoint `static-1`** (`1 ms` ECN) | `57.42 Mbps` (`21 retx`) | `88.31 Mbps` (`29 retx`) | `90.41 Mbps` (`427 retx`) |
| **SprayPoint `mptcp-4-ecn-only`** (`5 ms` CoDel, `gap=0`: HoL stall) | `67.08 Mbps` (`45.1ms`) | `84.95 Mbps` (`17.7ms`) | `40.11 Mbps` (`65.8ms`) |
| **SprayPoint `mptcp-4-ecn-25ms`** (`1 ms` ECN + `25 ms` fallback) | **`134.62 Mbps`** (`1.57×`, `9.3ms`) | **`125.90 Mbps`** (`1.44×`, `11.8ms`) | **`111.99 Mbps`** (`1.35×`, `22.0ms`) |
| **SprayPoint `mptcp-8-ecn-only`** (`5 ms` CoDel, `gap=0`) | `144.55 Mbps` (`1.63×`, `62 retx`) | `112.80 Mbps` (`1.39×`, `143 retx`) | **`118.80 Mbps`** (`1.59×`, `163 retx`) |
| **SprayPoint `mptcp-8-static`** (`5 ms` CoDel $\to$ `1 ms` ECN) | `128.44 →` **`175.28 Mbps`** (`1.97×`, `16 retx`) | `126.79 →` **`159.18 Mbps`** (`1.83×`, `25 retx`) | `75.36 →` `104.60 Mbps` (`1.33×`) |
| **SprayPoint `static-16`** (`5 ms` CoDel $\to$ `1 ms` ECN) | `190.44 →` **`211.33 Mbps`** (`185 retx`) | `174.75 →` **`207.01 Mbps`** (`135 retx`) | `154.14 →` **`183.80 Mbps`** (`9,147 retx`) |

---

## 4. `skewed-permutation`: ECN-Only FlowCut vs. Elastic TCP Hop Tax

On `skewed-permutation` ([`docs/flowlets.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/flowlets.md)), all 16 pairs transfer concurrently (20% heavy pairs, 80% lighter pairs):

| `skewed-permutation` on `regular/16/6` (Goodput / Peak Util / Retx) | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| **SprayPoint `flowcut-64k`** (`flowcut`, blind byte cuts) | `71.25 Mbps` / `0.174` / `597` | — | `197.97 Mbps` / `0.452` / `2,865` |
| **SprayPoint `flowcut-ecn`** (`ordered-chaos`, `5 ms` gap + ECN) | `194.31 Mbps` / `0.426` / `941` (`g=4,798`) | `187.26 Mbps` / `0.490` / `1,576` (`g=5,496`) | `220.21 Mbps` / `0.454` / `3,154` (`g=4,410`) |
| **SprayPoint `flowcut-ecn-only`** (`ordered-chaos`, `gap=0`) | **`219.51 Mbps`** / `0.523` / `629` (`g=0`) | `211.78 Mbps` / `0.469` / `1,247` (`g=0`) | **`239.98 Mbps`** / `0.598` / `1,280` (`g=0`) |
| **SprayPoint `flowcut-ecn-only` (`1 ms` ECN)** (`dctcp-mptcp`) | `214.06 Mbps` / `0.459` / `81` (`9.1ms`) | **`222.17 Mbps`** / `0.440` / `310` (`10.1ms`) | `239.43 Mbps` / `0.514` / `345` (`15.1ms`) |
| **SprayPoint `flowcut-ecn-25ms` (`1 ms` ECN)** (`dctcp-mptcp`) | `213.90 Mbps` / `0.501` / `122` (`g=52`, `8.1ms`) | `222.14 Mbps` / `0.509` / `286` (`g=64`, `9.4ms`) | `230.03 Mbps` / `0.493` / `368` (`g=256`, `12.8ms`) |
| **SprayPoint `mptcp-8-static` (`1 ms` ECN)** (`dctcp-mptcp`) | `178.72 Mbps` / `0.661` / `80` | `159.57 Mbps` / `0.626` / `66` | `161.42 Mbps` / `0.519` / `575` |
| **SprayPoint `static-16` (`1 ms` ECN)** (`dctcp-mptcp`) | `178.48 Mbps` / `0.543` / `526` | `193.42 Mbps` / `0.481` / `735` | `185.30 Mbps` / `0.889` / `8,355` |
| **`SPF-ECMP` `static-1` / `flowcut-ecn-only` (`1 ms` ECN)** | **`291.51` / `278.32 Mbps`** (`0.82–0.87`) | **`290.28` / `282.71 Mbps`** (`0.86–0.91`) | **`272.14` / `294.36 Mbps`** (`0.92–0.97`) |

- **Within SprayPoint, ECN-only FlowCut (`gap_ns = 0`) leads every CC:** Blind byte-triggered `flowcut-64k` pauses uncongested streams and drops CUBIC goodput to `71.25 Mbps`. Turning off the 5 ms idle timer (`flowcut-ecn-only`) removed `4,410–5,496` idle-gap switches per run, lifting goodput to `214–240 Mbps` while beating MPTCP (`160–179 Mbps`, which adds cross-subflow receive-window overhead when all 16 hosts are already active).
- **Why `SPF-ECMP` still leads aggregate `skewed-permutation` goodput (`272–294 Mbps`):** Fixed-demand peak utilization measures headroom before the *first* link saturates; closed-loop elastic TCP does not offer fixed demand. Under `SPF-ECMP`, uncongested 1-hop pairs expand their windows to fill spare links at `1.0 hop/byte` even while colliding pairs bottleneck at `Peak Util = 0.96`. Under unweighted SprayPoint, every detour packet consumes ~`2.6` fabric hops of shared bandwidth, taxing every other elastic pair on the fabric.

---

## 5. Scaling to 32 Routers / 96 Links (`regular/32/6`)

`flowlet-regular-32-scale` doubled the KVM fabric to 32 routers and 96 bidirectional `25 Mbit/s` links (`regular/32/6, seed=1, p=2, h=2, levels=1`, `ce_threshold = 1000us`), verifying single-hop pinning (`[24]`, `0.00%` OOO) and 6-way rotation (`[4, 24, 25, 26, 30, 31]`, `0.00%` OOO) with up to `224` concurrent MPTCP subflow joins:

| Workload & Treatment on `regular/32/6` (`1 ms` ECN, 96 links) | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| **`elephant-pairs` — `SPF-ECMP` ceiling** (`static-1` / `mptcp-8-static`) | `81.90` / `87.71 Mbps` (`0.87–0.98`) | `89.54` / `88.37 Mbps` (`0.96–0.97`) | `90.74` / `81.42 Mbps` (`0.94–0.97`) |
| **`elephant-pairs` — SprayPoint `static-1`** (1 pinned socket) | `76.95 Mbps` (`0.847`, `67 retx`) | `86.65 Mbps` (`0.930`, `3 retx`) | `67.86 Mbps` (`0.989`, `305 retx`, `21.2ms`) |
| **`elephant-pairs` — SprayPoint `flowcut-ecn-only`** (1 stream) | `76.81 Mbps` (`0.536`, `16 retx`) | `82.89 Mbps` (`0.543`, `29 retx`) | `90.66 Mbps` (`0.635`, `8.5ms`, `+34%`) |
| **`elephant-pairs` — SprayPoint `mptcp-4-ecn-25ms`** (1 socket) | `159.99 Mbps` (`1.82×`, `47 retx`) | `123.65 Mbps` (`1.45×`, `97 retx`) | `131.57 Mbps` (`1.62×`, `82 retx`) |
| **`elephant-pairs` — SprayPoint `mptcp-8-ecn-25ms`** (1 socket) | `146.94 Mbps` (`1.69×`, `65 retx`) | `143.81 Mbps` (`1.65×`, `88 retx`) | `132.85 Mbps` (`1.83×`, `101 retx`) |
| **`elephant-pairs` — SprayPoint `mptcp-8-static`** (1 socket) | **`173.19 Mbps`** (`1.97×`, `13 retx`) | **`162.53 Mbps`** (`1.84×`, `11 retx`) | **`156.37 Mbps`** (`1.92×`, `+107%` vs 16r) |
| **`elephant-pairs` — SprayPoint `static-16`** (16 sockets) | **`206.50 Mbps`** (`2.30×`, `125 retx`) | **`208.56 Mbps`** (`2.40×`, `245 retx`) | **`192.03 Mbps`** (`5.22× SPF static-16`) |
| **`skewed-permutation` (32 pairs) — SprayPoint `static-1`** | `217.71 Mbps` (`0.611`, `93 retx`) | `170.50 Mbps` (`0.604`, `55.8ms`) | `207.11 Mbps` (`0.803`, `2,049 retx`, `168.6ms`) |
| **`skewed-permutation` (32 pairs) — SprayPoint `flowcut-ecn-only`** | **`222.55 Mbps`** (`0.400`, `107 retx`) | **`222.00 Mbps`** (`0.382`, `25.6ms`, `+30%`) | **`233.53 Mbps`** (`0.374`, `186 retx`, `72.0ms`) |

All three findings sharpened at 32 switches: `SPF-ECMP` `elephant-pairs` remained capped at `81.3–90.7 Mbps`, single-socket SprayPoint MPTCP reached `1.82×–1.97×` SPF across all three CCs (with BBR `mptcp-8-static` doubling from `75.4` to `156.4 Mbps` once 96 links gave 8 subflows disjoint queues), and `flowcut-ecn-only` led every SprayPoint mode on 32-pair `skewed-permutation` (`Peak Util = 0.374–0.400`, 11× fewer BBR retransmits).

---

## 6. Takeaways Entering Part 9

1. **No switch-count threshold rescues uniform `all-pairs` or pinned 1-socket elephants:** Equal `1 : 1` spray weights burn ~50–70% extra hop work; dense matrices have no concentration gain to offset it, and single pinned sockets suffer worse hash collisions than `SPF-ECMP`.
2. **Subflow splitting unlocks `1.45×–3.24×` on colliding pairs, and ECN-only `FlowCut` (`gap_ns = 0`) dominates blind timer/byte flowlets:** Shallow `1 ms` RFC 6040 ECN marking keeps single-stream migration low-reordering while letting multi-subflow MPTCP fill non-minimal expander capacity.
3. **Two open gaps remain:** Part 8 used a single random seed on unweighted `1 : 1` router groups without Clos/Fat-Tree baselines, RPC mice, or link faults. [Part 9](09-killing-the-hop-tax.md) scales the KVM suite to 29 campaigns (5 graph seeds, Clos/Fat-Tree comparisons, 64 KB mice + `Ring-AllReduce`, mid-run blackholes, and 128 Linux routers) and programs `16 : 4 : 1` `NHA_GROUP` WCMP weights to erase `61%–86%` of the `skewed-permutation` hop tax (`47%–74%` on `all-pairs`, beating leaf-radix-matched `2×`-cable `clos(32, 6)` per cable before [Part 12](12-same-budget-zero-spines.md) tests matched-cable Clos).

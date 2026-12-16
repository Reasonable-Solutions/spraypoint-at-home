# Flowlets, FlowCut, and MPTCP VM experiments

This suite tests whether gap-delimited flowlets, byte-capped flowlets,
ACK-confirmed FlowCut drain-and-switch, and Linux MPTCP ordered subflows recover
SprayPoint's multi-flow permutation advantage for single-connection senders on a
real Linux 6.18 kernel fabric—while keeping all-pairs as a negative control.
See [literature.md](literature.md) for the papers motivating each mechanism.

## Dataplane architecture

Routers remain **100% unmodified Linux kernel FIBs** installed by `spraypointd`
(tables `10000` / `10001`, shared ECMP `nexthop` groups, `fib_multipath_hash_policy=1`).
No `bpf_redirect` or router-side forwarding bypass is used.

Instead, each host namespace attaches [flowlet.bpf.c](../nix/flowlet/flowlet.bpf.c)
to `eth0` via `tc clsact` (always returning `TC_ACT_OK`):

- **Egress (`tc/egress`)**: tracks each inner IPv4 TCP/UDP 5-tuple in an LRU BPF
  map and rotates `flowlet_id` when either the inter-packet idle gap reaches
  `gap_ns` or bytes sent in the current flowlet reach `max_bytes` (with separate
  `gap_switches` and `byte_switches` counters). Encapsulates the packet in outer
  IPv4+UDP (`dport = 4799`, `sport = hash(5-tuple, flowlet_id, seed)`).
- **Ingress (`tc/ingress`)**: pops the 28-byte outer IPv4+UDP header on
  `dport = 4799` and delivers the unmodified inner packet to the host stack.

Every router (both hop-1 Spray and downstream Pointing routers) natively ECMP-hashes
the outer UDP source port through its unchanged SprayPoint or SPF/ECMP FIB.

## Confounder controls

- **Offloads & GSO disabled**: `gso_max_segs 1` plus `ethtool -K` (`tso`, `gso`,
  `gro`, `tx`, `rx` off) on test `veth` pairs so `tc/egress` sees real 1-MSS
  packets (not multi-MSS GSO super-packets) and inner checksums are verified
  end-to-end. `flowlet_egress` also passes `BPF_F_ADJ_ROOM_ENCAP_L3_IPV4 |
  BPF_F_ADJ_ROOM_ENCAP_L4_UDP | BPF_F_ADJ_ROOM_FIXED_GSO` and invalidates the
  socket `skb` hash (`bpf_set_hash_invalid`) so downstream router ECMP dissects
  the outer UDP source port.
- **No fragmentation**: host and fabric `veth` device MTUs are set to `1560`
  while host default routes lock `mtu lock 1460 advmss 1420` across both
  passthrough and encapsulated modes, giving clean headroom for the 28-byte
  outer IP-in-UDP header without fragmentation or `veth` MTU drops.
- **Calibrated link shaping**: every fabric interface gets identical `tc tbf`
  rate shaping (`100 Mbit/s`, `128 kbit` burst, `200 KB` buffer) + child `netem`
  propagation delay (`1 ms` per hop), making fabric links—not VM CPU—the
  bottleneck and establishing a known path-delay spread ($\Delta_{\text{RTT}} \approx 1\text{–}4\text{ ms}$).
- **Matched encap overhead**: `static-1`, `gap-*`, `bytes-*`, `per-packet`, and
  `static-16` all traverse the same IP-in-UDP shim, plus a one-shot `passthrough`
  vs. `static-1` sanity check measures shim overhead directly.
- **Packet-capture path proof & permanent ARP**: before running measurements,
  `tcpdump` captures outer UDP `4799` across all router namespaces and verifies
  every hop against `spraypointctl dump`, asserting that a single inner 5-tuple
  stays pinned to one first hop in `static` mode and switches across multiple
  permitted first hops under both `gap` and `max_bytes` triggers. Fabric `/31`
  peers and host/MPTCP endpoints install static `nud permanent` neighbor entries
  so Linux nexthop objects (`nexthop_select_path_hthr` → `nexthop_is_good_nh`)
  never hit `NUD_INCOMPLETE` skips after ARP garbage collection on 64–128 router
  fabrics.

## Run

```sh
# Fast offline checks (no KVM):
nix build --no-link .#checks.x86_64-linux.flowlet-bpf
nix build --no-link .#checks.x86_64-linux.vm-python
nix develop -c cargo nextest run -p spraypointd

# KVM smoke gate (cube/8/3):
nix build .#checks.x86_64-linux.vm-flowlet-smoke -L

# Full regular/16/6 (p=2, h=2, l=1) matrix (~25 min on KVM):
nix build .#flowlet-regular-16 -L

# Saturated-link TCP elephant matrix (25 Mbit/s links, CUBIC vs BBR):
nix build .#flowlet-regular-16-tcp-sat -L

# FlowCut + RFC 6040 ECN + MPTCP matrix (25 Mbit/s ECN links, CUBIC vs BBR):
nix build .#flowlet-regular-16-flowcut -L

# Ordered Chaos tuning matrix (pure ECN-only FlowCut, MPTCP-8, CUBIC/DCTCP/BBR):
nix build .#flowlet-regular-16-ordered-chaos -L

# Shallow-queue ECN (ce_threshold=1000us) + 25 ms MPTCP fallback gap matrix:
nix build .#flowlet-regular-16-dctcp-mptcp -L

# 2x fabric scale matrix (regular/32/6, 32 routers / 96 links):
nix build .#flowlet-regular-32-scale -L
```

## Key measured results (`regular/16/6`, `p=2, h=2, l=1`)

- **100 Mbit/s UDP burst (`flowlet-regular-16`)**: on `skewed-permutation`,
  `gap-2ms` flowlets cut SprayPoint peak link utilization `0.854 → 0.379`
  (0.49× SPF/ECMP's `0.894`) and dropped packet loss to `0.00%` (0 qdisc drops)
  vs. SPF/ECMP's `9.99%` loss, with `5.56%` OOO vs. `65.01%` for `per-packet`.
  On `all-pairs` (negative control), SprayPoint remains `1.42–1.89×` worse on
  normalized peak load due to its ~`2.8` vs. ~`1.7` hop inflation.
- **25 Mbit/s ECN links — pure ECN-only FlowCut (`flowlet-regular-16-ordered-chaos`)**:
  disabling the 5 ms idle-gap timer (`gap_ns=0`) removed 4,400–5,800 idle-gap
  churn switches per run and boosted `skewed-permutation` single-socket goodput
  across all three CCs: SprayPoint BBR reached **240.0 Mbps** (+23% vs.
  `static-1`, 0.598 vs. 0.959 peak util, 2.5× fewer retransmits than hybrid
  `flowcut-ecn`), CUBIC reached **219.5 Mbps** (0.523 peak util), and DCTCP
  reached **211.8 Mbps** (0.469 peak util, 12.8 ms RTT). On `elephant-pairs`,
  retransmits dropped 3.5× on CUBIC (`269 → 76`) and 22× on BBR (`1,407 → 64`).
- **25 Mbit/s ECN links — Linux MPTCP + ECN-only FlowCut ("Ordered Chaos at home")**:
  on `elephant-pairs` (where SPF/ECMP is physically capped at ~`89 Mbps` even
  with 8–16 flows), a **single application socket** using `mptcp-8-ecn-only`
  reached **144.6 Mbps** on CUBIC (1.63× SPF/ECMP, 76% of `static-16` with 14×
  fewer retransmits and 6.6× less reordering) and **118.8 Mbps** on BBR (+58%
  over `mptcp-8-static`, 42× fewer retransmits than `static-16`). When 16 pairs
  are already active (`skewed-permutation`), plain single-flow
  `flowcut-ecn-only` outperforms MPTCP (`212–240` vs. `151–166 Mbps`) because
  extra subflows add MPTCP head-of-line coordination overhead without new
  fabric concurrency.
- **Instantaneous shallow-queue ECN (`ce_threshold=1000us`) + 25 ms fallback gap
  (`flowlet-regular-16-dctcp-mptcp`, `flowlet-regular-32-scale`)**: switching
  `fq_codel` to mark instantaneously at `1 ms` (~2–3 packets at 25 Mbit/s)
  slashed DCTCP retransmits 3×–16× (`159.2 Mbps` / `25 retx` on `mptcp-8-static`,
  `222.2 Mbps` / `10.1 ms` RTT on `skewed-permutation / flowcut-ecn-only`) and
  lifted CUBIC `mptcp-8-static` to **175.3 Mbps** (`1.97×` SPF/ECMP, `16 retx`)
  and `mptcp-8-ecn-25ms` to **161.8 Mbps** (`9.6 ms` RTT). The gentle `25 ms`
  fallback gap eliminated `mptcp-4` head-of-line stalls across all three CCs
  (`+48%` to `+179%`) with near-zero churn on active single flows (`0–64` gap
  switches vs. `4,400–5,800` at `5 ms`). At 2× fabric scale (`regular/32/6`, 96
  links), `elephant-pairs` scaled even higher (`160.0 Mbps` CUBIC
  `mptcp-4-ecn-25ms`, `156.4 Mbps` BBR `mptcp-8-static`, `143.8 Mbps` DCTCP
  `mptcp-8-ecn-25ms`), and `flowcut-ecn-only` remained #1 on `skewed-permutation`
  across all three CCs.

### Full Single-Seed Exploratory Matrices (`seed = 1, n = 1`, Part 8 Reference Tables)

#### `elephant-pairs` on `regular/16/6` (CUBIC, `25 Mbit/s` ECN links)

| Treatment (`elephant-pairs`, CUBIC, `regular/16/6`, 25 Mbit/s ECN links) | SprayPoint Goodput | `SPF-ECMP` Goodput | SprayPoint Peak Util | SprayPoint Retx / Reord |
| --- | ---: | ---: | ---: | --- |
| `static-1` (1 pinned TCP socket) | `64.62 Mbps` | `89.61 Mbps` | `0.960` | `124 retx / reord=29 (7.3ms)` |
| `gap-5ms` (idle-gap flowlets) | `79.49 Mbps` | `89.44 Mbps` | `0.750` | `103 retx / reord=29` *(123 switches)* |
| `flowcut-256k` (EDT pause + ACK drain) | `70.65 Mbps` | `89.42 Mbps` | `0.393` | `198 retx / reord=35` *(127 cuts / 52 ACK-drained)* |
| `flowcut-ecn` (RFC 6040 CE/ECE + 5 ms gap) | `77.88 Mbps` | `89.68 Mbps` | `0.682` | `150 retx / reord=29` *(110 ECN triggers)* |
| `mptcp-4-static` (4 subflows, 1 socket) | `128.75 Mbps` (`1.45×`) | `88.76 Mbps` | `0.876` | `115 retx / reord=29 (10.0ms)` |
| `mptcp-4-ecn-25ms` (`1 ms` ECN) | `134.62 Mbps` (`1.57×`) | `85.88 Mbps` | `0.686` | `37 retx / reord=24 (9.3ms)` *(272/653 ACK-drained)* |
| `per-packet` (1 socket + RACK-TLP) | `135.10 Mbps` (`1.57×`) | `86.14 Mbps` | `0.820` | `232 retx / reord=173` *(151.37 Mbps / 1.68× on BBR)* |
| `mptcp-8-ecn-only` (8 subflows + ECN FlowCut) | `144.55 Mbps` (`1.63×`) | `88.51 Mbps` | `0.715` | `62 retx / reord=14 (13.1ms)` *(462/997 ACK-drained)* |
| `mptcp-8-ecn-25ms` (`1 ms` ECN) | `161.79 Mbps` (`1.87×`) | `86.30 Mbps` | `0.693` | `74 retx / reord=18 (9.6ms)` *(920/1,499 ACK-drained)* |
| `mptcp-8-static` (`1 ms` ECN) | **`175.28 Mbps` (`1.97×`)** | `89.10 Mbps` | `0.835` | `16 retx / reord=24 (12.1ms)` *(128.44 @ 5 ms CoDel)* |
| `static-16` (16 parallel sockets) | **`193.21 Mbps` (`2.26×`)** | `85.52 Mbps` | `0.891` | `901 retx / reord=103` *(`211.33` @ `1 ms` ECN; `232.48 / 3.24×` in `tcp-sat-bbr`)* |

#### `elephant-pairs` Across CUBIC, DCTCP, and BBR (`5 ms` CoDel vs. `1 ms` ECN + `25 ms` Fallback)

| `elephant-pairs` on `regular/16/6` | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| `SPF-ECMP` ceiling (`static-1` / `mptcp-8-static` @ `1 ms` ECN) | `80.48` / `89.10 Mbps` | `89.18` / `87.02 Mbps` | `90.37` / `78.90 Mbps` |
| SprayPoint `static-1` (`1 ms` ECN) | `57.42 Mbps` (`21 retx`) | `88.31 Mbps` (`29 retx`) | `90.41 Mbps` (`427 retx`) |
| SprayPoint `mptcp-4-ecn-only` (`5 ms` CoDel, `gap=0`: HoL stall) | `67.08 Mbps` (`45.1ms`) | `84.95 Mbps` (`17.7ms`) | `40.11 Mbps` (`65.8ms`) |
| SprayPoint `mptcp-4-ecn-25ms` (`1 ms` ECN + `25 ms` fallback) | **`134.62 Mbps`** (`1.57×`, `9.3ms`) | **`125.90 Mbps`** (`1.44×`, `11.8ms`) | **`111.99 Mbps`** (`1.35×`, `22.0ms`) |
| SprayPoint `mptcp-8-ecn-only` (`5 ms` CoDel, `gap=0`) | `144.55 Mbps` (`1.63×`, `62 retx`) | `112.80 Mbps` (`1.39×`, `143 retx`) | **`118.80 Mbps`** (`1.59×`, `163 retx`) |
| SprayPoint `mptcp-8-static` (`5 ms` CoDel → `1 ms` ECN) | `128.44 →` **`175.28 Mbps`** (`1.97×`, `16 retx`) | `126.79 →` **`159.18 Mbps`** (`1.83×`, `25 retx`) | `75.36 →` `104.60 Mbps` (`1.33×`) |
| SprayPoint `static-16` (`5 ms` CoDel → `1 ms` ECN) | `190.44 →` **`211.33 Mbps`** (`185 retx`) | `174.75 →` **`207.01 Mbps`** (`135 retx`) | `154.14 →` **`183.80 Mbps`** (`9,147 retx`) |

#### `skewed-permutation` on `regular/16/6` (Goodput / Peak Util / Retx)

| Treatment | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| SprayPoint `flowcut-64k` (`flowcut`, blind byte cuts) | `71.25 Mbps` / `0.174` / `597` | — | `197.97 Mbps` / `0.452` / `2,865` |
| SprayPoint `flowcut-ecn` (`ordered-chaos`, `5 ms` gap + ECN) | `194.31 Mbps` / `0.426` / `941` (`g=4,798`) | `187.26 Mbps` / `0.490` / `1,576` (`g=5,496`) | `220.21 Mbps` / `0.454` / `3,154` (`g=4,410`) |
| SprayPoint `flowcut-ecn-only` (`ordered-chaos`, `gap=0`) | **`219.51 Mbps`** / `0.523` / `629` (`g=0`) | `211.78 Mbps` / `0.469` / `1,247` (`g=0`) | **`239.98 Mbps`** / `0.598` / `1,280` (`g=0`) |
| SprayPoint `flowcut-ecn-only` (`1 ms` ECN, `dctcp-mptcp`) | `214.06 Mbps` / `0.459` / `81` (`9.1ms`) | **`222.17 Mbps`** / `0.440` / `310` (`10.1ms`) | `239.43 Mbps` / `0.514` / `345` (`15.1ms`) |
| SprayPoint `flowcut-ecn-25ms` (`1 ms` ECN, `dctcp-mptcp`) | `213.90 Mbps` / `0.501` / `122` (`g=52`, `8.1ms`) | `222.14 Mbps` / `0.509` / `286` (`g=64`, `9.4ms`) | `230.03 Mbps` / `0.493` / `368` (`g=256`, `12.8ms`) |
| SprayPoint `mptcp-8-static` (`1 ms` ECN, `dctcp-mptcp`) | `178.72 Mbps` / `0.661` / `80` | `159.57 Mbps` / `0.626` / `66` | `161.42 Mbps` / `0.519` / `575` |
| SprayPoint `static-16` (`1 ms` ECN, `dctcp-mptcp`) | `178.48 Mbps` / `0.543` / `526` | `193.42 Mbps` / `0.481` / `735` | `185.30 Mbps` / `0.889` / `8,355` |
| `SPF-ECMP` `static-1` / `flowcut-ecn-only` (`1 ms` ECN) | **`291.51` / `278.32 Mbps`** (`0.82–0.87`) | **`290.28` / `282.71 Mbps`** (`0.86–0.91`) | **`272.14` / `294.36 Mbps`** (`0.92–0.97`) |

#### 32-Switch Exploratory Scale (`flowlet-regular-32-scale`, `regular/32/6`, 96 links, `25 Mbit/s`)

| Workload & Treatment on `regular/32/6` (`1 ms` ECN) | CUBIC | DCTCP | BBR |
| --- | ---: | ---: | ---: |
| `elephant-pairs` — `SPF-ECMP` ceiling (`static-1` / `mptcp-8-static`) | `81.90` / `87.71 Mbps` (`0.87–0.98`) | `89.54` / `88.37 Mbps` (`0.96–0.97`) | `90.74` / `81.42 Mbps` (`0.94–0.97`) |
| `elephant-pairs` — SprayPoint `static-1` | `76.95 Mbps` (`0.847`, `67 retx`) | `86.65 Mbps` (`0.930`, `3 retx`) | `67.86 Mbps` (`0.989`, `305 retx`, `21.2ms`) |
| `elephant-pairs` — SprayPoint `flowcut-ecn-only` | `76.81 Mbps` (`0.536`, `16 retx`) | `82.89 Mbps` (`0.543`, `29 retx`) | `90.66 Mbps` (`0.635`, `8.5ms`, `+34%`) |
| `elephant-pairs` — SprayPoint `mptcp-4-ecn-25ms` | `159.99 Mbps` (`1.82×`, `47 retx`) | `123.65 Mbps` (`1.45×`, `97 retx`) | `131.57 Mbps` (`1.62×`, `82 retx`) |
| `elephant-pairs` — SprayPoint `mptcp-8-ecn-25ms` | `146.94 Mbps` (`1.69×`, `65 retx`) | `143.81 Mbps` (`1.65×`, `88 retx`) | `132.85 Mbps` (`1.83×`, `101 retx`) |
| `elephant-pairs` — SprayPoint `mptcp-8-static` | **`173.19 Mbps`** (`1.97×`, `13 retx`) | **`162.53 Mbps`** (`1.84×`, `11 retx`) | **`156.37 Mbps`** (`1.92×`, `+107%` vs 16r) |
| `elephant-pairs` — SprayPoint `static-16` | **`206.50 Mbps`** (`2.30×`, `125 retx`) | **`208.56 Mbps`** (`2.40×`, `245 retx`) | **`192.03 Mbps`** (`5.22× SPF static-16`) |
| `skewed-permutation` (32 pairs) — SprayPoint `static-1` | `217.71 Mbps` (`0.611`, `93 retx`) | `170.50 Mbps` (`0.604`, `55.8ms`) | `207.11 Mbps` (`0.803`, `2,049 retx`, `168.6ms`) |
| `skewed-permutation` (32 pairs) — SprayPoint `flowcut-ecn-only` | **`222.55 Mbps`** (`0.400`, `107 retx`) | **`222.00 Mbps`** (`0.382`, `25.6ms`, `+30%`) | **`233.53 Mbps`** (`0.374`, `186 retx`, `72.0ms`) |
- **47-campaign `sokk-02` verification suite ([campaigns-sokk02.md](campaigns-sokk02.md))**:
  all 47 campaigns passed across 5 graph seeds (3 within-seed reps each = 15 runs/cell), Clos/Fat-Tree
  hardware-budget showdowns (`regular/16/6` delivers `2.1–3.0×` more goodput per
  switch than Fat-Tree `k=6`), link-bound scale up to **`regular/128/6`
  (`levels=2`, 128 Linux routers / 384 fabric links / 256 netns in one VM)**,
  mixed 64 KB RPC mice + elephants tail FCT (`-28%` BBR p99 with FlowCut; honest
  finding that MPTCP hurts short mice FCT) & Ring-AllReduce (`-31%` to `-35%`
  barrier time across all 3 CCs), mid-flow `reconv`/`blackhole` link failures,
  AQM `ce_threshold`/cooldown/gap + high-BDP sweeps, `regular/32/{4,6,8}` degree
  sweeps, **`NHA_GROUP` WCMP weighted SprayPoint (`16:4:1` hop-decay)**,
  **hop-class multiplicity normalization (`NormalizedHopDecay`, beating `SPF/ECMP`
  on `regular/32/8` permutations and bringing 64 KB mouse p99 within `1.1–1.9 ms`
  of `SPF/ECMP`)**, and **router-local loop-free adaptive decay (`AdaptiveHopDecay`,
  `spraypoint_ad`)**—which beat every static $\gamma$ and `SPF/ECMP` (`+22%–41%`)
  across live 3-phase `Hotspot -> Diffuse -> Hotspot` shifts while capturing
  `97%–100%` of `nd16` permutation speed and `95%–105%` of `nd2` elephant
  breakouts simultaneously across 32-switch $d = 4, 6, 8$ fabrics.

Larger fabrics (e.g., `regular/24/8`, `p=2, h=2, levels=1`) use the same factory:

```sh
nix build --impure --expr '
  (builtins.getFlake (toString ./.)).lib.mkSpraypointFlowletVmTest {
    system = "x86_64-linux";
    topology = "regular"; routers = 24; degree = 8; seed = 1;
    p = 2; h = 2; levels = 1;
  }' -L
```

Inspect `result/results/spraypoint-results/summary.md` and `results.json` for
per-cell goodput, peak directional link utilization, measured fabric hop-work,
UDP out-of-order rate / max displacement, TCP `TCP_INFO` retransmits / reordering,
and BPF `gap_switches` / `byte_switches`.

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

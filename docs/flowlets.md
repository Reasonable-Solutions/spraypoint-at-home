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
- **Packet-capture path proof**: before running measurements, `tcpdump` captures
  outer UDP `4799` across all router namespaces and verifies every hop against
  `spraypointctl dump`, asserting that a single inner 5-tuple stays pinned to one
  first hop in `static` mode and switches across multiple permitted first hops
  under both `gap` and `max_bytes` triggers.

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
```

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

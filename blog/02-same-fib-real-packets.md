# Part 2: Same FIB, Real Packets — Linux Netlink, Patched VPP/DPDK, and Distributed Holo IS-IS

*Part 2 of [SprayPoint at Home](./). Previous: [Part 1: Implementing SprayPoint from Scratch](01-spraypoint-from-scratch.md). Next: [Part 3: Testing Every 8-Node Graph in Existence](03-every-eight-node-graph.md).*

A flow simulator forwards whatever sits in a `BTreeMap`. Real routers have asynchronous ARP, interface-index churn across restarts, ECMP hash flags that omit themselves from state dumps, and link-state databases that disagree mid-flap.

We built the packet-forwarding backends around three rules:

1. **One `ForwardingState` IR:** Both the Linux netlink backend (`spraypoint-linux`) and the FD.io VPP/DPDK backend (`spraypoint-vpp`) consume the exact `ForwardingState` emitted by `spraypoint-core`. Neither computes routes or forwards packets in Rust userspace.
2. **No shadow FIB:** `spraypointd` records accepted intent before touching the dataplane, but `reconcile` reconstructs observed state solely by dumping the live kernel or VPP tables. Deleting a route out-of-band with `ip route del` or restarting VPP underneath the daemon must be detected, repaired, and followed by a zero-write pass.
3. **IS-IS discovers topology, never routes packets:** Under `holo-topology`, each router reads its local LSDB, computes its own SprayPoint FIB, and drops traffic if SprayPoint routes are absent rather than leaking into Holo’s shortest-path table.

---

## 1. Unmodified Linux 6.18 via Netlink (`spraypoint-linux`)

Standard Linux policy routing expresses two-context (`Spray` vs. `Pointing`) forwarding without custom kernel modules or router eBPF ([`docs/linux.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/linux.md); [Part 11](11-rocev2-on-expanders.md) later bumps this initial Linux 6.18 / VPP 26.02 stack to Linux 7.3.7 / VPP 26.10).

Each router namespace runs `spraypointd` over a reserved slice of netlink IDs:

| Kernel resource | Reserved range / value | Role |
| --- | --- | --- |
| Routing tables | `10000` (`Spray`), `10001` (`Pointing`) | Context-separated FIBs with `unreachable` default guards |
| Policy `ip rule` priorities | `10000–19999` | Ingress-interface (`iif`) binding to table `10000` or `10001` |
| Route / nexthop protocol | `242` | Ownership tag; foreign objects in reserved ranges fail closed |
| Singleton nexthops | `0x40000000 + interface_id` | Per-port IPv4 gateway + oif objects |
| Shared ECMP groups | `0x80000000 + group_id` | Standalone nexthop groups (`fib_multipath_hash_policy = 1`) |

Binding policy rules by ingress interface (`iif`) handles source-router revisits natively: packets entering `r0` from host `h0` hit table `10000` (`Spray`); if hop 2 bounces from `r1` back through `r0` on a fabric port, `iif` selects table `10001` (`Pointing`) instead of re-spraying. Both tables end in low-priority `unreachable` routes so missing prefixes never fall through to Linux’s `main` table.

In `vm-cube-8`, an 8-router KVM cube tests all 27 operation prefixes of an interrupted netlink install, then steps through 82 link and router failure/restoration checkpoints across SprayPoint and `SPF-ECMP`, capturing UDP probes with `tcpdump` on every router and reconstructing paths by IP ID and TTL against `ForwardingState`.

---

## 2. FD.io VPP 26.02 + DPDK 26.03 (`spraypoint-vpp`)

To test a polling userspace dataplane with one VM per router and DPDK-owned `virtio` NICs (`vfio-pci`), we built `spraypoint-vpp` against VPP’s binary C VAPI ([`docs/vpp.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/vpp.md)). Enforcing exact read-back reconciliation required four fixes:

1. **Table `10002` recursive group carriers:** Host prefixes in tables `10000` and `10001` resolve recursively through `/32` carrier prefixes (`198.19.0.0/16`) in private table `10002`, preserving shared group identity across route dumps and mid-plan crashes. We avoid `resolve-via-host` (which VPP 26.02 omits on read-back) and recognize VPP’s auto-imported neighbors by their `attached_export` FIB source.
2. **Adding a flow-hash getter to VPP 26.02 ([`nix/vpp-flow-hash.patch`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/vpp-flow-hash.patch)):** Upstream VPP exposes binary API setters for IPv4 flow-hash flags, but no getter. Rather than scraping CLI text or trusting cached state, we patched a read-only `spraypoint_get_ip4_flow_hash` RPC into VPP. Injecting hash-flag drift fails convergence despite matching route digests, repairs in four VAPI writes, and re-converges to zero writes.
3. **DPDK 26.03 mempool ops limit:** Booting VPP 26.02 against DPDK 26.03 failed because built-in DPDK drivers filled all 16 slots of `RTE_MEMPOOL_MAX_OPS_IDX` before VPP registered its two buffer allocators—and VPP ignored the registration failure. Raising the limit to 32 and checking return codes fixed startup.
4. **Excluding VFIO NICs from `dhcpcd`:** On 16-router multi-VM boots, guest `dhcpcd` raced with `vfio-pci` binding. Filtering fabric MACs out of DHCP kept management interfaces kernel-owned and fabric ports attached to DPDK.

Across the 84-checkpoint multi-VM cube suite, VPP forwarded 1,146,880 flows, dropped all 112 probes to isolated routers, verified source-router revisits in `Pointing`, and recovered across both `spraypointd` and VPP restarts by matching interfaces on MAC address rather than ephemeral `sw_if_index`.

An alternating-order throughput check (`nix build .#vpp-performance`) also calibrated expectations for nested virtualization: over QEMU/VDE virtual switches on a shared laptop CPU, kernel Linux beat polling VPP on multi-stream TCP (2.23–3.55 Gbit/s vs. 1.01–1.30 Gbit/s), and `iperf` 3.21’s un-retried UDP control handshake aborted 9 of 108 runs under load (retained explicitly as `setup_failed`).

---

## 3. Distributed IS-IS Without Fallthrough (`holo-topology`)

In [`docs/holo.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/holo.md), each router runs unmodified **Holo 0.9.0** speaking Level-2 P2P IS-IS. Local `spraypointd` polls Holo’s LSDB over loopback gNMI (`ietf-routing:routing`), projects reciprocal live adjacencies and `/24`-derived host IDs into a canonical graph, and runs the strict SprayPoint calculator.

Because Holo also installs its own SPF routes into Linux’s `main` table, we verify non-bypass explicitly:

- **Linux:** All host and fabric interfaces bind to tables `10000`/`10001` ending in `unreachable`. A negative VM test sends `SIGSTOP` to `spraypointd`, deletes a SprayPoint route, and verifies immediate packet drop while Holo’s `main` route remains up; `SIGCONT` restores delivery.
- **VPP:** DPDK owns fabric NICs directly. Holo runs in a control namespace behind a `FORWARD DROP` firewall, and a 105-line C VPP plugin ([`nix/vpp-isis.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/vpp-isis.c)) punts only validated Link-Layer IS-IS PDUs between each DPDK port and its control TAP:

```c
/* llc-input has already consumed the LLC header. Validate the
 * original SAP/control bytes and a complete standard common header.
 * Only the four P2P/Level-2 PDUs used by this lab are transported. */
if (!(b->flags & VLIB_BUFFER_NEXT_PRESENT) &&
    rewind >= 17 && rewind <= 64 &&
    p[-3] == 0xfe && p[-2] == 0xfe && p[-1] == 3 &&
    spraypoint_isis_valid (p, b->current_length))
  {
    vnet_buffer (b)->sw_if_index[VLIB_TX] = peers[rx];
    vlib_buffer_advance (b, -rewind);
    next = 1;
    error = physical[rx] ? TO_HOST : TO_FABRIC;
  }
```

IPv4, IPv6, ARP, and malformed LLC frames go straight to `error-drop`, and interface-delete hooks clear `peers[index]` so `sw_if_index` reuse cannot cross-wire ports. `vm-holo-backend-equivalence` boots both 8-router fabrics—Linux and VPP—under Holo IS-IS and verifies identical converged FIBs across link faults, router faults, restorations, and Holo restarts.

---

## 4. Four Cracks at 128 Routers

With simulator and packet backends aligned, we swept parameters on 128-router regular graphs across degrees 4, 8, and 16: 7,200 constructions, 13,200 paired traffic runs, and 208 router-by-router update schedules ([`docs/sweeps/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/README.md)).

On 16-flow equal-demand permutations, SprayPoint cut median peak link load to 0.615× SPF at degree 8 ($p = 4, h = 2, \ell = 1$) and 0.480× SPF at degree 16 ($p = 4, h = 4, \ell = 1$), winning 20 of 20 cases at a cost of 47–70% more hop work. The same sweep exposed four problems:

1. **All-pairs and elephants reversed the win:** The degree-16 configuration that scored 0.480× SPF on equal permutations rose to 1.707× SPF on all-pairs (losing 20/20) and 1.200× SPF when one elephant carried 75% of each pair’s demand.
2. **Extra waypoint levels failed construction:** Requesting $\ell = 2$ at $p = 4$ failed 20 of 20 constructions even on intact degree-8 and degree-16 graphs (`insufficient waypoint candidates`).
3. **Screening 100 fault cases missed held-out failures:** Degree-8 ($p = 4, h = 2, \ell = 1$) passed 100/100 screening topologies, then failed 4/4 fresh held-out graphs when two links adjacent to one router went down.
4. **Converged loop-freedom did not prevent router-by-router update micro-loops:** Stepping router-by-router from a pre-fault FIB to a newly verified post-fault FIB produced transient loops in 40/96 SprayPoint schedules and 31/108 SPF schedules across ascending, descending, and hashed router orders. In [`docs/sweeps/transient-loop.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/transient-loop.json), mixed old/new `POINTING_TABLE` state looped 2.34% of demand until step 126. ([Part 10](10-adaptive-wcmp.md) shows that asynchronous updates to `SPRAY_TABLE` weights *alone* are loop-free over a fixed `POINTING_TABLE`, and [Part 17](17-closing-the-clos-loop.md) closes full `POINTING_TABLE` transitions via Lean-verified reverse-Kahn `oFIB` wave staging—eliminating transient loops across 96/96 SprayPoint and 108/108 SPF schedules in 5–6 parallel waves.)

To understand why connected graphs reject SprayPoint without guessing from random samples, [Part 3](03-every-eight-node-graph.md) enumerates every connected non-isomorphic graph up to 8 vertices.

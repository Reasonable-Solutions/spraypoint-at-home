# Part 2: Same FIB, Real Packets — Linux Netlink, Patched VPP/DPDK, and Distributed Holo IS-IS

*Part 2 of [SprayPoint at Home](./). Previous: [Part 1: Implementing SprayPoint from Scratch](01-spraypoint-from-scratch.md). Next: [Part 3: Testing Every 8-Node Graph in Existence](03-every-eight-node-graph.md).*

A flow simulator will happily forward anything you put in a `BTreeMap`. Real routers have netlink quirks, asynchronous ARP, interface-index churn across daemon restarts, ECMP hash-policy flags that silently drop out of state dumps, and distributed link-state databases that disagree while a link is flapping.

When I built the physical backends for `spraypoint-at-home`, I set three architectural rules:

1. **One portable `ForwardingState`:** Both the Linux kernel backend (`spraypoint-linux`) and the FD.io VPP/DPDK backend (`spraypoint-vpp`) must consume the exact same declarative `ForwardingState` struct as the simulator. Neither backend gets to invent routes or forward packets in Rust userspace.
2. **No shadow FIB database:** `spraypointd` persists accepted *intent* before touching the dataplane, but during reconciliation it must reconstruct observed forwarding state **solely by reading the live Linux kernel or VPP tables back**. If someone deletes a route with `ip route del` or restarts VPP underneath the daemon, `reconcile` has to see the drift and repair it—then make zero writes on the next pass.
3. **Distributed IS-IS discovers topology, never routes packets:** When running with Holo IS-IS (`holo-topology`), each router learns the graph from its local LSDB, computes its own FIB, and proves that missing SprayPoint routes fail closed rather than leaking into Holo’s shortest-path table.

Getting all three working across NixOS KVM fabrics turned up some great systems war stories—and exposed a critical distributed-systems catch at the end.

---

## Backend 1: Unmodified Linux 6.18 via Netlink (`spraypoint-linux`)

Can standard Linux policy routing express SprayPoint’s two-context (`Spray` vs. `Pointing`) forwarding without eBPF or custom kernel modules? Yes—cleanly ([`docs/linux.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/linux.md); later chapters bump this initial Linux `6.18` / VPP `26.02` harness to Linux `7.3.7` / VPP `26.10` in [Part 11](11-rocev2-on-expanders.md)).

Each router namespace runs `spraypointd` owning a strict slice of netlink IDs:

| Kernel resource | Reserved range / value | Role |
| --- | --- | --- |
| Routing tables | `10000` (`Spray`), `10001` (`Pointing`) | Context-separated FIBs with `unreachable` default guards |
| Policy `ip rule` priorities | `10000–19999` | Ingress-interface (`iif`) binding to table `10000` or `10001` |
| Route / nexthop protocol | `242` | Ownership tag; foreign objects in reserved ranges fail closed |
| Singleton nexthops | `0x40000000 + interface_id` | Per-port IPv4 gateway + oif objects |
| Shared ECMP groups | `0x80000000 + group_id` | Classic nexthop groups (`fib_multipath_hash_policy = 1`) |

Binding policy rules by **ingress interface** (`iif`) handles SprayPoint’s trickiest corner case automatically: when host `h0` injects a packet into `r0`, `iif` selects table `10000` (`Spray`), which hashes across all active fabric links; if `r0` sends the packet to `r1` and `r1`’s `Pointing` table sends it *back* to `r0` on a fabric interface, `iif` on that fabric port selects table `10001` (`Pointing`), carrying the packet onward to its destination instead of re-spraying it. Both tables install low-priority `unreachable` default routes so an unprogrammed prefix drops immediately instead of falling through to Linux’s `main` table.

To prove this wasn’t fragile, the KVM harness (`vm-cube-8`) boots an 8-router cube fabric, tests all **27 operation prefixes** of an interrupted initial netlink install to verify partial-failure recovery, and then runs **82 exhaustive failure/restoration checkpoints**—every single link and every single router taken down and restored across both SprayPoint and `SPF-ECMP`, capturing UDP probes via `tcpdump` on every router and reconstructing paths by packet ID and TTL to verify that every hop obeys the core `ForwardingState`.

---

## Backend 2: FD.io VPP 26.02 + DPDK 26.03 (`spraypoint-vpp`)

Linux namespaces share one kernel inside one VM. To test a true polling userspace dataplane with one VM per router and DPDK-owned `virtio` NICs (`vfio-pci`), I built `spraypoint-vpp` over VPP’s C VAPI headers ([`docs/vpp.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/vpp.md)).

Holding VPP to the same "no shadow FIB, exact read-back" standard forced four engineering fixes:

1. **Table `10002` recursive group carriers:** To preserve named, shared nexthop groups that can be read back losslessly from VPP route dumps—even after a mid-plan crash—host prefixes in tables `10000` (`Spray`) and `10001` (`Pointing`) resolve recursively via internal `/32` carrier addresses (`198.19.0.0/16`) living exclusively in private table `10002`. Carrier routes own the physical nexthops. We avoid VPP’s `resolve-via-host` flag because VPP 26.02 silently omits it on route read-back, and we identify VPP’s auto-imported neighbor entries via their `attached_export` FIB source.
2. **Patching a missing getter into VPP 26.02 ([`nix/vpp-flow-hash.patch`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/vpp-flow-hash.patch)):** Convergence isn’t just prefixes—if a table’s L4 flow-hash mask or router hash seed drifts, ECMP stops spraying. Upstream VPP 26.02 exposes binary API *setters* for IPv4 flow-hash flags, but **no getter**. Rather than scraping CLI strings or trusting a cached flag, our Nix build patches a read-only `spraypoint_get_ip4_flow_hash` RPC into VPP. In testing, injecting hash-only drift triggers non-convergence despite identical route digests, repairs in exactly four VAPI writes, and re-converges to zero writes.
3. **Expanding DPDK 26.03’s mempool allocator registry:** Booting VPP 26.02 against system DPDK 26.03 blew up because DPDK’s built-in drivers registered 16 mempool operations—filling every slot of `RTE_MEMPOOL_MAX_OPS_IDX` (`16`) before VPP tried to register its two custom buffer allocators (worse, VPP didn’t check the registration error before continuing!). Bumping DPDK’s registry from 16 to 32 slots and adding error checks fixed it cleanly.
4. **Keeping `dhcpcd` paws off VFIO ports:** On the 16-router degree-6 multi-VM run, guest `dhcpcd` raced with `vfio-pci` binding on static fabric NICs. Explicitly excluding fabric MACs from DHCP left management kernel-owned and fabric ports cleanly owned by DPDK.

Across the full 84-checkpoint multi-VM cube suite, VPP delivered **1,146,880 flows**, classified all 112 probes to dead routers as unreachable, exercised source-router revisits in `Pointing`, and survived both daemon restarts and full VPP process restarts (recovering interfaces by MAC rather than ephemeral `sw_if_index`).

An optional head-to-head VM throughput run (`nix build .#vpp-performance`, rebooting and alternating order across repetitions) also gave a healthy dose of benchmarking realism: inside QEMU/VDE virtual switches on a shared laptop CPU, kernel Linux actually beat polling VPP on multi-stream TCP (`2.23–3.55 Gbit/s` vs. `1.01–1.30 Gbit/s`), and `iperf 3.21`’s un-retried UDP control handshake aborted 9/108 matrices under load—all retained explicitly as `setup_failed` rather than swept under the rug.

---

## Distributed IS-IS without letting Holo cheat (`holo-topology`)

Static JSON files prove dataplane mechanics, not distributed control-plane convergence. In [`docs/holo.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/holo.md), each router runs unmodified **Holo 0.9.0** speaking Level-2 P2P IS-IS, while local `spraypointd` polls Holo’s operational LSDB over loopback gNMI (`ietf-routing:routing`), projects reciprocal live adjacencies and deterministic `/24`-derived host IDs into a canonical graph, and runs the strict SprayPoint calculator locally.

The subtle hazard here is **accidental connectivity**: Holo calculates its own SPF routes and installs them into Linux’s `main` table! How do you prove packets are actually using SprayPoint and not falling through to Holo?

- **On Linux:** Every host and fabric interface is bound to tables `10000`/`10001` (including unlearned/down port guards) ending in `unreachable`. Our negative VM test `SIGSTOP`s `spraypointd`, deletes an authoritative SprayPoint route, and verifies that packets drop immediately even though Holo is alive and its `main` table has a working route; `SIGCONT` restores forwarding automatically.
- **On VPP:** DPDK owns the fabric NICs, so Linux never sees fabric frames at all. Holo runs in an isolated control namespace with a `FORWARD DROP` firewall, and a **105-line C VPP plugin** ([`nix/vpp-isis.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/vpp-isis.c)) bridges *only* validated Link-Layer IS-IS PDUs between each DPDK port and its control TAP:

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

IPv4, IPv6, ARP, and malformed LLC frames hit `error-drop`; interface deletion hooks wipe `peers[index]` immediately so `sw_if_index` reuse can never cross-wire two ports. Running `vm-holo-backend-equivalence` boots both 8-router fabrics—Linux and VPP—under distributed IS-IS and proves their converged FIBs are semantically identical across link/router failures, restorations, and Holo outages.

---

## Two cracks appear at 128 routers

With the simulator and real routers speaking the exact same language, I ran my first parameter sweep on **128-router regular fabrics** across degrees 4, 8, and 16: 7,200 construction cases, 13,200 paired traffic comparisons, and 208 router-by-router recovery schedules ([`docs/sweeps/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/README.md)).

On 16-flow equal-demand permutation traffic, SprayPoint looked fantastic on denser fabrics: median peak link load dropped to **0.615× SPF** at degree 8 (`p=4, h=2, L=1`) and **0.480× SPF** at degree 16 (`p=4, h=4, L=1`), winning 20/20 cases at the cost of 47–70% more total hop-work.

Then four uncomfortable facts jumped out of the same sweep:

1. **All-pairs and elephant flows flipped the sign completely.** That exact same winning degree-16 configuration (`0.480× SPF` on 16 equal permutation flows) hit **1.707× SPF** on all-pairs traffic (losing 20/20 cases) and **1.200× SPF** as soon as one elephant flow carried 75% of each pair’s demand!
2. **More waypoint levels broke construction.** Requesting `L=2` at `p=4` failed **0/20** constructions even on healthy degree-8 and degree-16 fabrics (`insufficient waypoint candidates`).
3. **Passing a 100-case failure screen didn’t mean a parameter set was safe.** Degree-8 `p=4, h=2, L=1` passed 100/100 healthy and fault screen cases—and then **rejected on 4/4 fresh held-out graphs** when two links adjacent to one router failed!
4. **Loop-free before + loop-free after $\neq$ loop-free during updates.** Stepping router-by-router from a stale post-fault FIB to a newly verified FIB produced **transient micro-loops in 40/96 SprayPoint schedules and 31/108 SPF schedules** (regardless of ascending, descending, or hashed router order). In the worst case—preserved as [`docs/sweeps/transient-loop.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/transient-loop.json)—mixed old/new state looped 2.34% of total fabric demand until step 126. (Note: [Part 10](10-adaptive-wcmp.md) later proves that asynchronous updates to `SPRAY_TABLE` weights *alone* are loop-free over a fixed `POINTING_TABLE`, whereas hitless `POINTING_TABLE` topology transitions—via `oFIB` reverse-topological staging or 2-epoch packet tags—remain an open control-plane step.)

---

## Where this pushed the research next

The 128-router sweep shattered any hope of picking one magic `(p, h, L)` tuple and calling it a day. Construction viability failed on held-out faults; traffic gains vanished or reversed under all-pairs and elephants.

To understand *why*—without guessing from a handful of random regular seeds—I decided to go down to the bedrock: enumerate **every connected non-isomorphic graph up to 8 nodes** and watch the SprayPoint state machine fail under a microscope.

That’s **[Part 3: Testing Every 8-Node Graph in Existence](03-every-eight-node-graph.md)**.

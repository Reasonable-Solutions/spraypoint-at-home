# VPP / DPDK backend

This experimental backend installs the **same core forwarding state** as the
simulator and Linux backend. Rust owns routing and reconciliation. FD.io VPP owns
packet forwarding; its DPDK virtio PMD owns the VM fabric NICs. This is not a
custom DPDK forwarding implementation and does not use VPP's Python API.

## Build and test

```sh
nix build .#spraypointd-vpp
nix develop .#vpp -c cargo test -p spraypoint-vpp --features native
nix build .#checks.x86_64-linux.vm-vpp-pair
nix build .#checks.x86_64-linux.vm-vpp-cube-8
```

The two-router gate explicitly uses SPF: two routers cannot satisfy the strict
SprayPoint construction. The eight-router cube exercises both SprayPoint and
SPF. Unsupported constructions are rejected before launching VMs, never silently
replaced by SPF.

The reusable factory accepts the same generator parameters as the Linux test:

```sh
nix build --impure --expr '
  (builtins.getFlake (toString ./.)).lib.mkSpraypointVppVmTest {
    system = "x86_64-linux";
    topology = "regular"; routers = 16; degree = 6; seed = 1;
    p = 1; h = 1; levels = 1;
    flowsPerPair = 256; smoke = true;
  }'
```

`smoke` skips exhaustive physical failures, not construction preflight or packet
path checks. Omit it for all single-link and single-router failures/restorations.
Use `scenario = ./scenario.json;` instead of generator arguments to supply an
existing topology. `dataplane = "linux"` runs the multi-VM Linux comparison.

Each router gets two vCPUs and 2 GiB by default. Tests require host KVM access;
an execution sandbox may hide `/dev/kvm` even when the host supports it. The test
uses one isolated virtual network per edge, with explicit limits of 254 links
and 254 routers imposed by this NixOS/QEMU network fixture. Paper-sized simulations
remain a separate target; this fixture does not claim paper-sized VM support.

## Forwarding representation

| VPP table | Purpose |
| --- | --- |
| 10000 | Host ingress: spray context |
| 10001 | Fabric ingress: pointing context |
| 10002 | Internal recursive next-hop group carriers |

A host prefix resolves through a group carrier /32 in table 10002. Carrier
routes contain the physical next hops. This preserves independently named groups
and lets the backend reconstruct actual state from VPP table/route/interface
dumps, including partially applied plans. No shadow forwarding-state database is
used. The carrier addresses occupy 198.19.0.0/16 **only in that internal table**;
they are not packet destinations or ingress addresses. Local delivery is a direct
host-interface route. Unreachable entries use VPP's ICMP-unreachable action.

Read-back canonicalizes interface-created prefixes and recognizes VPP's local,
connected and ARP-generated routes. The versioned route dump and FIB-source dump
identify opaque attached-neighbour imports by their reported `attached_export`
source. The adapter does not rely on `resolve-via-host`, a flag VPP 26.02 omits
from route read-back; the private carrier table contains only owned /32s and
built-in drops.

The prototype supports IPv4, fixed wiring, one bound address per interface and
unit-weight groups of at most 255 next hops. Fabric subnets must be
disjoint from every host prefix and from other locally bound fabric subnets;
overlap is rejected before any VPP writes to prevent connected/local routes
from shadowing calculated host routes. Interfaces are identified by unique
configured MAC, not a remembered VPP interface index. Router process restarts can
therefore recover after VPP assigns new indices. It reserves tables with names
`spraypoint-r<router>-<table>` and rejects foreign table names, addresses, paths,
and unsupported desired state. Use a dedicated VPP instance; table IDs and global
flow-hash router ID are not a multi-tenant allocation protocol.

Ingress interfaces select the context on every arrival. A return to the source
router on a fabric link remains in the pointing context. VPP uses IP addresses,
ports, and protocol for per-flow ECMP, with a router-specific hash input. VPP,
Linux, and the simulator need not select the **same** path for a given flow ID;
observed paths must belong to the core's permitted forwarding graph.

Convergence includes live per-table flow-hash masks and the global hash router ID,
not only logical routes. Reconciliation repairs drift and incomplete table setup,
then repeated reconciliation makes zero writes. The pinned VPP package adds the
read-only `spraypoint_get_ip4_flow_hash` binary API because upstream 26.02 exposes
setters but no corresponding getter. The adapter requires this patched VPP build;
it does not substitute cached values or CLI parsing when the getter is absent.

`spraypoint-vpp` is portable without its `native` feature. `NativeApi` uses a
small C bridge compiled against the pinned VPP-generated C VAPI headers. No
Rust copies of VPP API message layouts or Python subprocess control are involved.
Replies cross a bounded, host-endian owned-record ABI; request failures poison
the connection so subsequent requests can reconnect. Reconciliation is retryable,
not atomic across routers; transient update loops remain possible as documented
for the existing backends.

## VM isolation and evidence

Only enumerated **guest fabric** PCI functions are bound to vfio-pci. The
management NIC remains kernel-owned. Unsafe no-IOMMU VFIO is enabled inside test
guests only, never on the build host. VPP uses hugepage buffers and a polling
worker; host networks connect through VPP TAP interfaces in guest namespaces.
Linux IP forwarding is disabled in VPP correctness cases.

The harness checks real FIB read-back, zero-write repeated reconciliation,
external route deletion, every initial reconciliation operation prefix, daemon
restart, live hash/router-ID drift, and VPP restart while the daemon remains alive.
Mock tests additionally inject failures at each individual initial-install API
write, including lost replies after successful writes within a single logical
operation. The VM harness captures VPP Ethernet
TX packets and reconstructs forwarding by source MAC, flow marker, and TTL using
the existing path verifier. It requires all expected probes and all installed
first hops to be exercised. Capture truncation/saturation fails the test. Success
artifacts retain per-checkpoint FIBs, probes, path diversity, link loads, counters,
and journals; packet captures are retained on failure only.

The local VPP package override fixes a missing `limits.h` include and expands
DPDK 26.03's mempool operations registry from 16 to 32 slots. The system package
loads 16 built-in allocators before VPP registers its two custom allocators.
Both packages are rebuilt with the matching header; VPP now checks registration
errors rather than continuing with an invalid allocator.

## Validation evidence

The 2026-09-07 local KVM run passed the two-router gate and the complete
eight-router degree-3 cube test. The cube run covered both strategies, every
single-link and single-router failure/restoration, external route drift,
daemon/VPP restarts, and 27 interrupted initial-install prefixes. Across 84
checkpoints it delivered 1,146,880 flows and correctly classified 112 probes to
failed routers as physically unreachable. All observed paths satisfied the core
forwarding state, and every restoration recovered the baseline FIB.

The cube's baseline mean fabric path length was 2.5693 hops for SprayPoint and
1.7143 for SPF/ECMP. SprayPoint exercised source-router revisits in the pointing
context. These are correctness/path measurements, not throughput measurements.

The full cube run took about 48 minutes on the shared development host. Its
artifacts are in
`/nix/store/wv9i5y9jhfmz9sqph8knzpzw30jm4i6x-vm-test-run-spraypoint-vpp-8/spraypoint-results`;
store paths are local evidence and may eventually be garbage-collected.

The parameterized 16-router degree-6, seed-1 smoke run also passed: four packet
checkpoints delivered 245,760 flows, including drift and VPP-restart recovery,
with 51 initial-install prefixes tested. Baseline means were 2.8424 SprayPoint
hops and 1.6250 SPF hops. Its exhaustive failure **construction preflight** passed;
physical link/router failures were exercised in the cube test, not this smoke
run. Artifacts:
`/nix/store/nazmh3rib19452zz1fkzy2v81rq4g7ay-vm-test-run-spraypoint-vpp-16-smoke/spraypoint-results`.

That larger run exposed dhcpcd managing fabric interfaces during VFIO handoff.
The fixture now explicitly excludes all static fabric NICs from DHCP; management
networking remains kernel-owned.

Final checks passed with that configuration: the two-router VM gate, the existing
Linux-backend VM smoke test, all 59 native-feature Rust tests, benchmark compilation,
Clippy, rustdoc, Python harness tests, formatters, and cargo-hakari verification.

The subsequent address-overlap and hash-reconciliation fixes passed all 64
native-feature Rust tests (including ten VPP backend tests), all 11 Python harness
tests, Clippy, and Rust/Python/Nix formatting checks. The updated two-router gate
passed four checkpoints (2,048 delivered probes); the eight-router smoke run
passed five checkpoints (71,680 probes), including both routing strategies and
packet forwarding after live hash/router-ID drift and VPP restart. Hash-only
drift reports non-convergence despite identical logical FIB digests, repairs with
exactly four writes, and then reconciles with zero writes. The full exhaustive
physical-failure suite above was not rerun for these fixes.

## Optional performance experiment

```sh
nix build .#vpp-performance
```

The benchmark uses the same virtual fabric and resource budget, rebooting between
Linux and VPP cohorts and alternating their order across three repetitions.
Both run SprayPoint and SPF. It measures TCP pair, permutation and all-pairs
traffic, and UDP permutation traffic with 128/1400-byte payloads at three offered
rates. Eight parallel streams per pair expose ECMP. Correctness probes run before
timed traffic; packet capture is off during throughput measurements. Guest jobs
wait on a shared start barrier to reduce launch skew.
UDP rates are configured aggregate targets, not guaranteed offered traffic:
source CPU can limit the actual sender rate. Both measured send and receive
rates are retained, including the original iperf `sum_sent`/`sum_received` data.

Iperf UDP setup uses an un-retried request/reply exchange. A missing setup reply
can abort a stream before any measurement interval, particularly while other
flows are loading the fabric. Those cases are retained as `setup_failed`, with
null aggregate throughput/loss/fairness, not counted as valid partial-matrix
measurements. Other generator errors still fail the experiment. See the pinned
[iperf 3.21 setup implementation](https://github.com/esnet/iperf/blob/3.21/src/iperf_udp.c#L679-L718).

Results include raw iperf3 JSON with stream details, receiver throughput, UDP
loss, TCP retransmissions, per-host-pair rates and Jain fairness across those
pairs (each aggregates eight streams), CPU/softirq snapshots, and VPP counters.
This is a **VM/VDE/virtio baseline**, not a hardware DPDK performance claim.
Polling CPU, source/sink CPU,
virtual switch overhead and host scheduling all matter. No test assumes VPP or
SprayPoint must outperform the alternatives.

Generators and sinks are pinned to guest vCPU 0; VPP uses main core 0 and worker
core 1. Linux retains its normal interrupt/softirq scheduling. Both receive the
same two-vCPU budget, but traffic generation is not isolated onto separate hosts.
Use the recorded CPU and actual sender rates when interpreting a bottleneck.

### First measured baseline (2026-09-07)

The three-repetition run completed in 45 minutes on an Intel Core Ultra 7 255H
host, using Linux 6.18.49, iperf 3.21, VPP 26.02, and the patched DPDK 26.03.
Host one-minute load averages ranged from 3.71 to 21.63. All 12 correctness
checkpoints passed. Of 108 measurement cases, 99 completed and nine had UDP setup
failures (three Linux, six VPP). All 36 TCP cases completed.

Aggregate TCP receiver goodput, **Gbit/s**, median of three repetitions:

| Backend / strategy | One pair | Permutation | All pairs (min–max) |
| --- | ---: | ---: | ---: |
| Linux / SprayPoint | 1.206 | 2.225 | 3.554 (3.308–3.688) |
| Linux / SPF | 1.433 | 2.601 | 4.069 (3.217–4.343) |
| VPP / SprayPoint | 0.549 | 1.005 | 1.299 (1.284–1.395) |
| VPP / SPF | 0.372 | 1.088 | 1.539 (1.468–1.556) |

UDP permutation at a **1 Gbit/s configured target**. Medians include only
complete matrices; `n` is the number of valid repetitions out of three. These
small and unequal sample counts do not establish statistical confidence.

| Backend / strategy | Payload bytes | n | Actual send Mbit/s | Receive Mbit/s | Iperf loss % |
| --- | ---: | ---: | ---: | ---: | ---: |
| Linux / SprayPoint | 128 | 1 | 190.276 | 107.127 | 43.797 |
| Linux / SPF | 128 | 2 | 247.283 | 150.053 | 39.003 |
| VPP / SprayPoint | 128 | 2 | 182.216 | 85.673 | 52.719 |
| VPP / SPF | 128 | 1 | 183.093 | 106.268 | 42.069 |
| Linux / SprayPoint | 1400 | 3 | 999.884 | 999.066 | 0.084 |
| Linux / SPF | 1400 | 3 | 999.867 | 994.303 | 0.571 |
| VPP / SprayPoint | 1400 | 2 | 999.416 | 717.158 | 28.243 |
| VPP / SPF | 1400 | 3 | 1002.071 | 864.799 | 13.891 |

Linux was faster than this VPP configuration in these TCP patterns. SprayPoint
did not consistently outperform SPF; it did improve VPP's single-pair result.
The small-packet generators did not achieve the configured rate, and substantial
additional loss occurred. This experiment does not isolate a forwarding-only
capacity limit or determine which VM component is the bottleneck.

Raw evidence, per-case results, CPU/counter snapshots, versions, and setup-failure
diagnostics:
`/nix/store/2pxih6l948grrdq6lp8i0gpdxcsdd468-vm-test-run-spraypoint-vpp-8`.
The final reporting function was checked against all 108 raw records: status,
received bytes/rate, and fairness matched the saved results. The table above
also reconstructs actual sender rates from those records. The saved run's older
`offered_bps` field means the configured target; current output calls it
`target_bps` and separates UDP loss from TCP retransmissions. No traffic case was
rerun or selected based on its throughput result.

# Holo IS-IS topology and convergence tests

Holo is a distributed topology source, not the authoritative fabric route
calculator. Each router runs its own unmodified Holo and its own `spraypointd`.
The controller reads **only local modeled operational state**, learns remote
routers and host-prefix ownership from the LSDB, then invokes the existing
SPF/ECMP or strict SprayPoint calculator. Linux and VPP still consume declarative
`ForwardingState`; neither backend interprets IS-IS.

The existing simulator and static Linux/VPP suites remain available. No topology
aggregator, Holo fork, routing fallback, IP punt, or alternative SprayPoint
algorithm is involved.

## Run

All packages, including Holo 0.9.0 and VPP 26.02, come from the pinned flake.
These builds need the Nix daemon and KVM; a sandbox hiding `/dev/kvm` is not
evidence that the host lacks virtualization.

```sh
# Tiny capability/LSDB equality gate, no dataplane.
nix build .#checks.x86_64-linux.vm-holo-pair -L

# Eight-router degree-three Linux namespace fabric; both algorithms.
nix build .#checks.x86_64-linux.vm-holo-cube-8 -L

# Actual DPDK-owned virtio NICs, one VM per router.
nix build .#checks.x86_64-linux.vm-holo-vpp-pair -L
nix build .#checks.x86_64-linux.vm-holo-vpp-cube-8 -L

# Builds both eight-router suites and compares their observed FIB semantics.
nix build .#checks.x86_64-linux.vm-holo-backend-equivalence -L

# Optional exhaustive single-link/router schedule, not a default flake check.
nix build .#holo-chaos-16 -L
```

The pair is an SPF transport gate, not a two-router SprayPoint construction.
The eight-router tests use cube/8/3, seed 72555, p=h=levels=1 and 256 flows per
ordered pair. Both algorithms run the same baseline, representative single-link
and single-router failure/restoration, route-drift and provider-outage cases.
The optional 16/6 profile uses seed 1. No parameters are retuned after failure.

Factories take the same physical scenario or generator parameters as the static
tests, plus `topologySource = "static" | "holo"`:

```nix
# One VM, Linux namespaces. Holo additionally accepts gateOnly and chaos.
(builtins.getFlake (toString ./.)).lib.mkSpraypointVmTest {
  system = "x86_64-linux";
  topologySource = "holo";
  topology = "regular";
  routers = 16;
  degree = 6;
  seed = 1;
  timeout = 10800;
}

# One VM per router. dataplane = "linux" also works with this runner.
(builtins.getFlake (toString ./.)).lib.mkSpraypointVppVmTest {
  system = "x86_64-linux";
  topologySource = "holo";
  dataplane = "vpp";
}
```

Supply expressions through `nix build --impure --expr '…' -L`. A custom
`scenario = ./scenario.json` supplies topology, hosts, seed and strategy, but the
VM fixture deliberately replaces simulator traffic/events with its shared probe
and failure schedule. It is not yet an arbitrary simulator-event replay engine.
Fixture preflight rejects unsupported constructions before boot, including
single-failure constructions, rather than skipping or weakening the test.

## Boundaries and identity profile

`spraypoint-topology::TopologyProvider` returns a source-neutral canonical graph
and local interface-name mapping. `StaticProvider` projects static/simulator
inputs; `holo_topology::Provider` decodes gNMI state. The original static daemon
path retains its existing IDs and behavior. Differential checks project the
independent static oracle through the canonical identity profile before comparing
the **entire deterministic routing input and forwarding state**.

The first learned profile is deliberately restricted:

- Level-2, point-to-point, IPv4, wide metric **10** throughout a simple graph.
- Router IDs 0–16383 encode as system ID `0000.0000.<router+1 in hex>`.
- Host prefixes are canonical `10/8` /24s, learned from IS-IS IPv4 reachability.
  Host IDs derive from the prefix, never arrival order. Local probes use `.1`;
  router gateways use `.2`. The VM fixture has one host prefix per router.
- Fabric ports have explicitly provisioned local /31 addresses. An established
  local adjacency must advertise the matching on-link peer address.
- Logical fabric interface/link IDs derive from router pairs. Parallel links,
  pseudonodes, narrow/unequal metrics, overload/unsupported flags, multi-topology,
  external prefixes and ambiguous host ownership are rejected with diagnostics.
- The canonical routing projection uses capacity=latency=1. It does not pretend
  that those are IS-IS-discovered traffic-engineering measurements. The raw LSDB
  is retained for diagnosis; weighted/multigraph routing is not implemented.
- Explicit fixed SprayPoint levels are required. A connected graph can still be
  an unsupported strict SprayPoint construction; that is an error, never SPF
  fallback.

Only reciprocal live LSP edges are accepted. Locally incident edges additionally
require a live local adjacency. Purged/expired LSPs are ignored, and advertisements
outside the local reachable component cannot retain stale remote destinations.
Different routers can legitimately produce different component views during
convergence. Equality is required **after** convergence, not continuously.

`ForwardingCatalog` separates backend encoding metadata from routing input.
It contains local ports, known host identities and local nexthop identities—not
a remote wiring graph. Metadata extends monotonically and is persisted before
FIB writes so actual state can be decoded after restart. Old metadata does not
create routes. Host-owner or physical-port peer rebinding requires explicit
reprovisioning and is rejected in this version. VPP uses prefix-derived stable
carrier IDs (host IDs below 65533), retaining its legacy carrier mapping in static
mode. Backend validation runs before persisting newly learned metadata.

## Holo management and route isolation

The provider checks `ietf-isis` and JSON-IETF capabilities and polls gNMI `Get`
with `STATE`, `JSON_IETF`, and path `ietf-routing:routing`. Holo 0.9 does not
implement Subscribe, so the live controller polls every 250 ms by default.
Connection and RPC deadlines are one second. The management endpoint must be
literal loopback HTTP with an explicit port; remote/TLS management is out of scope.

The harness configures Holo through its supported native gRPC Commit endpoint
because this Holo version does not implement gNMI Set subtree merging. Configuration
contains only local interfaces, local host prefixes and the router's own system
ID. The provider never performs configuration writes or parses CLI output.

In Holo mode `spraypointd` rejects both `input_file` and control-socket `Apply`.
The NixOS unit cannot access the fixture directory/store path. An independent
`spraypoint-fixture learned-reference PHYSICAL_INPUT LOCAL_CONFIG` process sees
the physical graph solely to compute the oracle. Its files are not fed to Holo or
the live controller.

Holo may calculate SPF and install main-table kernel routes. On Linux, all host
and fabric ingress stays bound to the reserved spray/pointing tables, including
guards for unlearned or failed ports. Missing owned routes cannot fall through to
Holo's main table. In the VPP case, Holo runs in a separate control namespace with
a forward-drop firewall; the root kernel does not forward and fabric NICs belong
to DPDK.

The opt-in `spraypoint_isis_plugin.so` connects each VPP fabric interface to one
control TAP. It carries only LLC `fe:fe:03` / NLPID `83` P2P IIH and L2 LSP,
CSNP and PSNP frames with valid common/header/PDU lengths. It does not punt IPv4,
IPv6 or ARP or import any Linux routes. Unpaired/malformed traffic drops; deletion
clears pair mappings before interface-index reuse. CLI setup is explicit:
`spraypoint isis pair <physical> <tap>`. Static VPP tests do not enable the plugin.

Provider errors or unsupported graphs withdraw all remote entries/groups while
retaining local delivery and ingress guards. The controller retries without a
router restart. Startup first reconciles local-only state; it never reuses a
persisted last-good graph. Negative tests freeze Holo to prove withdrawal, and
freeze `spraypointd` then remove an authoritative remote route to prove that Holo
does not secretly provide connectivity. Resuming either process automatically
recovers the original state.

## Evidence and debugging

At each checkpoint every surviving router must agree with the independent graph
oracle (structure and digest), normalized routing input, and complete forwarding
state, across three consecutive observations. Reconciliation must then perform
zero writes. Existing packet observers validate real UDP paths hop by hop,
permitted next-hop choices, loop freedom after convergence, all-pairs delivery,
negative probes for physical partitions and first-hop diversity. Linux and VPP
need not choose the same flow hashes or encode their FIBs identically.

Status exposes adjacency state/digest, LSDB digest, graph/digest, strategy and
parameters, seed, routing/dataplane generations, calculation/reconciliation
durations and process-relative monotonic observation times. Timers/raw lifetime
bytes do not perturb the LSDB digest. Sequence changes remain observable.
`events.json` records harness injection and successful connectivity checkpoints;
per-checkpoint timelines preserve successive per-router views, including
transient disagreement. These are **poll observations**, not exact wire-level
failure-detection timestamps. Do not subtract different processes' relative clocks
or treat checkpoint completion as the first recovered packet.

Nix output artifacts include the physical scenario/checkpoint input, expected
graphs, raw local Holo responses, decoder/provider errors, structural graph diffs,
reference/observed FIBs, probe results, metrics, generations, events, timelines and
journals. Packet captures are retained on failed probe checks. Linux output is
under `results/spraypoint-results`; multi-VM output uses `spraypoint-results` plus
per-VM artifacts.

Replay a captured modeled response without Linux/Holo/network access:

```sh
nix develop -c cargo run -p holo-topology -- replay local.json state.json
```

This deterministically replays topology decoding. Re-running the original
scenario reproduces test conditions, not the exact timing of distributed IS-IS.
Delayed/reordered per-router knowledge simulation and exact transient packet
timing remain future experiments, as do broader IS-IS profiles and physical NIC
throughput tests.

Focused checks include parser/property tests, a real Holo 0.9 captured response,
backend metadata/restart tests, the standalone IS-IS frame validator, and Python
observer tests. Large randomized routing correctness remains in the existing
core/simulator property suites rather than being duplicated in VMs.

# Linux backend and parameterized VM proof

The Linux adapter interprets the same `ForwardingState` as the simulator. It does
not calculate an alternative routing algorithm or forward packets in userspace.
This remains an IPv4 research backend, not a general-purpose routing service.

## Run the tests

```sh
nix build .#checks.x86_64-linux.vm-backend-smoke -L
nix build .#checks.x86_64-linux.vm-cube-8 -L
```

The smoke check covers baseline packets, both strategies, ownership, drift,
rejected updates, restart, and every initial reconciliation-operation prefix.
The full check additionally covers every single link and router failure, with
restoration and renewed all-pairs testing after each. For the cube this is 82
checkpoints across SprayPoint and SPF/ECMP. No supported failure case is sampled.

Both checks require KVM through the ordinary NixOS test framework. The test runs
one VM with one router namespace and one host namespace per router. It does not
modify the build host's interfaces, routes, or sysctls.

Larger fabrics use the same factory, for example from the repository root:

```sh
nix build --impure --expr '
  (builtins.getFlake (toString ./.)).lib.mkSpraypointVmTest {
    system = "x86_64-linux";
    topology = "regular";
    routers = 16;
    degree = 4;
    seed = 1;
    p = 1;
    h = 1;
    levels = 1;
    flowsPerPair = 256;
    memorySize = 4096;
    cores = 4;
    diskSize = 8192;
    timeout = 7200;
  }' -L
```

`levels = null` selects the existing automatic level rule. Degree, p, h, and seed
are not retuned after failure. `scenario = ./my-scenario.json` instead imports
topology, hosts, strategy, and seed from a source scenario; it cannot be combined
with generator arguments. The VM fixture replaces source traffic/events with its
declared all-pairs probe matrix and exhaustive failure/restoration experiments.

The default fixture is cube/8/3/72555 with p=h=levels=1, 256 flows per pair,
4 GiB RAM, four vCPUs, 8 GiB disk and a one-hour timeout. Larger full tests remain
opt-in. `flowsPerPair` controls probe diversity, not pair/failure sampling. Every
reachable ordered pair must exercise every exposed first hop; insufficient probe
diversity fails with advice to increase that parameter. Unreachable destinations
receive one negative probe per live source, and failed source attachments do not
originate packets. The independent verifier checks every installed nexthop.

Preflight calculates the baseline and every single failure for both strategies
before boot. An Unsupported construction fails with its input and component ID;
there is no automatic seed search, fallback, or skipped topology. Runtime grows
with all-pairs traffic multiplied by all failure/restoration checkpoints. A large
fixture is not a cheap substitute for the simulator's paper-scale measurements.

Fixture limits are explicit: one host prefix per router, initially operational
wiring, host prefixes of length <=30, no overlap with 198.18.0.0/15, at most
65,536 fabric links, and the simulator generator's 1,000,000-flow limit. Tests
exercise layout generation up to 1,000 routers independently of the packet test.
These layout tests are not evidence of successful routing at those sizes.

## Ownership and forwarding

Each namespace has one daemon and these reserved resources:

| Resource | Reservation |
| --- | --- |
| Spray / Pointing tables | 10000 / 10001 |
| Ingress rule priorities | 10000–19999 |
| Route/rule/nexthop protocol | 242 |
| Singleton nexthops | 0x40000000 + topology interface ID |
| Shared groups | 0x80000000 + logical group ID |

IDs must be below 0x40000000 before applying their offsets. The backend supports
unit-weight groups. It refuses foreign objects in its reserved ranges and leaves
main/local tables and unrelated resources alone. Use dedicated router namespaces;
the backend does not arbitrate arbitrary third-party policy-routing rules.

Ingress-interface rules select Spray for host interfaces and Pointing for fabric
interfaces. The two tables have unreachable defaults to prevent fallback into
unmanaged routes. Delivery uses a direct host-prefix route. Shared classic ECMP
groups reference singleton IPv4 gateway/interface nexthops; resilient groups and
actual VRF devices are not implemented.

The harness creates interfaces and addresses, enables forwarding, disables reverse
path filtering and redirects, and selects Layer-4 ECMP with explicit nonzero seeds.
The daemon does not discover topology from link notifications or ARP. Normal Linux
ARP remains part of the kernel dataplane, outside the simulator model.

## Control and recovery

`spraypointd --config FILE` accepts a configuration containing `input_file`,
`bindings`, `socket`, and `state_file`. Routing input contains version 1, seed,
strategy, topology, and hosts. Bindings map local topology interface IDs to Linux
interface names and fabric peer gateway addresses. The VM's generated manifest
and configuration files provide complete examples.

```sh
spraypointctl --socket /run/spraypoint-r0/control.sock apply input.json
spraypointctl --socket /run/spraypoint-r0/control.sock reconcile
spraypointctl --socket /run/spraypoint-r0/control.sock status
spraypointctl --socket /run/spraypoint-r0/control.sock dump
```

Requests are serialized over a mode-0600 Unix socket. Valid updates may change
operational flags, seed, and routing strategy/parameters, but not wiring or host
placement. Calculation and binding validation precede mutation. Unsupported input
does not replace accepted intent or rewrite forwarding. Status retains the latest
error separately from the accepted-input and desired/observed-FIB digests.

Accepted intent is atomically persisted before kernel application. A netlink error
can leave partial state; explicit reconciliation or restart re-reads and repairs
the kernel. No network-wide atomicity, transient loop freedom, or lossless failover
is claimed. Restart uses persisted intent only when its wiring matches configured
bindings. Kernel observations are never replaced by a persistent shadow FIB.

The NixOS module exposes `services.spraypoint.package` and `.instances`, each with
`configFile`, optional `networkNamespacePath`, and `autoStart`. Provision namespace
wiring before starting the instance. The VM does this explicitly from its fixture.

## Evidence

For every checkpoint the harness records routing input, expected and kernel-read
FIBs, raw kernel dumps, control replies, UDP outcomes, and path metrics. Packet
identity and TTL reconstruct paths without synchronized timestamps. Captured paths
must obey the installed entry and ingress context at each hop. Linux's hash is not
required to select the simulator's exact per-flow path.

Path metrics include diversity, hop counts, directed link loads, and maximum
utilization under unit demand per delivered flow. Capacities are analytical inputs,
not veth rate limits; retries are excluded from this equal-flow calculation.

Positive flows use bounded UDP retries; attempt IDs distinguish retransmissions.
The receiver reports the incoming TTL so capture completion is checked before
stopping observers. Capture drops fail validation rather than hiding missing hops.
Successfully
validated packet captures are discarded to bound artifact size; failing captures,
probe logs, and the journal are preserved in the test's results directory. Negative
unit tests ensure the observer rejects loops, invalid nexthops, and capture gaps.
These are correctness experiments, not queue, latency, or throughput benchmarks.

Validation on 2026-09-06 (x86_64-linux with KVM): all flake checks passed,
including the full 82-checkpoint cube run, 37 Rust tests, and four observer tests.
The 16-router degree-4 seed-1 profile also passed the smoke check (both strategies,
61,440 delivered flows each) and exhaustive calculation preflight. Its full VM
failure sweep has not been run. Eight-router recovery exercises 27 prefixes of
the initial kernel install plan, including the empty and complete plan.

After the default VM build, inspect `result/results/spraypoint-results/` for
`success.json`, per-checkpoint metrics, kernel dumps, and recovery evidence.

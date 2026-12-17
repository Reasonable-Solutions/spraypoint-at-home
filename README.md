# spraypoint-at-home

A Rust research prototype of AWS SprayPoint routing, starting with a deterministic
flow simulator. The calculator produces portable forwarding state; the simulator
only interprets that state. A Linux/netlink backend and parameterized NixOS VM
proof exercise the same forwarding state with real packets.

## Run

All tooling is pinned by `flake.lock` and `Cargo.lock`.

```sh
nix run . -- run scenarios/cube.json --output /tmp/cube-result.json
nix run . -- compare scenarios/cube.json --output /tmp/cube-comparison.json
nix run . -- replay scenarios/cube.json --output /tmp/cube-replay.json
```

The CLI prints a result digest to stderr; stdout (or `--output`) is canonical JSON.
Exit status is 0 for a completed run without calculation errors, 1 when the run
records a calculation error, and 2 for invalid input, I/O errors, or a replay
digest mismatch. Expected transient drops are observations, not CLI errors.

```sh
# Full milestone: 256 independent flow IDs for each ordered host pair.
nix run . -- cube --seed 72555 --flows-per-pair 256 --output /tmp/cube-full.json
nix run . -- run /tmp/cube-full.json --output /tmp/cube-full-result.json

# Paper-reference topology and routing parameters. The generator keeps a fixed seed.
nix run . -- generate --seed 42 --routers 1000 --degree 64 --p 4 --h 2 --traffic permutation --flows-per-pair 16 --output /tmp/paper.json
nix run . -- run /tmp/paper.json --output /tmp/paper-result.json

# Experimental sparse profile with explicit levels for p=1.
nix run . -- generate --seed 42 --routers 100 --degree 4 --p 1 --h 2 --levels 1 --output /tmp/sparse.json
```

Large all-pairs scenarios produce large JSON results. The benchmark harness uses
O(n) permutation and hub traffic at 1,000 routers to measure routing and simulation
without expanding traffic to a million flows.
`generate --traffic` also accepts `all-pairs` (default), `hub`, and `clique`.

## Validate

The [small-network research harness](docs/small-networks.md) adds named and seeded
graph families, nauty/Traces graph6/sparse6 tooling, exact graph scores, and a
resumable non-isomorphic n=2–8 census. Its explicitly opt-in bounded construction
policy does not change the simulator or physical backends' strict default.

```sh
nix run .#experiments -- generate --census 8 --sparse6
nix run .#experiments -- plan target/small-v1 --max-n 8
nix run .#experiments -- run --campaign target/small-v1
```

```sh
nix develop -c cargo test --workspace
nix develop -c cargo test -p spraypoint-sim --test properties --release -- --nocapture
nix develop -c cargo bench -p spraypoint-sim --bench scale
nix develop -c cargo bench -p spraypoint-sim --bench phases
nix flake check
```

The Linux checks include a KVM-backed, eight-router namespace fabric with
exhaustive single-link/router failures and restoration. See the
[Linux backend and larger VM profiles](docs/linux.md) for commands, ownership,
control interfaces, test coverage, and explicit scale limits.

The experimental [VPP/DPDK backend](docs/vpp.md) uses DPDK-owned virtio NICs in
one VM per router, with a two-router gate, eight-router failure suite, reusable
larger-fabric factory, and optional Linux/VPP performance comparison.

The [Holo IS-IS integration](docs/holo.md) adds independently learned topology
and host prefixes to both backends, without replacing static tests. Its VM suites
cover distributed convergence, link/router restoration, fail-closed provider
loss, and observed Linux/VPP forwarding equivalence.

`scale` measures complete runs, including calculation, and reports rejected
SprayPoint constructions explicitly. `phases` isolates calculation, verification,
canonical serialization, hashing, tracing with cold/warm prefix indices, and
reconciliation on an accepted 1,000-router fixture. Timings are exploratory;
neither harness establishes statistical confidence or performance thresholds.
See [performance measurements](docs/performance.md) for the first optimization results.
See the [128-router parameter sweep](docs/sweeps/README.md) for construction
reliability, load/path tradeoffs, elephant-flow sensitivity, and transient update loops.
See [flowlet, FlowCut, and MPTCP VM experiments](docs/flowlets.md) and
[literature and related work](docs/literature.md) for the host-side `tc` eBPF
dataplane experiments and references.

Tests cover every single cube link/router failure, restoration, stale FIB drops,
all-choice pointing termination, reconciliation retries after partial application,
100 identical in-process runs, and 100 identical separate-process replays. The
high-flow cube test verifies that each host pair exercises all three spray neighbors.

The property suite never filters inputs according to the calculator's verdict.
It reports supported and unsupported counts, checks SPF on every input, and fails
on an invalid forwarding graph. A failing property is shrunk with an iteration
budget and writes its complete scenario to `target/spraypoint-failures/`; the same
JSON is printed in test output for sandboxed CI. Pass that file to `replay`.
Generated coverage includes six graph families, varied routing parameters and host
attachments, stale views, interleaved failures and traffic, per-router reconciliation,
interrupted operation recovery, copy-on-write isolation, and complete JSON round trips.
See [property testing](docs/testing.md) for bounds, extra seeds, and remaining gaps.

The cube seed is deliberately a compatible demonstration fixture. It does **not**
establish support for every small graph or seed. Some connected graphs cannot
complete the strict construction; those are returned as typed `Unsupported`
results. No automatic SPF fallback is used. See [algorithm decisions](docs/algorithm.md)
and [scenario semantics](docs/scenarios.md).

## Layout

- `chernoff-mm`: standalone zero-dependency Rust solver for self-tilting
  `Chernoff-MM` oblivious randomized dispatch over bipartite pools and multi-hop DAGs
  (with LLM-inference breakout notes in `crates/chernoff-mm/README.md`).
- `spraypoint-graph`: standalone graphs, generators, nauty adapters/codecs, exact
  structural scores, witnesses and failure scoring.
- `spraypoint-experiments`: bounded-policy research cases, permitted/sample path
  metrics, SPF baselines, staged census, checkpoints and replay.
- `spraypoint-core`: topology validation, SprayPoint/SPF/WCMP/`ChernoffReweight`
  calculation, portable FIB, reverse-Kahn graph verifier, deterministic
  hashing/serialization, and hitless `oFIB` staged wave reconciliation.
- `spraypoint-sim`: virtual event runner, flow tracing, accounting, graph generator,
  comparison and replay CLI.
- `spraypoint-linux`: netlink FIB installation, kernel read-back, and reconciliation.
- `spraypoint-vpp`: VPP C VAPI adapter, actual FIB read-back, and reconciliation.
- `spraypoint-topology`: source-neutral canonical graph and topology providers.
- `holo-topology`: modeled Holo gNMI state decoding, local client and replay CLI.
- `spraypointd`: daemon, Unix-socket control client, and VM fixture tools.
- `lean`: Lean 4.35.0 + Mathlib4 formalization of 1-bit `Spray -> Pointing` safety,
  reverse-Kahn `oFIB` wave loop-freedom, topological WCMP recovery, and real-analytic
  `Chernoff-MM` variational subsumption (zero `sorry`).
- `haskell`: `-XSafe` Haskell GADT safety kernel, `planHitlessWaves`, and five-axis
  combinator library (`checks.x86_64-linux.haskell-alacarte`).
- `blog`: seventeen-part mdBook engineering log (`.#blog`).
- `paper`: Paper A 6-page ACM HotNets submission (`.#paper-hotnets`, `.#paper-preprint`),
  Paper B full-length conference manuscript on self-tilting `Chernoff-MM`
  (`.#paper-b-anon`, `.#paper-b`), and two companion preliminaries papers
  (`.#paper-routing-primer`, `.#paper-chernoff-primer`), built hermetically via TeX Live.
- `nix/tests`: parameterized real-kernel fabric and independent packet observer.
- `scenarios`: versioned, reproducible examples and golden digests.

This project is outside Nits Work tracking. This milestone has no deployment target.

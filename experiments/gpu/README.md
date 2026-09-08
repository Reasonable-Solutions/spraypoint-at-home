# Isolated GPU realization feasibility probe

This is a separate Cargo workspace on purpose. The ongoing regime campaign
freezes every `crates/**/*.rs`, the root manifests/lockfiles, and its analysis
modules. None are changed here, and builds go to `target/gpu-probe`, never over
the running campaign's calculator. This prototype is **not** enabled in that run.

Update: the [flat CPU execution amendment](../flat-cpu/README.md) now uses the
shared flat interpreter in the campaign, built with `--no-default-features`.
The GPU backend remains excluded from campaign execution; historical benchmark
binaries and receipts are retained separately.

See [PAUSED-RESULTS.md](PAUSED-RESULTS.md) for the improved comparison with the
campaign stopped: flat CPU leads on smaller cases, while n=256 SprayPoint is a
near-tie. [RESULTS.md](RESULTS.md) preserves the earlier contended timings,
hardware verification and initial failed layout.

The [512-router follow-up](512-RESULTS.md) finds GPU about 2.3x faster than flat
CPU on its SprayPoint fixture; flat CPU still wins on its ECMP fixture.

The [1,024-router follow-up](1024-RESULTS.md) finds GPU about 2.0x faster for
SprayPoint, winning all 22 repetitions. ECMP still slightly favors flat CPU;
unrelated machine activity makes cross-size scaling comparisons uncertain.

## Boundary and exactness

The existing Rust calculator produces the forwarding state. A compiler resolves
the existing FIB's longest-prefix matches into dense arrays indexed by destination,
router and ingress context. It preserves nexthop order, weights, physical edge
identities and next-ingress contexts; it does not choose new paths.

Three interpreters are checked against the existing realization API:

- Existing `FlowTracer`, with cached prefix indices.
- Flat-array CPU interpreter, using the repository's unchanged hash functions.
- OpenCL C integer-only GPU interpreter, with equivalent hash/sampler functions.

The default GPU layout assigns one `(realization, flow)` to each work item and
writes step-major edge-index paths. The host reduces these paths into exact load
vectors; that reduction is included in GPU timings. The maximum path allocation
comes from a longest-path traversal of the declarative FIB, rejecting cycles.
Dispatches are limited to 8,192 flows/lanes and at most 1 GiB of path storage per
batch. Buffers remain resident across dispatches within that batch, with one
upload and readback per measured evaluation (not per dispatch). Oversized batches
are rejected explicitly and need smaller sampling requests.
The flat CPU implementation is an important competing baseline, not merely a
correctness helper.

The first, sequential-per-realization layout remains as `gpu_sequential` for
small diagnostic tests only. It was dramatically slower and its n=256 SprayPoint
benchmark triggered an i915 GPU-context hang/reset (`CL_OUT_OF_RESOURCES` at
readback). **Do not run that layout on large cases.** The revised layout avoids
the long per-work-item flow loop and bounds dispatch size. The initial failure
is retained in the benchmark evidence, not counted as a successful case.

Load accounting uses checked u128 on CPU and two checked u64 limbs on GPU.
Flow hashes retain the original wrapping integer mix. Independent choices retain
the original BLAKE3 domain, little-endian fields, rejection sampling, and seed
semantics. There are no approximate floating-point accumulations. Full sample
records, exact load-vector digests, delivery and hop work must agree.

The GPU bounds each traversal by the maximum path length compiled from the FIB.
A path that exceeds the bound produces an explicit loop/bound error. Drops and overflow are
also errors, not silently retried flows. This does not reproduce the reference
tracer's detailed loop cycle/path diagnostic; successful sample records are exact.

Scope: supported realization-v1 requests with materialized, intact graphs. A
post-failure surviving graph is supported; live failure events, invalid/stale
FIBs, and disconnected requests are not an accelerator interface. Legitimate
weight overrides use the existing override validator. Graphs remain simple
because the existing graph library rejects parallel edges.

## Pinned tools, without a system rebuild

The runner imports **the root flake's locked nixpkgs** into a separate Nix shell.
It supplies Intel compute-runtime, the OpenCL ICD loader, and Rust tooling.
`OCL_ICD_VENDORS` selects only that pinned Intel ICD. No global installation or
NixOS configuration change is needed. The GPU device must be accessible via
`/dev/dri/renderD*`. The host binding refuses zero or multiple GPUs in the selected
ICD and never silently falls back to a CPU OpenCL implementation.

```sh
bash experiments/gpu/run.sh clinfo -l
bash experiments/gpu/run.sh cargo build --release --locked --manifest-path experiments/gpu/Cargo.toml
bash experiments/gpu/run.sh target/gpu-probe/release/spraypoint-gpu-probe device

bash experiments/gpu/run.sh cargo test --locked --manifest-path experiments/gpu/Cargo.toml
bash experiments/gpu/run.sh cargo test --locked --manifest-path experiments/gpu/Cargo.toml -- --ignored --test-threads=1
```

GPU tests are ignored in ordinary `cargo test` because they require real hardware;
the second command explicitly runs them and fails when no GPU is available.
Build concurrency is capped at two to coexist with the campaign.

## Benchmark and archived-job replay

```sh
bash experiments/gpu/run.sh target/gpu-probe/release/spraypoint-gpu-probe bench target/gpu-bench-v1
bash experiments/gpu/run.sh target/gpu-probe/release/spraypoint-gpu-probe verify REQUEST.json 3
bash experiments/gpu/run.sh target/gpu-probe/release/spraypoint-gpu-probe samples REQUEST.json

bash experiments/gpu/run.sh python experiments/gpu/archive.py \
  target/regime-v1 JOB_SHA256 target/gpu-archive-replay-v1
```

Output directories must be new. The fixed benchmark uses 8/16/64/256 routers,
degree 3 at n=8 and degree 6 otherwise, SPF-ECMP and SprayPoint, four flows per
permutation pair, and 128 draws for each sampling mode. Requests and observations
are saved independently of the regime dataset. Failures are surfaced, not silently
replaced with a more favorable fixture.

`archive.py` reads one completed job without modifying it, replays all archived
workloads on GPU, and compares **against the archived measurements**, not only
against today's CPU build. It checks exact load-vector hashes, rational peak
utilization, seeds/modes, delivery and hop work. Replay outputs live separately.

Timing reports distinguish cold execution from repeated execution and include
GPU buffer allocation/upload, dispatch, blocking readback and CPU reduction. Per-backend timing
excludes verification. CPU comparisons are single-threaded. Three repetitions
are only a feasibility measurement, not a stable performance claim. CPU/GPU
share laptop power/memory resources, and the background campaign introduces
uncontrolled contention. These ratios must not be presented as campaign speedups.

Preparation currently runs the full existing realization API to create an
independent reference, then compiles flat arrays. Consequently this verification
tool itself is not a production acceleration path. Routing construction,
expected edge moments, serialization, checkpoint scheduling and cache waits all
remain outside the accelerated kernel. A measured kernel win is necessary but
not sufficient to justify integration.

The next gate is representative end-to-end profiling and batch-layout tuning,
followed by exact differential validation before any separately versioned
campaign/backend integration. Do not change the current campaign's freeze guard.

Algorithm/API references:

- [BLAKE3 specification](https://github.com/BLAKE3-team/BLAKE3-specs/blob/master/blake3.pdf)
- [Khronos OpenCL reference](https://registry.khronos.org/OpenCL/specs/unified/refpages/man/html/)
- [Intel compute-runtime](https://github.com/intel/compute-runtime)

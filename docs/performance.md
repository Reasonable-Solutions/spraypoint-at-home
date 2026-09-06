# Performance baseline and first optimizations

Measured locally on 2026-09-06 using the pinned Nix development environment,
optimized Rust builds, and an Intel Core Ultra 7 255H. The baseline is the initial
implementation, JJ change `mqzpypox` (revision `ffee2309`); the optimized change is
`rkyomyyy`, described as `make it faster`.

These are individual exploratory measurements on a shared machine. They show the
size and direction of the gains, not statistical confidence or CI thresholds.

## Large accepted fixture

1,000 routers, degree 64, seed 42, p=4, h=2:

| Measurement | Before | After |
| --- | ---: | ---: |
| Calculate and verify (`scale`) | 11.86 s | 4.10 s |
| Complete two-event run, 31,984 flows (`scale`) | 22.28 s | 5.25 s |
| Independent verifier, isolated | 3.72 s | 0.93 s |
| Forwarding digest, isolated | 1.56 s | 0.29 s |
| Fabric-wide canonical FIB size | 295,333,146 bytes | 295,333,146 bytes |

The `phases` benchmark additionally compares the retained linear interpreter with
indexed tracing on the same 16,000 permutation flows. It asserts identical complete
flow results: linear 0.912 s, indexed including index construction 0.160 s, and
indexed with existing indices 0.054 s. Unchanged reconciliation takes 0.180 s for
the whole fabric and 0.000291 s for one router.

The scale harness includes calculation in simulation time, but excludes final
result hashing and CLI output. Rejected SprayPoint fixtures measure failed
construction and must not be treated as successful routing performance results.

## Complete CLI execution

Separate original and optimized executables ran each input sequentially, writing
canonical output to `/dev/null`. These measurements include result hashing and
serialization. Peak resident memory was collected with `wait4`.

| Input | Before | After | Peak RSS before / after |
| --- | ---: | ---: | ---: |
| Cube, 16 flow IDs per pair, failure/restoration sequence | 0.038 s | 0.016 s | 17 / 17 MiB |
| 100 routers, degree 6, one reconcile per router then all, no traffic | 2.970 s | 0.212 s | 29 / 17 MiB |
| 1,000 routers, degree 64, 16,000 permutation flows | 24.944 s | 7.522 s | 1,892 / 696 MiB |

Complete result digests matched before and after on all three inputs. The large
input's result digest is
`537ec34e5471d1adc3008ad39483bd2a237277efd2b53801d535c2c3878ffdfe`.

## Changes

- Buffer canonical writes into the hasher and stream CLI output, retaining the
  exact schema-v1 representation and newline.
- Cache the forwarding digest until installed state changes and reuse successful
  calculations while the supplied topology remains unchanged.
- Use borrowed longest-prefix indices for flow batches, including partial or
  stale FIBs. Preserve the one-off linear lookup as a reference.
- Reuse dense BFS scratch space in calculation and verification, index ingress
  bindings in one pass, and calculate ranking keys once per selection.
- Diff individual routers without cloning the fabric, and reuse the last
  observation for the final result instead of tracing it again.

The independent forwarding verifier remains enabled. FIBs and timeline results
still have their existing size and ownership model; binary archives and changes
to that representation are deferred.

## Verification

All 30 tests pass, including the original golden digest, 100 separate-process
replays, property checks, and new equivalence tests for indexed lookups, dense
BFS, cached reconciliation, canonical streaming, and failure reporting.
`nix flake check` passes all native x86_64-linux checks; other architectures were
not built. Both `scale` and `phases` release benchmarks complete successfully.

Reproduce with:

```sh
nix develop -c cargo bench -p spraypoint-sim --bench scale --bench phases
nix flake check
```

## Second pass: dense construction and persistent observation caches

JJ change `uumxmllv`, based on `rkyomyyy` revision `b74040be`, keeps distances,
waypoint membership, and verifier reverse edges in dense arrays. Connected
components are computed once per graph, selection partitions the best candidates,
and each destination's parent groups are moved into the portable FIB immediately.
This removes the all-destination parent-map intermediate without changing the FIB
schema or the independent verification rules.

The simulator retains its graph, host map, connected components, link-load index,
and prefix-to-route-key indices across observations. Prefix caches are invalidated
by membership/prefix changes or router removal; actions and groups are read from
the current FIB. Events with unchanged physical state, installed state, and active
traffic reuse the observation but still produce a complete snapshot.

The same exploratory release harness, same machine and large accepted fixture:

| Measurement | First pass | Second pass |
| --- | ---: | ---: |
| Calculate and verify (`scale`) | 4.10 s | 1.04 s |
| Two-event run, 31,984 flows (`scale`) | 5.25 s | 2.22 s |
| Independent verifier (`phases`) | 0.93 s | 0.43 s |
| Canonical fabric-wide FIB | 295,333,146 bytes | 295,333,146 bytes |

Separate before/after CLI executables were also measured in three sequential
pairs, including result hashing and JSON output to `/dev/null`. The following are
medians, not confidence intervals. Other work on the machine can affect timings.

| Input | First pass | Second pass |
| --- | ---: | ---: |
| 1,000 routers, degree 64, 16,000 permutation flows | 7.870 s | 4.468 s |
| 100 routers, degree 6, 200 flows, 66 steady-state events | 0.155 s | 0.083 s |
| Same small fabric, 66 events alternately starting/stopping four flows | 0.154 s | 0.101 s |

Large-input median peak RSS increased slightly from 697 MiB to 715 MiB. Calculator
intermediates are smaller, but the run now retains additional caches. The overall
result and FIB ownership model is unchanged; this pass primarily improves CPU
time. Small-case RSS is omitted because the comparison harness's pre-exec memory
footprint obscures those measurements.

All 120 differential scenarios matched exit status, result digest, and SHA-256 of
the complete canonical JSON output. The corpus covered 4–100 routers, four seeds,
SPF and several SprayPoint parameter sets, sparse IDs, multiple active/inactive
host attachments per router, partitions, stale views, topology updates, router and
interface failures, partial reconciliation, and repeated traffic/state events.
All three timed inputs also retained identical result digests across revisions.

All 34 Rust tests and all native x86_64-linux Nix checks pass. Added checks cover
partial selection with hash ties, shared destination groups, sparse IDs, persistent
prefix-index equivalence, and warm-versus-fresh observation caches after mutations.

## Third pass: retained allocations and an rkyv experiment

JJ change `tktpuyrk` builds on `uumxmllv` (`625ad005`). Work remained in the
isolated `perf2` workspace, separate from the Linux backend / NixOS VM change.
Measurements below were taken on 2026-09-06 using the pinned Nix Rust toolchain.

Router FIBs now use `Shared<RouterFib>` with Arc-backed copy-on-write semantics.
Nexthop groups use `SharedSlice<Nexthop>`: one allocation with no spare vector
capacity or separately allocated vector header. Calculation reuses its parent
vectors and copies their contents into these slices; hosts attached to the same
destination share the resulting groups. Reconciliation operation logs retain the
same group storage, and the simulator installs shared, independently validated
desired router values. Unchanged snapshots and final observation fields also
share storage. The verifier reuses one duplicate-detection buffer, and prefix
indices store sorted arrays instead of allocating B-tree nodes per table.

JSON representation, operation ordering, failure reporting and v1 digests are
unchanged. Public Rust construction does change: use `.into()` when inserting a
new `RouterFib`, nexthop vector, or observation into a shared field. Ordinary
reads, iteration and indexed edits work through dereferencing; mutation detaches
shared storage. A nexthop group is a fixed-length slice, so changing its length
requires replacing the group. Backends still support operation-by-operation
application and recovery; the simulator's complete-event installation shortcut
does not model backend failures or make network-wide atomicity claims.

### Allocation measurements

The `allocations` benchmark wraps `System` with counters. Calls include allocation
and reallocation; requested bytes count each complete requested size, including
reallocations. Peak and retained bytes are incremental live requested bytes above
the phase's starting heap. They include spare capacities but exclude allocator
metadata, stack memory and untouched/resident-page distinctions. Counter overhead
makes this benchmark unsuitable for timing comparisons.

The identical counter harness was run on the previous source snapshot and this
change. The large case has 1,000 routers, degree 64, seed 42, p=4, h=2, and 16,000
permutation flows. The event case has 100 routers, degree 6, 1,600 flows and 66
events, including 64 unchanged observations.

| Phase | Allocation calls before → after | Peak live MiB before → after | Retained MiB before → after |
|---|---:|---:|---:|
| Calculate and verify, 1,000 routers | 2,657,669 → 1,651,674 | 242.5 → 212.2 | 234.0 → 203.7 |
| Full simulation, 1,000 routers | 5,654,536 → 1,806,543 | 682.5 → 406.5 | 634.0 → 370.4 |
| 66 steady events, 1,600 flows | 170,047 → 28,595 | 24.5 → 4.2 | 23.8 → 3.7 |

The large simulation makes 68% fewer allocation calls and retains 42% less heap.
Raw measurements: [before](performance-allocations-before.csv) and
[after](performance-allocations-after.csv).

### Uninstrumented CLI comparison

Three alternating before/after pairs, each including simulation, result hashing
and streaming complete JSON to `/dev/null`, produced these medians:

| Scenario | Previous | This change |
|---|---:|---:|
| 1,000 routers, 16,000 permutation flows | 4.490 s | 4.147 s |
| Same case, peak RSS | 714.9 MiB | 396.5 MiB |
| 100 routers, 200 flows, 66 steady events | 76.1 ms | 51.2 ms |
| 100 routers, 200 flows, 66 alternating traffic events | 104.8 ms | 86.9 ms |

The primary improvement is memory. These are exploratory measurements on a shared
machine, with visibly variable timings and no statistical confidence claim. Small
case RSS remains omitted because the Python harness's pre-exec footprint dominates
`wait4`. The event CLI cases use 200 flows; the allocation benchmark uses 1,600.
All 120 differential scenarios matched exit status, stderr digest and SHA-256 of
the entire canonical output, including sparse IDs, failed attachments, partitions,
stale views, partial reconciliation and failed calculations. The large-case result
digest remains `537ec34e5471d1adc3008ad39483bd2a237277efd2b53801d535c2c3878ffdfe`.
Raw paired measurements: [CLI samples](performance-cli.csv).

### rkyv 0.8.18

The optional `rkyv-bench` feature derives archive support for the actual FIB types,
including shared storage. It adds no CLI archive format or loader. The benchmark
uses fresh output buffers, checks complete deserialized FIB equality, and compares
100,000 deterministic exact route-key queries with checksum assertions over
prefixes, actions and selected groups. Queries are not longest-prefix searches or
complete flow traces. All input/output buffers are in memory; disk I/O, mmap setup,
page faults and the complete simulator result schema are outside this experiment.

Medians of three samples after one warmup, with destruction and correctness checks
outside the timed sections:

| Phase | 100 routers, degree 6 | 1,000 routers, degree 64 |
|---|---:|---:|
| Canonical JSON encode into Vec | 1.951 ms | 429.949 ms |
| rkyv encode into AlignedVec | 0.536 ms | 148.388 ms |
| JSON decode into owned FIB | 6.188 ms | 753.771 ms |
| rkyv validate and access archive | 0.469 ms | 73.006 ms |
| rkyv rebuild owned FIB after validation | 1.283 ms | 249.913 ms |
| Native FIB, 100k route-key queries | 6.297 ms | 72.875 ms |
| Archived FIB, same queries | 5.692 ms | 66.259 ms |
| Existing bounded JSON stream to sink | 1.831 ms | 295.755 ms |

| Encoded size | 100 routers | 1,000 routers |
|---|---:|---:|
| Canonical JSON, including newline | 2,564,999 bytes | 295,333,146 bytes |
| rkyv archive | 1,074,524 bytes | 114,090,412 bytes |

On the large FIB, the archive is 61% smaller, encoding is about 2.9× faster than
building JSON bytes, and validated archive access is about 10× faster than JSON
decoding. Rebuilding owned values requires both validation and deserialization;
their median times sum to approximately 323 ms. Query timing ranges overlap, so
the experiment does not establish a routing throughput gain. Raw timings, including
the warmup and sample variation: [rkyv samples](performance-rkyv.csv).

Zero-copy access still has temporary allocation costs. The separately instrumented
large-FIB validation made 20 allocation/reallocation calls, peaked at 128,974,880
extra requested bytes, and retained none. Encoding peaked at 212,863,008 extra
bytes, including an output buffer with capacity 134,217,728 bytes; the encoded data
itself occupies 114,090,412 bytes. JSON encoding into a growing Vec retained
536,870,912 bytes of capacity, whereas the existing streaming writer uses bounded
buffering. See [archive allocation counters](performance-rkyv-allocations.csv).

The evidence supports a future versioned archive for immutable compiled FIBs that
consumers can query directly. Keep canonical JSON digests as the v1 identity:
archive bytes also encode sharing layout and depend on archive schema/format
choices. Full native deserialization gives up much of the access benefit.
The [rkyv access API](https://docs.rs/rkyv/0.8.18/rkyv/fn.access.html) validates before
returning a reference, and its [shared-pointer semantics](https://rkyv.org/shared-pointers.html)
preserve sharing within the archive.

### Reproduction and validation

```sh
nix develop -c cargo bench -p spraypoint-sim --bench allocations
nix develop -c cargo bench -p spraypoint-sim --features rkyv-bench --bench allocations
nix develop -c cargo bench -p spraypoint-sim --features rkyv-bench --bench archive
nix flake check
```

Native x86_64-linux Nix checks passed: 37 tests including archive validation and
round trips, mutation isolation, existing recovery/property/golden tests, plus
Clippy with all targets/features, benchmark compilation with all features, docs,
formatters, audit, deny, Hakari and the default package. Other architectures and
the separate agent's NixOS VM work were not exercised by this change. rkyv is
disabled in the default package. Hakari owns its generated manifest's formatting;
Taplo excludes that file to avoid conflicting rewrites.

A separate round-trip probe exposed an existing JSON deserialization issue for a
complete `SimulationResult`: numeric ingress-map keys inside the internally tagged
`ForwardingOperation::SetIngress` fail with `invalid type: string "0", expected u32`.
The same probe fails on the unchanged `uumxmllv` baseline. Direct FIB JSON round
trips pass and are measured above; this experiment does not claim full-result
JSON deserialization support. The subsequent JSON round-trip fix in JJ change
`woxlmnyu` explicitly decodes buffered ingress-map keys as interface IDs. Complete
SprayPoint and SPF results now round-trip through bytes, readers and JSON values,
preserving canonical output and digests; invalid IDs and contexts are rejected.

JJ merge `kwnrsytm` combines these changes with the Linux backend / NixOS proof
(`qkxpnpyp`). The Linux constructors were adapted to shared FIB/group storage and
the lockfiles merged without changing dependency versions. On the combined code,
all native x86_64-linux flake checks passed: 46 Rust tests, format/lint/dependency
checks, package/docs/benchmark builds, Python observer tests, the kernel backend
smoke test, and all 82 cube checkpoints covering both SprayPoint and SPF/ECMP.
The `phases` harness now includes 66-event steady and changing-traffic workloads
with 1,600 flows, in addition to the isolated large-fabric measurements.

VM tests and Nix infrastructure changes are separate work; this change does not
modify the flake, dependency manifests, or lockfiles.

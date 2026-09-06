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

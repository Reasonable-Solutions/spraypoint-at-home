# Arc 140T feasibility results, 2026-09-10

Follow-up: [paused-campaign measurements](PAUSED-RESULTS.md) substantially narrow
the CPU/GPU gap. In particular, n=256 SprayPoint is a near-tie without the campaign
running. The timings below remain historical measurements under contention.

The prototype works on this machine's Intel GPU using the pinned Intel OpenCL
runtime (driver `26.31.039395`). The current backend is
`parallel-flow-v3-resident-batch-host-reduction`. It is isolated from the running
regime campaign; its frozen implementation and calculator binary are unchanged.

## What the measurement says

Median milliseconds across three repetitions, 256 realizations per case:

| Routers | Routing | Existing CPU tracer | Flat CPU | GPU + host reduction |
| ---: | --- | ---: | ---: | ---: |
| 8 | ECMP | 3.10 | 0.31 | 7.31 |
| 8 | SprayPoint | 7.53 | 4.27 | 29.39 |
| 16 | ECMP | 9.42 | 2.43 | 15.50 |
| 16 | SprayPoint | 27.08 | 12.16 | 39.26 |
| 64 | ECMP | 91.41 | 13.43 | 76.31 |
| 64 | SprayPoint | 256.00 | 42.41 | 192.20 |
| 256 | ECMP | 1,281.63 | 80.13 | 495.28 |
| 256 | SprayPoint | 1,582.21 | 272.42 | 962.22 |

At n=256, the GPU was about 2.6x faster than the existing single-thread tracer
for ECMP and 1.6x for SprayPoint. **The flat CPU was faster than the GPU in every
measured case**, including about 3.5x on the n=256 SprayPoint fixture.

These are exploratory timings, not confidence-bounded performance estimates.
The 12-worker research campaign was running concurrently, laptop power sharing
was uncontrolled, and some repetitions vary substantially. They are not a
comparison against twelve CPU workers or an estimate of total campaign speedup.

The CPU timings measure the realization loop, not construction, expected edge
moments, JSON compression or scheduling. GPU timings include buffer upload,
bounded dispatches, full path readback and exact CPU load reduction. The FIB is
uploaded once per measured batch and retained across that batch's dispatches;
there is no free persistent-device-data advantage between repetitions.

The verification CLI deliberately calculates the CPU oracle during preparation.
It therefore is **not itself a faster drop-in campaign executable**. Integrating
an optimized execution path and removing duplicate reference work belongs to a
separately validated backend change, not this frozen running campaign.

## Correctness and failures

Seven focused release tests passed with hardware tests explicitly enabled:

- Frozen flow hash and BLAKE3/rejection sampler: 3,584 ticket vectors and matching
  arbitrary-counter BLAKE3 words, including high-rejection totals.
- SPF-single, SPF-ECMP and SprayPoint load vectors, repeated execution and exact
  serialized sample records.
- Demands and accumulated loads above 64 bits; explicit carry and overflow.
- Materialized link/node failures, noncontiguous IDs, unequal capacities and
  legitimate extreme-weight overrides.
- Partial dispatch with a nonzero global offset, explicit drops and injected loops.

Both bounded parallel-flow revisions completed all eight fixed benchmark cases
with exact oracle agreement. The first sequential-per-realization layout was
correct on the smaller cases but slow and failed at n=256 SprayPoint with
OpenCL error -5 and an i915 GPU-context reset. That failure remains recorded;
the sequential layout must not be used on large cases. No new GPU reset was
observed during the subsequent bounded-layout benchmarks.

Four completed campaign jobs were then replayed against their original archived
measurements: n=16 intact, single-link failure, single-node failure, and n=256
intact. All **4,096 realizations** matched exact load-vector hashes, rational
peaks, delivery and hop work across all sixteen archived workloads. This includes
degree-3 graphs in addition to the degree-6 performance fixtures.

Raw benchmark requests/results live in `target/gpu-bench-v1`, `v2`, and `v3`.
Archived-job GPU replays use separate `target/gpu-replay-v3-*` directories.
See `evidence.json` for captured receipts and implementation hashes. The raw
campaign files are never modified by replay.

## Next decision

The best-supported first optimization is the **flat CPU interpreter**, followed
by end-to-end profiling of archived batch requests. GPU work remains a useful
experimental backend, but smaller cases lose to launch/driver/transfer overhead
and larger cases still lose to the flat CPU in this initial measurement.
Any further GPU tuning should separate hash and independent-sampler costs and
measure sustained throughput with a persistent backend, not just kernel timing.

Do not switch the current campaign to either new interpreter mid-run.

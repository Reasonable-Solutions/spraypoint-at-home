# Validation worker utilization diagnosis

Read-only live sampling and isolated replay of completed validation jobs, captured
2026-09-10. These tools do not change the live campaign scheduler or its frozen
executor sources. This is a bounded diagnosis, not a throughput benchmark.

## Findings

The 45.05-second live sample used **3.91 cores** despite 12 configured worker
threads and a 12-core CPU quota. No quota throttling occurred. The Python
coordinator consumed 1.32 cores and other cgroup processes consumed 2.59 cores.
There were 3.63 calculator processes present on average (maximum 12); the raw
child counts also include two idle helper processes.

Across 2,136 worker-thread observations:

- 56.7% were sleeping in `futex_do_wait`.
- 19.6% were waiting for subprocess polling.
- 8.1% were explicitly waiting for file locks.
- 14.3% were runnable.

Futex waits do **not** establish a GIL percentage: condition variables, future
waits and other locks can produce the same observation. Live stack attachment
was denied by ptrace restrictions; no security settings or target process state
were changed. State and wait-channel reads are not atomic. Other host workloads
and the campaign's niceness can also affect scheduling.

An isolated serial cProfile replay covered eight supported completed jobs from
`n128-d3-validation-1-moderately-modular`, `p3-h2-l3`, spanning two routing seeds
and intact/edge-after/node-before/node-after states. Both variants reproduced
every archived job's canonical bytes exactly:

| Measurement cache | Eight jobs, profiled wall time | Observations |
| --- | ---: | --- |
| Warm | 0.409 s | Deep copies 0.146 s; JSON decoding 0.078 s; compact summaries 0.076 s |
| Fresh | 3.171 s | Subprocess poll waits 2.230 s; gzip compression 0.247 s; compact summaries 0.162 s |

Construction and traffic caches were warm in both variants. Fresh measurements
used the activated flat-CPU binary. Subprocess wait time is elapsed waiting, not
native CPU time. Profiling adds overhead; the panel is small and shares the host
with the campaign. These numbers must not be treated as a campaign speedup.

The unchanged runner uses a `ThreadPoolExecutor` with an ordered, bounded map.
Each job reloads traffic, deep-copies cases and rebuilds summaries. A fresh
measurement's summary is computed before persistence and again after reading it
back. Ordered-map head-of-line blocking is possible, but was not independently
measured. Cache file-lock contention is real, but cannot explain the whole gap.

## Next experiment

Benchmark persistent process-based workers against the current thread pool on
the same fixed panel, with exact checkpoint equivalence. Measure CPU use, wall
time, memory and lock contention. Consider reuse of immutable traffic/failure
materializations and validated summaries, plus scheduling across independent
cache keys. More threads alone are not an evidence-backed fix, and reaching 12
busy cores is not guaranteed. No scheduler migration was made for this diagnosis.

## Reproduction and evidence

Run from the repository root in the pinned development environment, using new
output directories:

```sh
nix develop -c python experiments/utilization/probe.py target/utilization-new --seconds 45
nix develop -c python experiments/utilization/replay.py target/utilization-replay-new
```

The probe reads `/proc`, cgroup counters and the active systemd unit. Its use of
wall-clock sampling is operational instrumentation, not simulation semantics.
The replay selects a bounded panel near current logged validation progress, so
later invocations may select different jobs. It records their full identities.
It redirects writes to scratch outputs and rejects unexpected calculator calls;
missing input cache entries cause failure rather than modification of live data.

- `live-sample.json`: retained service identity and aggregate live observations.
- `target/utilization-v1/observations.json`: local raw thread/process samples.
- `target/utilization-replay-v1/report.json`: local exact source job identities,
  timings and cumulative profiles for both replay variants.

Both diagnostic scripts passed focused Ruff lint/format checks. The live sample
and both replay variants completed; no full campaign/test-suite rerun was needed.

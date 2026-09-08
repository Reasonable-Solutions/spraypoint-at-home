# 1,024-router GPU versus flat CPU

2026-09-10, with the research campaign stopped. Same verified binary, bounded
v3 GPU layout and benchmark settings as the [512-router run](512-RESULTS.md).

## Result

Median milliseconds over 22 repetitions, in two opposite-strategy-order passes:

| Routing | Original tracer | Flat CPU | GPU + CPU reduction | Comparison |
| --- | ---: | ---: | ---: | --- |
| SprayPoint | 5,883.5 | 474.3 | 237.3 | GPU 2.00x faster than flat CPU |
| SPF-ECMP | 3,388.7 | 160.8 | 186.7 | Flat CPU 1.16x faster than GPU |

GPU won all 22 paired SprayPoint repetitions. Flat CPU ranged from 385.3–596.9 ms;
GPU ranged from 214.3–325.2 ms. Separate pass medians were CPU/GPU 499.8/240.3 ms
and 449.5/233.9 ms, giving GPU advantages of 2.08x and 1.92x respectively.

ECMP was much less decisive: GPU won 7/22 paired repetitions. Separate pass
medians were CPU/GPU 288.9/299.8 ms and 144.9/155.9 ms. Both favored CPU, but the
large timing change between passes means the pooled ratio needs caution.

An unrelated build was observed consuming CPU during the run; other desktop
activity, CPU placement, clocks and thermals were uncontrolled. The campaign
was stopped, but this was **not an isolated-machine benchmark**. In particular,
do not infer a clean size-scaling curve from the separate 256/512/1,024 runs:
they use different graphs and experienced different machine conditions.

The robust within-run observation is a GPU advantage for this SprayPoint
fixture, not a universal crossover size or a whole-campaign speedup.

## Setup and verification

- 1,024-router degree-6 random regular graph; graph/routing seed 11.
- SprayPoint p=2, h=2, explicit ℓ=1, `bounded-small-v1`.
- Cyclic permutation, four flows per pair: 4,096 flows.
- 128 actual-hash draws plus 128 independent-sampler draws per repetition.
- Single-thread CPU. GPU timing includes allocation/upload, bounded dispatches,
  readback and exact CPU load reduction. Route calculation, preparation,
  expected edge moments, serialization and correctness checks are excluded.
- Same binary and kernel as the preceding benchmarks. Every repetition agreed
  exactly with the original CPU oracle; sample/request/kernel/device identities
  agreed across passes. Regenerated n=256 controls matched the prior requests.
- No new GPU hang/reset was present in the kernel log after the run. The older
  12:08:22 failure from the superseded sequential GPU layout remains recorded.
- Campaign checked inactive with MainPID=0 before/after each case and afterward.
  No executor switch or campaign resume was performed.

## Reproduce

```sh
bash experiments/gpu/run.sh python experiments/gpu/bench_size.py \
  target/gpu-bench-paused-1024-v1 --n 1024 --repetitions 11
```

Use a new output directory. The [machine-readable report](../../target/gpu-bench-paused-1024-v1/report.json)
contains all timing arrays, exact-output digests, binary identities and per-pass
environment snapshots. Reproduction requests are saved alongside it.

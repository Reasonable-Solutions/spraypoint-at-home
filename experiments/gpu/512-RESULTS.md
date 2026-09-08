# 512-router GPU versus flat CPU

2026-09-10, with the research campaign stopped. Same verified GPU/CPU binary and
bounded v3 GPU layout as the [8–256-router comparison](PAUSED-RESULTS.md).

## Result

Median milliseconds over 22 repetitions, split into two passes with opposite
routing-strategy order:

| Routing | Original tracer | Flat CPU | GPU + CPU reduction | Comparison |
| --- | ---: | ---: | ---: | --- |
| SprayPoint | 3,925.1 | 648.0 | 280.4 | GPU 2.31x faster than flat CPU |
| SPF-ECMP | 2,360.3 | 141.7 | 183.0 | Flat CPU 1.29x faster than GPU |

For this SprayPoint case, GPU won **all 22 paired repetitions**. GPU timings
ranged from 253.7–291.5 ms; flat CPU ranged from 571.0–864.2 ms. The advantage
appeared in both passes (about 2.3x and 2.9x by their separate median ratios).
The GPU was also about 14x faster than the original tracer's pooled median.

For ECMP, GPU won only 4 of 22 paired repetitions. CPU timings varied materially
between measurements, so the raw arrays and per-pass medians remain available.

This is evidence of a GPU advantage on **this 512-node SprayPoint fixture**, not
proof that 512 is a universal crossover size. Graph structure, traffic, sampler
mix and machine conditions can change the comparison. The 256-node SprayPoint
fixture was a near-tie; ECMP still favors flat CPU at 512 here.

## Fixed setup and scope

- 512-router degree-6 random regular graph, graph/routing seed 11.
- Same generator as earlier fixtures; regenerating both n=256 control requests
  through the frozen calculator CLI reproduced their complete JSON structures.
- SprayPoint p=2, h=2, explicit ℓ=1, `bounded-small-v1`, unchanged from n=256.
- Cyclic permutation, four flows per endpoint pair: 2,048 flows.
- 128 actual-hash draws plus 128 independent-sampler draws per repetition.
- Single-thread CPU; GPU timing includes upload, bounded dispatches, path readback
  and exact CPU reduction. Preparation, route calculation, expected edge moments,
  serialization and correctness checking are outside timed realizations.
- Every repeat passed the exact existing CPU oracle. Kernel/sample/request/device
  identities agreed between passes. No routing outcomes were substituted.

The campaign was checked stopped before and after each case and remains stopped.
Other desktop activity, clocks, CPU placement and thermal state were not
controlled. These numbers are not whole-campaign speedups or a GPU comparison
against twelve CPU workers. No executor switch was made.

## Reproduce

```sh
bash experiments/gpu/run.sh python experiments/gpu/bench_size.py \
  target/gpu-bench-paused-512-v1 --n 512 --repetitions 11
```

Use a new output directory. The [machine-readable report](../../target/gpu-bench-paused-512-v1/report.json)
contains the timing arrays, exact-output digests, per-pass environment snapshots
and binary identities; the generated requests are alongside it.

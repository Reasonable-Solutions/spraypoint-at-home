# GPU versus flat CPU with the campaign paused

2026-09-10. These measurements replace the earlier **contended** timings as the
better comparison for this laptop without the 12-worker campaign running.

Two serial passes used the same verified release binary, kernel, requests and
sample digests as `gpu-bench-v3`. Each pass took eleven repetitions per case;
the second reversed both size and routing-strategy order. The research service
was checked stopped before and after every case and **remains stopped**.

AC power was connected and the recorded CPU governor was `performance`, without
changing either setting. Load average was roughly 0.4–0.7 at pass boundaries.
Other desktop applications remained running. Affinity, CPU/GPU clocks and thermal
state were not controlled, so these are not isolated hardware-lab measurements.

## Results

Pooled median milliseconds across 22 repetitions. Each case evaluates 256
realizations: 128 flow-hash draws plus 128 independent-sampler draws, four flows
per permutation pair. Graphs use degree 3 at n=8 and degree 6 otherwise.

| Routers | Routing | Existing tracer | Flat CPU | GPU + CPU reduction | GPU / flat time |
| ---: | --- | ---: | ---: | ---: | ---: |
| 8 | ECMP | 1.225 | 0.162 | 2.075 | 12.81 |
| 8 | SprayPoint | 2.688 | 1.238 | 3.036 | 2.45 |
| 16 | ECMP | 3.531 | 0.939 | 3.082 | 3.28 |
| 16 | SprayPoint | 7.486 | 3.055 | 4.178 | 1.37 |
| 64 | ECMP | 22.885 | 4.051 | 7.602 | 1.88 |
| 64 | SprayPoint | 63.101 | 10.968 | 12.655 | 1.15 |
| 256 | ECMP | 240.812 | 22.597 | 35.955 | 1.59 |
| 256 | SprayPoint | 455.509 | 50.385 | 52.159 | 1.04 |

Ratios above one mean the GPU took longer. GPU timing includes upload, bounded
dispatches, readback and exact host-side load reduction. CPU implementations use
one thread. Construction, flat-FIB preparation, expected edge moments, output
serialization and correctness verification are outside the timed realization.
This is not total campaign throughput or GPU versus twelve CPU workers.

## Interpretation

- Flat CPU had the lower pooled median in all eight cases, but that does **not**
  establish a meaningful win on every case.
- At n=256 SprayPoint, this is a **practical near-tie**: the GPU median is only
  about 3.5% slower and GPU timings beat flat CPU in 10 of 22 paired repetitions.
  The two separate passes gave GPU/CPU median-time ratios of 1.058 and 1.018.
- GPU variability is substantial: n=256 SprayPoint GPU times span about 37.9–72.6
  ms, while flat CPU spans 48.2–65.4 ms. These ranges are descriptive, not CIs.
- Both are roughly nine times faster than the existing tracer on that largest
  SprayPoint fixture. This does not imply nine times faster campaign completion.
- Flat CPU still has a clearer advantage for the small cases and ECMP. The
  earlier contended result of a 3.5x flat-CPU advantage at n=256 SprayPoint does
  **not** persist in these paused-campaign measurements.

The cause of the changed gap is not isolated: background load, power sharing,
clock behavior and other environmental differences were not measured separately.
This panel contains one graph/traffic fixture per size/strategy, not a population
of networks. Further backend selection should use representative batches,
separate sampler costs and end-to-end overhead rather than claim a universal winner.

Every repetition passed the existing exact oracle checks. Request, sample,
kernel, binary, device and driver identities matched the earlier verified run.
No additional GPU hang/reset was observed in the kernel log after these runs.
Neither GPU nor flat CPU was enabled in the paused campaign.

## Reproduction and evidence

```sh
bash experiments/gpu/run.sh python experiments/gpu/bench_paused.py \
  target/gpu-bench-paused-v1 --repetitions 11
bash experiments/gpu/run.sh python experiments/gpu/bench_paused.py \
  target/gpu-bench-paused-v2 --repetitions 11 --reverse
```

Use new output directories when repeating. Machine-readable records, full timing
arrays, before/after service and power observations, and content digests are in
[forward-pass report](../../target/gpu-bench-paused-v1/report.json) and
[reverse-pass report](../../target/gpu-bench-paused-v2/report.json).

The raw executable output retains a historical hardcoded scope sentence referring
to concurrent campaign contention. The wrapper explicitly records that the
campaign was stopped; those recorded conditions supersede that stale label.

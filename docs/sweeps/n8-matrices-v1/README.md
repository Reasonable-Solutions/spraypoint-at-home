# n8/d4 all-pairs and hubs: finer flows do not remove the allocation penalty

Completed and verified 2026-09-25. This closes the matched all-pairs/hub gap
identified by the [tiny exemplars](../tiny-exemplars-v1/README.md) and follows
the [n8/d4 granularity experiment](../n8-granularity-v1/README.md).

**At 64 equal flows per pair, all-pairs still has 52–54% higher mean peak
utilization than ECMP; hub traffic has 13–15% higher peaks.** These matrices
already lose in the expected-load model. Increasing flow count reduces the
realization penalty but does not make the fixed calculated allocation favorable.
This is not a claim that the permitted path set cannot support a better allocation.

## Matched experiment

The same eight intact n8/d4 graph slots, four routing seeds, `(p,h,ℓ)=(2,2,1)`
bounded-small-v1 construction and SPF-ECMP baseline as the granularity study.
All forwarding digests match the archived regime FIBs. One all-pairs matrix
(56 directed endpoint pairs) and all eight bidirectional hubs (14 pairs each)
are exercised at 1/4/16/64 equal flows per pair. Total normalized demand is eight
for every matrix and count. Pair demand is constant across counts.

Workloads come from the existing Rust `allocation-case` generator. For each hub,
the first integer traffic seed selecting that router is retained, using only
workload generation and no performance outcomes. All eight placements are
included, so there is no favorable-hub selection. All-pairs is seed-independent
and is not artificially repeated as four different matrices.

Each workload runs 128 actual-hash and 128 independent-choice draws, retaining
the earlier schedules. Counts change flow IDs according to the original generator;
IDs are not nested across counts. No failures, route reweighting, VM tests,
queues or transport modeling are introduced.

## Actual-hash mean peaks

Ratios are SprayPoint/SPF-ECMP. Each ratio first divides the two algorithms'
mean maximum directional utilization across 128 draws, then the table averages
cell ratios. All-pairs has 16 cells per treatment (four graph slots × four
routing seeds); hub has 128 (also eight placements). Do not pool those counts
or interpret repeated routing/traffic choices as independent graphs.

| Flows/pair | All-pairs, long-switch | All-pairs, short-switch | Hub, long-switch | Hub, short-switch |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1.6894 | 1.6986 | 1.3527 | 1.3679 |
| 4 | 1.5696 | 1.5844 | 1.2198 | 1.2230 |
| 16 | 1.5368 | 1.5523 | 1.1666 | 1.1428 |
| 64 | **1.5244** | **1.5395** | **1.1451** | **1.1290** |

All-pairs loses in all **128/128 cells across all counts**. Hub loses in
1,023/1,024; the sole win is a long-switch 64-flow cell at 0.9871. At 64 flows,
the all-pairs cell range is 1.4030–1.6123; hub is 0.9871–1.2993. The small
exception is retained in [report.json](report.json), not hidden by averaging.

The independent-choice reference agrees closely at 64 flows: all-pairs
1.5243/1.5391 and hub 1.1435/1.1290 (long/short). This contrast is not explained
by an actual-hash-only anomaly.

## Cost versus concentration

For a fixed case, let `C` be the sum of expected directional edge utilizations
and `Q = max(E[edge utilization])/C`. The expected peak is exactly `C × Q`.
This is capacity-normalized hop work versus concentration, not path counting.

| Matrix | Capacity-cost ratio | Concentration ratio, long/short | Expected-peak ratio, long/short |
| --- | ---: | ---: | ---: |
| All-pairs | 1.6000 | 0.9668 / 0.9513 | 1.5469 / 1.5221 |
| Hub | 1.6000 | 0.7207 / 0.7085 | 1.1530 / 1.1336 |

These expected metrics are constant across flow counts. All-pairs receives only
a 3–5% concentration reduction against 60% more capacity work. Hub spreads work
better (28–29% less concentration), but not enough to compensate for that cost.
The product relation is per case; products of separately averaged ratios need
not generally agree. Here capacity-cost ratio is constant at 1.6.

Compare that with the same panel's uniform permutation: expected-peak ratios
0.8516/0.8438, actual-hash ratios 1.1875/1.2136 at four flows but 0.8988/0.8912
at sixty-four. **The expected allocation is favorable for permutation and
unfavorable for these denser demand matrices.** Flow granularity changes how
that allocation is realized. No allocation-bound solve was performed for the
new n8 cases; do not infer their optimal permitted-path performance from these
calculated-weight measurements.

## Evidence and limitations

- Eight labeled slots represent three parent shapes, none held-out eligible.
  These results do not cover all six non-isomorphic n8/d4 shapes or untested
  routing parameters. The graph is 16 links out of 28 possible, density 57.1%.
- All 40 routing batches support construction and deliver every offered flow.
  There are 1,440 workload requests, 368,640 realizations and 1,152 comparisons.
- The predetermined first SprayPoint batch exactly matches the original
  interpreter across all 36 workloads (9,216 additional reference realizations).
- Seven focused unit tests and Ruff checks passed. Exact source/artifact hashes,
  request/summary replay and report replay passed without rerunning traffic.
- [plan.json](plan.json) freezes treatment selection, seeds, graph provenance,
  implementation hashes and the source campaign. [verification.json](verification.json)
  binds the checked [report.json](report.json). Raw records and requests remain
  under `target/n8-matrices-v1/` (about 45 MiB); the earlier archives are unchanged.

The [runner and commands](../../../experiments/n8-matrices/README.md) reproduce
the experiment with the pinned environment and archived binaries. Interpretation
joins the [consolidated findings](../findings-v1/README.md), not a pooled estimator
over unlike earlier traffic experiments.

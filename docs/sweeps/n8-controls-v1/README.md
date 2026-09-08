# n8/d4: the traffic controls qualify the advantage

Completed 2026-09-25. This is a **post-hoc reading of saved measurements**, not a
new simulation, parameter search or independent validation claim.

The earlier encouraging n=8, degree-4 result is strongly traffic-dependent.
Uniform permutation demand reverses the intact-panel advantage. More equal
flows help; large indivisible flows erode the benefit. This does not establish
that n8/d4 networks are generally better with SprayPoint.

## Intact results

Numbers are arithmetic means of cell-level SprayPoint/SPF-ECMP peak-utilization
ratios. Below 1 favors SprayPoint. Each table entry has 64 cells: four graph
slots × four routing seeds × four workload assignments. Each cell compares the
mean maximum directional utilization over 128 hash draws for each algorithm;
it is not a ratio for one draw or a ratio of pooled traffic totals.

| Traffic profile | Long-switch mean ratio | Short-switch mean ratio |
| --- | ---: | ---: |
| Primary: skewed pair demand, four equal flows/pair | 0.7334 | 0.6290 |
| Uniform pair demand, four equal flows/pair | **1.1875** | **1.2136** |
| Skewed demand, sixteen equal flows/pair | 0.6308 | 0.5033 |
| Skewed demand, four flows/pair with an 80% elephant | 0.9273 | 0.8907 |
| Skewed demand, general derangement instead of a single cycle | 0.7882 | 0.7765 |

Primary traffic wins in all 128 intact cells. Uniform demand wins in only 4/128.
The reversal appears within each of the three parent graph shapes, not merely
through averaging different shapes: their primary mean ratios are 0.7282,
0.6564 and 0.6397; uniform ratios are 1.1867, 1.2264 and 1.1387, respectively
(`G}hHg{`, `G}hPW{`, `G}h_w{`). Shape groups retain unequal slot counts 3, 4, 1;
these are descriptive groupings, not equal-shape population estimates.

Here “uniform” **still means a permutation**, not all-pairs. At eight routers,
the primary weighting puts 80% of total demand on one of the eight endpoint
pairs (`max(1, floor(n/5))` heavy pairs), with 20% spread over the other seven.
Sixteen-flow and elephant controls keep pair-level demands; they change how
divisible each pair's demand is. Derangement changes the mapping and can also
change which endpoint pair receives heavy demand. All intact workloads have
the same total normalized offered demand.

## Expected load is not the expected maximum

| Intact uniform profile | Long-switch ratio | Short-switch ratio |
| --- | ---: | ---: |
| Maximum expected edge load, `max E[L]` | 0.8516 | 0.8438 |
| Mean realized maximum, actual hash, `E[max L]` | 1.1875 | 1.2136 |
| Mean realized maximum, independent-choice reference | 1.1906 | 1.2156 |

Thus even uniform traffic has a favorable expected-load comparison, while
finite-flow realization loses. The independent reference closely reproduces
the actual-hash loss. This supports a finite-flow concentration explanation;
it does not identify a unique mechanism or prove every hash implementation
equivalent. Every entry is relative to the corresponding ECMP metric, not an
absolute load or an estimate of throughput.

Primary, sixteen-flow and elephant expected-load mean ratios are identical
within each intact treatment: 0.6171 long-switch, 0.4254 short-switch. Their
realized ratios differ substantially despite the same pair-level demand.
That cleanly separates expected path allocation from flow-granularity effects.
The present controls do **not** contain uniform demand with sixteen flows, so
we cannot claim that increasing flow count cures the uniform reversal.

## Failure caveat

Node removal makes some controls considerably less attractive:

| Node-after profile | Long-switch mean / worst cell | Short-switch mean / worst cell |
| --- | ---: | ---: |
| Primary | 0.7702 / 0.9944 | 0.8824 / 1.3906 |
| Uniform | 1.1978 / 1.4258 | 1.1633 / 1.3906 |
| Sixteen equal flows | 0.6802 / 0.9806 | 0.7368 / 1.1021 |
| Elephant80 | 0.9696 / 1.2723 | **1.1490 / 1.8599** |
| Derangement | 0.9651 / 1.4238 | 0.9146 / 1.4199 |

All 640 routing jobs in this slice are supported, covering 2,560 workload
cells. Performance reversals are not construction failures. These are the
campaign's selected connectivity-preserving failures, not every possible
failure. `node-before` removes incident host demand while keeping the node as
transit; `node-after` additionally removes the node and its links. Matched
surviving demand is not renormalized. Edge-after and node-before results are
retained in the machine-readable report; no protocol convergence is modeled.

## Scope, evidence and reproduction

- Fixed anchor `(p,h,ℓ)=(2,2,1)`, `bounded-small-v1`, no fallback or optimization.
- Eight validation-cohort graph slots represent only **three parent shapes**.
  None is held-out eligible because of cross-cohort/historical aliases.
  “Validation” is a scheduling label here, not evidence of independent transfer.
- These results cover neither all six non-isomorphic n8/d4 graphs nor all
  parameter choices. The generator treatment names are not quality rankings.
- No new routing, simulation, VM tests or full-campaign verification were run.
- The [report](report.json) includes profile/state and parent-shape breakdowns,
  matched-index contrasts, support counts, source checksums and exact replay of
  every extracted ratio from archived measurements and paired ECMP baselines.
  Parquet checksums match the existing export manifest. Replay checks 640 jobs,
  2,560 cells and records hashes for 1,336 source artifacts. The manifest's link
  to full-campaign verification is preserved, not re-executed here.
- Seven focused analysis tests pass. A second extraction is byte-identical.

```sh
nix develop -c python -m unittest discover -s experiments/n8-controls
nix develop -c python experiments/n8-controls/controls.py \
  target/regime-v1 target/n8-controls-replay/report.json
cmp docs/sweeps/n8-controls-v1/report.json target/n8-controls-replay/report.json
```

The extractor refuses to overwrite an existing output. The original campaign
sources and artifacts remain unchanged. Starting working-copy change was
`onwlvzlylstnzrykmqpxplrvzpzkokpm`, snapshot `e679e24a`; exact extractor and input
hashes are recorded in the report.

## Next bounded experiment

Before another size sweep, cross **pair-demand skew × flows per pair** on these
exact n8/d4 fixtures, keeping topology, routing parameters and routing seeds
fixed. Include uniform/16-flow (currently missing), and matched all-pairs/hub
traffic to address the [tiny-exemplar coverage gap](../tiny-exemplars-v1/README.md).
Keep expected load, actual-hash maximum and independent-choice maximum separate.
The [bounded skew × flow-count experiment](../n8-granularity-v1/README.md) is now
completed: uniform/16 is approximately break-even and uniform/64 improves mean
peaks by 10–11%. The subsequent [matched all-pairs/hub study](../n8-matrices-v1/README.md)
finds persistent penalties even at 64 flows/pair. The
[consolidated findings](../findings-v1/README.md) distinguish favorable expected
allocation impaired by flow granularity from unfavorable expected allocation.

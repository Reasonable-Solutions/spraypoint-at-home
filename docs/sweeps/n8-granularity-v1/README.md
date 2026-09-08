# n8/d4: finer flows recover the uniform-demand advantage

Completed and verified 2026-09-25. This bounded experiment follows the
[traffic-control reversal](../n8-controls-v1/README.md). It holds the graph,
calculator parameters, routing seed, endpoint mapping and normalized pair
demand fixed while changing the number of equal flows per pair.

**The missing uniform/16-flow case is approximately break-even, not a strong
win. At 64 flows per pair, uniform demand gives roughly 10–11% lower mean peak
utilization than ECMP.** Skewed traffic also loses at one flow per pair and
benefits substantially from finer demand splitting. The same small graphs can
therefore change from unfavorable to favorable without any topology change.

## Results

Ratios are SprayPoint/SPF-ECMP. Below one means a lower directional link peak.
Each cell below averages 64 workload/routing/graph-slot comparisons. For each
comparison, the numerator and denominator are mean realized maxima across the
same 128 hash draws. These are means of cell ratios, not ratios of pooled loads.

| Equal flows per pair | Uniform, long-switch | Uniform, short-switch | Skewed, long-switch | Skewed, short-switch |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1.5637 | 1.7117 | 1.0185 | 1.0194 |
| 4 | 1.1875 | 1.2136 | 0.7334 | 0.6290 |
| 16 | **0.9922** | **0.9865** | 0.6308 | 0.5033 |
| 64 | **0.8988** | **0.8912** | 0.6025 | 0.4562 |

Uniform/16 wins in only **73/128 cells**; the worst cell is 1.1167 (+11.7%).
Uniform/64 wins in **126/128**, with worst cell 1.0037 (+0.37%). A favorable
panel average must not be presented as an every-case win or robustness bound.
For skewed demand, all 128 one-flow cells lose; all cells at 4/16/64 flows win.
These win counts concern Monte Carlo mean ratios, not the fraction of individual
hash draws or independent graphs that win. No uncertainty bounds were fitted.

The uniform transition appears in every represented parent shape:

| Parent graph6 shape | Graph slots | 4-flow mean | 16-flow mean | 64-flow mean |
| --- | ---: | ---: | ---: | ---: |
| `G}hHg{` | 3 | 1.1867 | 0.9974 | 0.9072 |
| `G}hPW{` | 4 | 1.2264 | 0.9902 | 0.8888 |
| `G}h_w{` | 1 | 1.1387 | 0.9618 | 0.8830 |

Shape summaries retain the original unequal slot multiplicities and labels.
The experiment brackets a mean crossover between four and sixteen flows for
these settings; it does not identify an exact threshold or a universal count.

## Expected allocation versus realization

Expected-load ratios stay constant across the flow-count axis: 0.8516/0.8438
for uniform demand and 0.6171/0.4254 for skewed demand (long/short-switch).
Thus the flow-count changes do not improve the routing ensemble or its expected
edge loads; they change how discrete flows realize that ensemble.

The independent-choice reference gives uniform ratios 0.9871/0.9746 at sixteen
flows and 0.8981/0.8859 at sixty-four, close to actual hashing. This supports a
finite-flow granularity explanation rather than an actual-hash-only artifact.
Both algorithms benefit from splitting flows, so relative ratios need not
approach their expected-load ratio monotonically or always from above.

The conclusion is **not** that splitting real TCP flows has been implemented,
or that a 10% peak reduction is a measured 10% throughput improvement. These
are steady-state flow simulations without queues, transport or reordering.
Nor does the experiment establish that graph structure is irrelevant: it holds
structure fixed to isolate an additional explanatory axis.

## Fixed design and limitations

- Same eight intact n8/d4 validation-cohort slots and three shapes from the
  completed regime campaign; none is independently held-out eligible.
- Four existing SprayPoint routing seeds and four existing single-cycle
  permutation mappings; parameters `(2,2,1)`, `bounded-small-v1`, no fallback,
  changed weights or parameter optimization. SPF-ECMP is the paired baseline.
- Skew is either uniform across eight endpoint pairs or 80% on one selected
  pair and 20% across the other seven. Total normalized demand is always eight.
- Counts 1, 4, 16, 64 all use equal-size flows within a pair. Counts change
  individual flow IDs according to the existing Rust generator; IDs are not
  nested across counts. Mappings and exact rational pair demands are checked.
- Every treatment uses 128 actual-hash and 128 independent-reference draws
  with the original schedules. FIB digests must equal the archived routing
  state, including after traffic changes.
- No failures, within-pair elephants, all-pairs/hub traffic, new graph shapes,
  real packets or convergence timing in this first run.

This is a post-hoc mechanistic study, not a new generalization/robustness claim.
Its complete, predeclared grid is in [plan.json](plan.json). Selection of fixtures
and the question used the earlier observations; the new outcomes did not select
the counts, routing configuration or which cases to report.

## Verification and artifacts

The [runner](../../../experiments/n8-granularity/README.md) uses the existing
archived Rust calculator and previously validated flat-CPU interpreter. It
does not reimplement routing. The complete grid contains:

- 40 routing batches, 1,280 workload requests, 327,680 realizations;
- 1,024 paired SprayPoint/ECMP comparison cells;
- 480 overlapping workload requests matching the old campaign **exactly**,
  including compact records and per-draw load digests;
- one predetermined SprayPoint batch checked against the original interpreter
  across all eight treatments (32 workloads, 8,192 additional realizations);
- eight focused unit tests and Ruff checks passed;
- exact checkpoint, source-hash and report replay passed, with no additional
  simulation in verification.

[report.json](report.json) retains every cell, absolute mean hash peaks,
independent-choice/expected ratios, grouped summaries and artifact checksums.
[verification.json](verification.json) records exact replay and the report
digest. Raw requests, compact records, traffic cases and per-draw summaries
remain under `target/n8-granularity-v1/` (about 34 MiB). The archived regime
campaign remains unchanged. Execution used one CPU worker, no GPU or VM tests.

```sh
nix develop -c python experiments/n8-granularity/run.py verify target/n8-granularity-v1
```

## Next boundary

The immediate missing uniform/16-flow question is answered. The subsequent
[matched all-pairs/hub study](../n8-matrices-v1/README.md) is now complete:
at 64 flows/pair, all-pairs still loses by 52–54% and hub by 13–15% in mean peak
utilization. Their expected allocation is already unfavorable. The
[findings consolidation](../findings-v1/README.md) separates that penalty from
permutation's realization-limited loss. Failure-state transfer and flowlet
realization remain separate studies; a larger size sweep is not needed to
establish this observed granularity effect.

User-requested follow-up: **smaller flows produced substantial gains here—try
flowlets in the NixOS VM tests.** Compare fixed-flow hashing with gap-delimited
flowlet steering at matched offered demand, recording burst/gap settings,
per-link utilization, delivery, throughput and packet reordering. The hypothesis
is that finer steering units can recover some ensemble benefit without requiring
more independent transport flows. The present simulation does not establish
that equivalence or an acceptable reordering budget. See the
[research roadmap](../small-v1/next-research.md); no VM run is started by this note.

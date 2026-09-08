# Allocation transfer study: 16–64 routers

A predeclared, bounded transfer check of the [small-graph allocation
replication](../small-v1/allocation/README.md): `bounded-small-v1`, p=2, ℓ=1,
h∈{1,2}, both SPF baselines, and the same routing/traffic/hash seeds. This is not
AWS production evidence, strict-paper construction, or a full parameter sweep.

## Selection and interpretation

Eight fixtures at each n∈{16,32,64}, chosen before routing outcomes:

| Family | Construction |
| --- | --- |
| Ring | C_n, degree 2 |
| Grid | 4×4, 4×8, 8×8 respectively |
| Four-spine Clos | K_(n−4,4) |
| Bridged regular | Two equal degree-4 regular halves joined by one bridge |
| Regular degree 4 | Generator seeds 42 and 72555 |
| Regular degree 6 | Generator seeds 42 and 72555 |

Regular fixtures use the existing deterministic edge-switch generator, not a
uniform random-regular sampler. Bridged-regular v1 uses half seeds 42 and 43,
with local node zero of each half as bridge endpoints. Only those two endpoints
have degree 5. Links have capacity 1000 and cost 1. Generator labels are
preserved; this is not a non-isomorphic census.

All fixtures have exactly the stated total router count. Saved selection records
distinguish total n from grid rows/columns and Clos leaves/spines arguments.
The graph library scores every fixture before routing. Exact subset enumeration
is limited to n≤8, so expansion/conductance are explicitly unavailable here.
Other scores retain their existing exact/numerical/undefined semantics.

There are 24 graphs, 384 graph/routing-seed/treatment calculation attempts, and
**27,648 requested observations** (1,152 per graph). Each immutable FIB is reused
across traffic/hash trials. Achieved-level diagnostics come directly from those
calculations, with no independent reconstruction or extra route calculation.

- Routing seeds `[0,1,42,72555]`.
- Traffic seeds `[909,910,911,912]` for hub/permutation; only 909 for all-pairs,
  which is independent of traffic seed.
- Flow hashes `[271828,271829,271830,271831]`, crossed with traffic seeds.
- 1 and 16 flow IDs per pair; total offered demand normalized to n in both cases.

One host is attached to every router, including Clos spines. This preserves the
previous endpoint convention, rather than modeling leaf-only Clos traffic.
There are no physical failures in this study.

Compare h on identical graph, routing seed, traffic matrix, hash seed and flow
count. Average paired ratios within each graph, then weight supported graphs
equally. Unsupported construction stays in requested counts with null performance.
Size/family strata are separate: changing support changes the conditional
population. Observed size relationships are not causal size effects. There are
only two regular graphs per degree/size and one per structured family/size;
seed-cell ranges are not confidence intervals.

`mean_hop_ratio_to_ecmp` compares demand-sampled mean delivered hops to matching
shortest-path traffic, not mean stretch over every permitted path. The existing
generator assigns flow IDs globally: 1-ID realizations are not generally nested
subsets of 16-ID realizations. Pair demand and matched seeds are preserved.

## Findings

All **27,648 observations** completed: 25,632 successful measurements and 2,016
unsupported-construction observations. No routing-correctness failures occurred.
Repeated traffic/hash observations do not constitute independent construction
trials. Across h=1/2, **82 of 96 graph/routing-seed cases** support both treatments.

### Construction and achieved levels

- All three four-spine Clos fixtures fail all four routing seeds, at both h
  values: `outer ring has no inner-ring target`. This applies to the stated
  parameters/policy/labels and all-router endpoint convention, not every Clos
  configuration or every SprayPoint parameter choice.
- The 16-router bridged fixture supports seeds 0 and 42 but not 1 and 72555.
  The 32- and 64-router bridged fixtures support all four seeds.
- All rings, grids and regular fixtures support all four seeds.
- Every successful destination construction achieves the requested ℓ=1:
  **3,104 destination/graph/seed observations per h**. There is no early-depth
  truncation among these successes. Diagnostics agree between h=1 and h=2.

This is a different depth regime from the earlier tiny-graph ℓ≥2 observations.
It does not establish what requesting ℓ=2 or higher would do here; those values
were deliberately not swept.

### h remains useful, but the interaction is not uniform

Mean peak-load change for h=1→2, at 16 flow IDs, including all seed cells:

| Routers | All-pairs | Hub | Permutation |
| --- | ---: | ---: | ---: |
| 16 | −8.29% | −7.70% | −7.10% |
| 32 | −3.67% | −4.77% | −5.54% |
| 64 | −4.46% | −4.34% | −6.58% |

Each size contributes seven supported graphs; the 16-router bridged graph has
only two successful routing seeds. These are graph-balanced conditional means,
not evidence of a monotonic size effect.

Permutation retains the earlier qualitative interaction: h=2 is slightly worse
at one ID (mean peak-load changes +1.05%, +2.49%, +0.54% at the three sizes),
but better at 16 IDs. All-pairs is less uniform: at n=32, the h improvement is
about 3.85% with one ID versus 3.67% with sixteen. More flow IDs do not guarantee
a larger h benefit in every size/traffic stratum.

Across all sizes, added seed cells excluding (909,271828) give h improvements of
5.43%, 5.61% and 6.40% at 16 IDs for all-pairs, hub and permutation respectively.
The paired interaction statistic from the previous study is retained in the
report, as are original-cell and individual seed-cell estimates.

### Regular fabrics now beat ECMP for permutation, not all-pairs

At h=2 and 16 IDs, pooling all recorded seeds and weighting graphs equally:

| Family | Peak load / ECMP, all-pairs | Peak load / ECMP, permutation |
| --- | ---: | ---: |
| Regular degree 4 | 1.3658 | **0.9120** |
| Regular degree 6 | 1.6185 | **0.8320** |
| Grid | 1.2905 | 1.0479 |
| Bridged regular | 1.0276 | 1.0417 |
| Ring | 1.1434 | 1.0313 |

The regular-family rows each contain six graphs (two per size). Lower ratios
mean lower peak directional utilization under the specified equal-flow model.
This is an observed workload-specific advantage, not a general throughput win.
Both SPF baselines remain available in every supported comparison.

### More paths do not necessarily relieve a bottleneck

On the bridged fixtures, switching h=1→2 exposes approximately **44.5% more
sampled all-pairs paths**, yet the peak-load ratio is **exactly 1**. Permutation
similarly exposes about 45.1% more sampled paths without reducing the peak.
The bridge remains an unavoidable physical cut; this is a concrete case where
added route diversity does not relieve the limiting link.

All-pairs sampled mean-hop ratios against ECMP at h=2/16 IDs are approximately
1.475, 1.400 and 1.353 at n=16/32/64, respectively. Paths remain longer even
where another traffic profile obtains lower peak utilization. Unlike the tiny
panel, h's matched mean-hop ratio is not always exactly 1, although deviations
in these aggregate results are small.

Taken together, the transfer check supports separating construction, available
paths, physical bottlenecks and offered traffic. It does not isolate graph size
as an explanatory variable or imply that one topology family always wins.

## Machinery and reproduction

[allocation_scale.py](../../../analysis/allocation_scale.py) plans/scores fixtures,
reuses the checkpoint runner and matched analysis, then adds size/family strata,
achieved-level diagnostics and sampled hop ratios. No routing is reimplemented.

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/allocation_scale.py plan target/new-scale
nix develop -c python analysis/allocation_scale.py run target/new-scale
nix develop -c python analysis/allocation_scale.py analyze target/new-scale \
  --result target/new-scale/report.json
```

Use a fresh planning directory. `run --limit-graphs N` limits new checkpoints;
repeat `run` with unchanged source/binary to resume. Source/binary/checkpoint
hashes are verified. Partial/error files are retained, not silently overwritten.
One writer per directory. Analysis reads stored data, requires fresh output
paths, and does not rerun traffic.

Optional `include_construction: true` in `allocation-replicate` requests adds
achieved levels and calculator warnings. Omitting it preserves allocation-v1's
original byte format. Existing `allocation-case REQUEST INDEX` and `run/replay
CASE` provide complete flow-path replay.

`generate --family bridged-regular --n N --degree D --seed S` is reusable outside
this study. `score FILE --with-id --subset-max-n 8` returns graph digest and scores
for JSON graph/fixture inputs; default score output is unchanged.

## Artifacts and verification

The complete local campaign is `target/allocation-scale-v1/` (about 43 MiB):
all graph scores, exact requests, observation shards and checksums, and full
analysis. Preserve it before cleaning `target`. Checked-in artifacts:

- [selection.json](selection.json): outcome-independent fixture choices.
- [plan.json](plan.json): exact source/binary identity, seeds/parameters through
  request hashes, cohort definition and original full-panel digest.
- [requests.json](requests.json): every self-contained replay request.
- [panel-summary.json](panel-summary.json): graph identities, generator inputs,
  physical graphs and selected scores. Pairwise diversity and betweenness detail
  remain in the local full panel, whose digest is recorded.
- [report.json](report.json): complete analysis, including size/family strata,
  graph-level results, construction diagnostics, sampled hop ratios and shard
  digests. Byte-identical to the local analysis report.
- [verification.json](verification.json): checks performed and artifact digests.

Four Rust allocation tests, the new bridged-generator test, six Python analysis
tests, clippy with warnings denied, and Python lint/format checks passed.
NetworkX 3.6.1 independently confirmed all 24 graphs' degree distributions,
connectedness, diameter, edge connectivity and vertex connectivity.

A 64-router degree-6 h=2 permutation case agrees with ordinary full Case replay,
which is byte-identical across separate executions. The original small-panel
1,152-row request also remains byte-identical with diagnostics omitted. Full
analysis replay is byte-identical without new traffic. No VM runs or database
writes were required.

Follow-up: the [traffic-weighted edge-ensemble study](../edge-ensemble-v1/README.md)
reuses these measured outcomes to separate capacity cost, expected concentration
and finite-flow realization on the degree-6 fixtures and bridged controls. No
additional traffic campaign was run for that decomposition.

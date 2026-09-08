# Parameter response surface: existing small-v1 observations

This returns to the broader experiment plan: separate construction support,
path-set behavior, and traffic outcomes across parameters. It adds **no new
routing or traffic experiments** and makes no dataplane changes. All findings
use the opt-in `bounded-small-v1` research policy, not strict-paper construction
or evidence about AWS performance.

## Coverage, before interpretation

Let d be maximum graph degree. The existing campaign contains:

| Stage | Graph population | Parameter coverage |
| --- | --- | --- |
| Construction | All 12,112 connected non-isomorphic simple graphs, n=2–8 | p=1…d; h=1; ℓ=0…n−1 |
| Intact traffic | Selected 130-graph panel | p,h in unique {1,min(2,d),d}; ℓ in unique {0,1,min(2,n−1)} |
| Failure traffic | Failures of the selected panel | Only (p,h,ℓ)=(1,1,0), (1,1,1), (2,2,1) |

There are four routing seeds `[0,1,42,72555]`. Each intact treatment has
all-pairs, hub, and permutation traffic, each with 1 and 16 flow IDs per endpoint
pair. Traffic seed is 909; flow-hash seed is 271828. The construction census has
2,020,152 cases. Intact measurements have 79,320 SprayPoint cases and 3,120 cases
for each of `spf_ecmp` and `spf_single`: 85,560 total.

This is **not a complete p × h × ℓ traffic surface**. Intermediate p/h values
between 2 and d are generally absent, traffic at ℓ≥3 is absent, and failures have
only three treatments. Higher-p census cells also change population: at n=8,
p=1 and p=2 both cover all 11,117 graphs, whereas p=7 covers only 1,044.

## Comparisons and metric semantics

- Unsupported construction stays in the requested denominator. Its performance
  is missing (`null`), never zero.
- Conditional surfaces average successful seeds within each graph, then weight
  supported graphs equally. Support rates likewise weight requested graphs
  equally. Both requested and supported case/graph counts are emitted.
- Baseline ratios pair the same graph, routing seed, traffic profile and flow
  count. Baselines' dummy `(1,1,0)` parameters do not restrict this join.
- Matched parameter contrasts keep only graph/seed cases successful before and
  after the change for performance comparisons, but separately report every
  support transition. Ratios are calculated before averaging within graphs and
  then across graphs; a mean ratio is not a ratio of two aggregate means.
- A second, fixed cohort comprises **321 graph/seed cases across 88 graphs**
  successful at all 12 treatments p∈{1,2}, h∈{1,2}, ℓ∈{0,1,2}. It is selected
  for robustness, not representative of the entire population. Its 100% support
  is true by selection. The eligible panel has 129 graphs and 516 graph/seed
  cases; the two-node graph cannot supply this full grid.
- Peak utilization is maximum directional link load divided by capacity under
  the specified equal-demand flows. Ratios below 1 mean lower peak utilization.
  This is not measured TCP throughput or an optimized allocation result.
- Sampled paths count distinct paths exercised by flow IDs, averaged over
  endpoint pairs. Permitted paths and their stretch describe the installed FIB
  path set, not just sampled traffic. Mean delivered hops and mean permitted
  stretch therefore use different populations/weighting.
- `early_stop` and `shortened` are fractions of successful cases with at least
  one exhausted frontier or shortened fanout, respectively. They are not
  fractions of destinations. All selected successful path enumerations are
  complete, and edge-disjoint scores are available.

Full surfaces additionally stratify by n, maximum degree, and tree/unicyclic/
multicyclic class. These overlapping strata describe association, not controlled
causal effects of topology family or size.

## Findings

### p: large support gain, not pointwise monotonic

Construction support across every n=8 graph, four seeds, h=1:

| p | ℓ=0 | ℓ=1 | ℓ=2 |
| --- | ---: | ---: | ---: |
| 1 | 100% | 54.78% | 37.01% |
| 2 | 100% | 85.87% | 80.66% |

On the eligible traffic panel, increasing p=1→2 at h=2, ℓ=1 rescues **125**
graph/seed cases but loses **5** previously successful cases. Another 344 succeed
at both settings and 42 fail at both. Higher p is therefore not a per-case
success guarantee.

On those 344 common successes across 97 graphs, all-pairs peak utilization falls
about 2.94% at 16 flow IDs; sampled path count changes by about −0.47%. Here the
dominant observed p effect is construction support, not a large diversity gain.

### h: useful load changes depend on traffic and flow count

All 4,508 distinct intact-panel graph/seed/p/ℓ construction fingerprints agree
across tested h, traffic profiles, and flow counts: support, achieved levels,
shortened fanouts, and exhausted frontiers are unchanged. This is an observation
over this campaign's coverage, not a claim about untested policies.

At p=2, ℓ=1, increasing h=1→2 has 469 common successes across 125 graphs, 47
common failures, and no support transitions. Matched mean peak-load ratios are:

| Traffic | 1 flow ID: h2/h1 | 16 flow IDs: h2/h1 | Sampled paths h2/h1, 16 IDs |
| --- | ---: | ---: | ---: |
| All-pairs | 0.9816 | 0.9204 | 1.1458 |
| Hub | 0.9842 | 0.9308 | 1.1809 |
| Permutation | 1.0152 | 0.9464 | 1.1477 |

Thus the approximately 5–8% peak-load reduction at 16 IDs is much weaker at one
ID; permutation traffic becomes slightly worse at one ID. The sampled mean-hop
ratio is 1 in these contrasts, while mean permitted-path stretch increases about
4.6–4.7%. That is not contradictory: these are different path populations.

This improvement is not ECMP outperformance. The conditional all-pairs/16-ID
surface at (2,2,1) still has approximately **1.498× ECMP peak utilization**.
Nor is higher h universally better: within maximum-degree-3 graphs at p=2, ℓ=1,
the h=2 and h=3 load ratios against ECMP are approximately 1.320 and 1.323.

### ℓ: support cost with little extra benefit on surviving tiny cases

At p=h=2, moving ℓ=0→1 loses 47 of 516 eligible graph/seed cases; moving ℓ=1→2
loses another 14. Neither transition rescues a failed case in this panel.

For common successes at 16 IDs, all-pairs load changes are approximately +0.77%
and +0.02%, respectively; sampled path-count changes are only +0.56% and +0.11%.
Other traffic profiles have small changes of either sign, not a uniform gain.

At n=8, p=2, ℓ=2, **97.09% of successful census cases** have at least one
destination whose construction stops early. Requested depth and achieved depth
must remain distinct. This says little about higher levels in larger fabrics;
it explains why requesting more levels need not create much new structure here.

### A common-population view, without privileging (2,2,1)

For the fixed 88-graph/321-case cohort, all-pairs traffic with 16 IDs:

| p | h | ℓ | Peak load / ECMP | Mean hops / ECMP | Sampled paths |
| --- | --- | --- | ---: | ---: | ---: |
| 1 | 1 | 0 | 1.7362 | 1.5707 | 3.6659 |
| 1 | 1 | 1 | 1.8130 | 1.5949 | 3.6659 |
| 1 | 1 | 2 | 1.8193 | 1.6032 | 3.6659 |
| 1 | 2 | 0 | 1.5782 | 1.5707 | 4.1305 |
| 1 | 2 | 1 | 1.6218 | 1.5949 | 4.1722 |
| 1 | 2 | 2 | 1.6248 | 1.6034 | 4.1733 |
| 2 | 1 | 0 | 1.7362 | 1.5707 | 3.6659 |
| 2 | 1 | 1 | 1.7445 | 1.5748 | 3.6659 |
| 2 | 1 | 2 | 1.7409 | 1.5759 | 3.6659 |
| 2 | 2 | 0 | 1.5782 | 1.5707 | 4.1305 |
| 2 | 2 | 1 | 1.5807 | 1.5748 | 4.1450 |
| 2 | 2 | 2 | 1.5810 | 1.5759 | 4.1486 |

Both baselines are retained in the machine-readable surface. Their distinction
matters: on the multicyclic panel at (2,2,1), all-pairs/16-ID peak utilization is
about 1.546× ECMP but 1.170× single-path SPF. Neither denominator should disappear
when discussing whether path diversity is useful.

These results do not select universally best parameters. In particular, the
common cohort excludes many graphs whose support is sensitive to parameters.

## Reproduction and artifacts

The read-only [analysis script](../../../../analysis/parameter_surface.py) checks
the database's provenance against the campaign manifest, validates the exact
intact measurement schedule and census totals, and writes canonical JSON with
input/result SHA-256 hashes. SQL lives in
[surface_queries](../../../../analysis/clickhouse/surface_queries).

```sh
# Output directory must not already exist; SELECT queries only.
nix develop -c python analysis/parameter_surface.py target/new-parameter-surface

# Reuse verified inputs without contacting ClickHouse.
nix develop -c python analysis/parameter_surface.py target/new-parameter-replay \
  --cached target/parameter-surface-v1

nix develop -c python -m unittest discover -s analysis -p test_parameter_surface.py
```

Checked-in results:

- [report.json](report.json): campaign provenance, query text, coverage,
  validation counts, analysis revision/source hash, input and full-result hashes.
- [census.json](census.json): construction support by n,p,ℓ.
- [contrasts.json](contrasts.json): all 120 adjacent low-grid comparisons,
  including support transitions and matched performance ratios.
- [selected-surfaces.json](selected-surfaces.json): conditional and common-cohort
  low-grid surfaces with both baselines, plus selected structural strata.

The complete **8,796-row** surface and verified query caches remain local in
`target/parameter-surface-v1/` (approximately 72 MiB). Preserve them before
cleaning `target`. The cached replay is at `target/parameter-surface-v1-replay/`.
All three result files are byte-identical across original analysis and cached
replay; provenance reports can differ as the analysis revision changes.
The archived census/contrasts retain their original result bytes; selected
surfaces are a subset, not the full surface referenced by its report hash.

Validation performed: four focused Python tests, Python lint/format checks,
schedule/completeness checks during analysis, and cached deterministic replay.
No new simulation, Rust build, VM test, or ClickHouse table mutation was needed.

## Next bounded experiment

Completed subsequently: [fixed-FIB allocation replication v1](../allocation/README.md).
The h × flow-count pattern persists across the additional seeds, with important
traffic-matrix sensitivity in the baseline comparisons.

The useful next question is the **h × flow-count × traffic interaction**:
replicate selected matched treatments across recorded traffic and flow-hash
seeds while holding topology and routing seeds fixed. Current evidence uses
only one seed for each of those two randomness sources.

Then test selected 16–64-node fixtures to determine whether larger ℓ begins
creating genuinely new levels and useful paths. Fill intermediate p/h cells
where the degree-stratified surfaces suggest an unresolved transition, rather
than launching the entire missing Cartesian product. Broader failure surfaces
remain a separately budgeted gap. No such additional campaign has been run here.

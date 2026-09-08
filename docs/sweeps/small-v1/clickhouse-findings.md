# Initial ClickHouse findings

The existing campaign is now queryable in the local `spraypoint_small_v1`
database. Six analytical tables are also exported as ZSTD Parquet at
`target/small-v1-parquet/` (about 280 MiB). Keep canonical JSONL for exact source
records, ClickHouse for interactive queries, and Parquet for portable analytical
snapshots. The Parquet projection does not replace full reproduction records.

The [analysis guide](../../../analysis/clickhouse/README.md) documents tables,
import/export commands, metric semantics and verification. The checked-in
[query results](clickhouse-results.json) contain all ten SQL queries, their
results, source checksum, server version and Parquet checksums. No simulation
campaign or VM tests were rerun to produce this analysis.

## Scope and denominators

These observations describe **bounded-small-v1**, the explicit small-network
research policy, not AWS production behavior or the original large-fabric regime.
The construction census covers all 12,112 connected simple graph shapes with
2–8 nodes. Performance measurements cover a selected 130-graph panel, not every
census graph. Routing uses four seeds; traffic seed is 909 and flow-hash seed is
271828. More traffic/hash seeds are needed before generalizing.

Unless stated otherwise, paired performance first averages successful routing
seeds within each graph, then weights graphs equally. Unsupported construction
remains in support denominators but has no performance measurement. Ratios are
SprayPoint divided by the matched SPF/ECMP baseline. These are equal-demand-flow
load measurements, not measured TCP throughput.

## 1. Construction is strongly parameter-sensitive

At n=8 and h=1, each row below covers the same 11,117 graph shapes and four seeds
per graph (44,468 cases). Query `02_construction_by_size`:

| p | ℓ | Supported construction |
| ---: | ---: | ---: |
| 1 | 0 | 100% |
| 1 | 1 | 54.7765% |
| 2 | 1 | 85.8685% |
| 1 | 2 | 37.0086% |
| 2 | 2 | 80.6558% |

The ℓ=0 construction succeeds throughout the tested size range. That establishes
coverage, not useful performance. Parameter comparisons must retain rejection
rates rather than showing only successful constructions.

## 2. More diversity does not automatically reduce peak load

For intact graphs, all-pairs traffic and 16 flow IDs per endpoint pair, use
`(p,h,ℓ)=(2,2,1)`. Of 129 scheduled graphs, 125 have at least one supported seed;
mean graph support is 90.891%. On those successful comparisons:

| Measurement | SprayPoint | SPF/ECMP |
| --- | ---: | ---: |
| Mean sampled paths per pair | 3.86805 | 1.31018 |
| Mean FIB-permitted paths per pair | 4.16389 | 1.31659 |
| Mean permitted edge-disjoint paths per pair | 2.84696 | 1.28650 |

Despite that diversity, graph-averaged peak-utilization ratio is **1.49768** and
delivered-hop ratio is **1.52339**. No successful comparison in this slice has
strictly lower peak utilization. Longer routes consume additional capacity;
path count alone is not a load-distribution result. Queries `03_paired_intact`
and `09_diversity` use the same successful graph/seed slice.

## 3. Traffic pattern changes the tradeoff

Holding those parameters and 16 flow IDs fixed, query `08_traffic_profiles` gives:

| Traffic | Peak-utilization ratio | Delivered-hop ratio | Better-load fraction |
| --- | ---: | ---: | ---: |
| All-pairs | 1.49768 | 1.52339 | 0 |
| Hub | 1.10108 | 1.39972 | 0.10133 |
| Permutation | 1.06551 | 1.56549 | 0.36600 |

The last column is the mean, across supported graphs, of each graph's fraction
of supported seeds with strictly lower peak load. It is **not** the percentage
of graphs that improve. Permutation traffic is much closer to load parity and
sometimes improves, despite additional hops. This is one deterministic traffic
seed, not a distribution-wide conclusion.

## 4. Coarse structural scores do not uniquely predict construction

Within n=8, m=12, and fixed `(p,h,ℓ)=(1,1,1)`, the 1,169 graphs have mean support
0.43499 across four seeds. Correlation with support is −0.12963 for expansion
and +0.42592 for edge connectivity. Correlations vary across edge-count strata;
these are correlated explanatory variables, not independent causal effects.
See `04_structural_correlations`.

A more concrete counterexample appears in `10_same_scores_different_support`.
Seven graphs share n=8, m=8, minimum degree 1, maximum degree 3, diameter 4,
edge/vertex connectivity 1, expansion 0.5 and conductance 0.25. Nevertheless,
for `(1,1,1)` one has 0/4 successful seeds and another has 4/4:

- 0/4: `a6b8408929c89117d2b64319d36117de6cd37eb0d1c6c4f4084e34d92581e734`
- 4/4: `61afb16fcd3108924979f571c12f39767d8b7c5098b00b6a33497ad28e09d009`

These IDs resolve to canonical graph shapes in `graphs` and the source catalog.
They share the listed scores, not necessarily their entire degree distributions
or all structural properties. This is evidence that those particular coarse
scores are insufficient; it does not show that size is irrelevant.

## Failure behavior and integrity

Query `06_paired_failures` retains support separately from conditional load/hop
ratios. Cases with no reachable demand do not contribute to those performance
means. Some node failures improve construction support because the remaining
graph and active destination set are smaller. That must not be interpreted as
improved network service: offered demand and physical unreachability matter.

All ten checks in `07_audit` report zero violations: duplicate case/topology/
baseline keys, unmatched SprayPoint cases, undelivered reachable demand, paired
demand mismatch, sampled paths exceeding complete permitted paths, truncated
permitted enumeration, unavailable reachable disjointness scores, and permitted
stretch below one. Imported and independently read Parquet case totals match
2,814,552 records, 106,896,952 delivered flows and 25,076,649 physically unreachable
flows. These checks validate this import and the recorded invariants; they do
not establish an explanatory model.

## Next hypotheses worth testing

1. Investigate ring/frontier geometry on the coarse-score counterexample pair,
   across more routing seeds. This may reveal a more direct construction
   predictor than expansion or a global minimum cut.
2. Test whether extra path diversity reduces hotspots for sparse/asymmetric
   demand, using several traffic/hash seeds and reporting the additional
   hop-capacity cost alongside any gain.
3. Fit size-plus-structure models with graph-level and topology-family-held-out
   validation, then check selected 16–64-node fixtures. Only then assess whether
   size adds explanatory power beyond structural features.

# Small-network analytical dataset

Use **JSONL for canonical research records**, **ClickHouse for interactive SQL**,
and **Parquet for portable, compressed analytical snapshots**. These complement
one another; none requires rerunning the simulator.

The local database is `spraypoint_small_v1` on 127.0.0.1 (HTTP 8123/native 9000).
It was created separately from the existing databases. No existing tables were
modified. The verified source is `target/small-v1` and its checked-in
[manifest](../../docs/sweeps/small-v1/manifest.json).

## Format assessment

The original JSONL is a good **source-of-truth format**: deterministic records,
stable case/graph IDs, exact rationals, explicit unavailable/unsupported states,
and complete reproduction metadata. It is not an efficient flat analytical
schema: many nested arrays, tagged score objects, repeated descriptors, and
graph-checkpoint copies. The 20 GiB directory includes both checkpoints and a
merged observation file; it is not 20 GiB of unique observations.

ClickHouse imports raw JSON through
[JSONAsString](https://clickhouse.com/docs/interfaces/formats/JSONAsString),
retains those records, then materializes typed projections using explicit
[JSON extraction](https://clickhouse.com/docs/sql-reference/functions/json-functions).
No automatic schema inference decides that an unavailable value is zero.

| Table | Rows | Meaning |
| --- | ---: | --- |
| `graphs` | 12,112 | Intact shape, aliases, panel membership and structural scores |
| `topologies` | 18,019 | Intact + failed graph scores, keyed by graph and failure set |
| `cases` | 2,814,552 | Every scheduled case, including unsupported constructions |
| `pairs` | 15,526,306 | Per-endpoint permitted/sample path metrics for successful cases |
| `link_loads` | 17,269,992 | Directional link demand, capacity and utilization |
| `pair_summary` | 745,926 | Within-case endpoint-pair averages, with coverage counts |
| `paired` (view) | 504,624 | SprayPoint cases matched to their SPF/ECMP baseline |

`raw_catalog`, `raw_observations`, `raw_failures`, and `provenance` preserve the
source records and manifest. Typed graph/pair/load tables do not replace those
records: analysis ratios are Float64 approximations, while original numerator,
denominator and availability status remain available in raw JSON.

The analytical Parquet export is at `target/small-v1-parquet/`, approximately
280 MiB for the six physical typed tables. Its `manifest.json` carries original
provenance, schemas, export SQL, row counts, byte sizes and SHA-256 checksums.
Parquet is columnar and ClickHouse supports both
[reading and writing it](https://clickhouse.com/docs/interfaces/formats/Parquet).
It is a suitable interchange format for later DuckDB/Arrow/Python analysis.
Preserve the original JSON or raw ClickHouse tables if exact source values and
full metadata are required; the typed Parquet files intentionally project only
analytical columns. All local `target` artifacts are untracked.

## Reproduce and query

The scripts need only the pinned Python standard library and the running local
ClickHouse HTTP endpoint, not pip-installed database clients. The importer
verifies source checksums and requires a **fresh** `spraypoint_`-prefixed database.
It does not append, overwrite, truncate, or drop a previously existing database.
If interrupted, its partial database is left for inspection; choose a new name
for a fresh import or explicitly repair the incomplete import yourself.

```sh
# Use a NEW database name; spraypoint_small_v1 already contains the verified run.
nix develop -c python analysis/clickhouse/load.py target/small-v1 --database spraypoint_small_v1_copy

# Read-only analysis; choose a new output directory each time.
nix develop -c python analysis/clickhouse/analyze.py target/new-analysis
nix develop -c python analysis/clickhouse/analyze.py target/new-structure --only 04_structural_correlations 10_same_scores_different_support

# Export ordered, ZSTD-compressed snapshots into a new directory.
nix develop -c python analysis/clickhouse/export.py target/new-parquet

clickhouse-client --database spraypoint_small_v1
```

For example, in the SQL client:

```sql
SELECT p, ell, count() AS graph_seed_cases,
       avg(status = 'success') AS construction_support
FROM cases
INNER JOIN graphs USING (graph_id)
WHERE phase = 'construction' AND n = 8 AND p IN (1, 2) AND ell = 1
GROUP BY p, ell
ORDER BY p, ell;
```

The checked-in [queries](queries) cover construction, traffic profiles,
failure behavior, diversity, within-size/edge-count correlations, coarse-score
counterexamples, and integrity checks. The result files embed their SQL.
For construction outcomes, join `cases` with `graphs`. For failure outcomes,
join with `topologies` on **both** `graph_id` and `failures_key`, not only the
intact graph ID.

## Interpretation rules

- `status='success'` means the forwarding construction succeeded. A physically
  disconnected graph can still yield valid state with explicit unreachable
  destinations; that is not a routing failure.
- Unsupported cases have null measurement fields, not zero load/stretch.
  Keep them in construction denominators, exclude them only from explicitly
  success-conditional performance comparisons.
- Every baseline match includes graph, failure set, route seed, traffic pattern,
  and flow-ID count. The source manifest fixes traffic/flow-hash seeds. Do not
  match on p/h/ell: baseline rows use dummy parameters. The baseline key and
  complete matching were independently checked.
- `mean_delivered_hops` describes traced flows. `mean_permitted_stretch` describes
  all FIB-permitted paths, not the flow-sampled stretch distribution. Campaign
  JSON omits individual flow traces; replay an exported case for those.
- `permitted_paths` is exact only when `permitted_complete=true`; disjointness
  likewise has an explicit status and lower bound. All reachable pair scores
  in this particular completed small run were within their budgets.
- Entirely unreachable traffic has no defined average path behavior. Some
  empty Float64 aggregates in `pair_summary` are NaN; nullable metrics are null.
  Require `reachable_pairs>0`/`reachable_demand>0` before path/load-ratio analysis.
- The stock paired analyses first average routing seeds **within each graph**,
  then weight graphs equally. They retain construction coverage separately.
  They do not treat millions of flows or repeated seeds as independent graphs.
- The 130-graph performance panel is deliberately selected and includes named
  fixtures. It is not the complete population of 12,112 graph shapes.
- More paths need not reduce maximum utilization: longer paths consume more
  link capacity. Results concern equal-demand flows, not TCP throughput.
- These results concern the explicit **bounded-small-v1 research policy**, not
  an empirical assessment of AWS's production routing or large-fabric regime.

## Verification performed

- All five principal source-file SHA-256 values match the original manifest.
- Imported case count, uniqueness, measured count and delivered/unreachable flow
  totals match the source run exactly; every case has a matching topology row.
- The audit queries found no duplicate baseline/topology keys, missing baseline
  matches, paired reachable-demand differences, undelivered reachable demand,
  invalid path-count inequalities, or below-one permitted stretch.
- Parquet row counts were independently read using `clickhouse local`. Reading
  the exported case columns reproduced all flow totals and distinct case IDs;
  undefined cuts remained null and disconnected cuts remained zero.
- No Rust tests, VM tests, or simulation campaigns were rerun for this work.

See the [initial findings](../../docs/sweeps/small-v1/clickhouse-findings.md) for
bounded conclusions and the next hypotheses worth testing.

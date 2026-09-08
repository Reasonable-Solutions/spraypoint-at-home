# Initial small-network dataset

The completed `bounded-small-v1` campaign covers all 12,112 connected,
non-isomorphic simple graphs with 2–8 nodes. This is a dataset, not a conclusion
about the suitability of small networks for SprayPoint.

See the [findings highlights](highlights.md) for the conversational summary and
the [next research direction](next-research.md) for the proposed witness-first
investigation of construction and traffic allocation.
The [first witness study](witnesses/README.md) explains the local rejection
mechanism and extends the original four-seed comparison.
The [population obstruction audit](obstruction/README.md) tests that mechanism
across the census and defines construction-slack diagnostics.
The [forced-coverage refinement](coverage/README.md) strengthens the static flag
without recalculating routing or rerunning traffic.
The [parameter response surface](parameters/README.md) returns to the broader
plan: coverage auditing, matched p/h/ℓ contrasts, and common-population path/load
comparisons against both SPF baselines, using existing observations only.
The [fixed-FIB allocation replication](allocation/README.md) now tests the
h × flow-count interaction across additional traffic/hash seeds on that panel.

| Stage | Scheduled | Supported | Unsupported construction |
| --- | ---: | ---: | ---: |
| Construction census | 2,020,152 | 1,723,018 | 297,134 |
| Traffic/failure panel | 794,400 | 745,926 | 48,474 |
| Total | 2,814,552 | 2,468,944 | 345,608 |

Traffic/failure coverage is a 130-graph panel, **not exhaustive across every
census graph and parameter**. It includes 5,907 failed physical graphs and both
SPF baselines. Successful measurement cases delivered 106,896,952 flows;
25,076,649 flows were explicitly physically unreachable. There were no
routing-correctness failures. Unsupported cases have no traffic measurements
and must remain in construction-coverage denominators.

The raw `restored_cases` count is 726,042 restoration-equality comparisons,
including intact/zero-failure cases. It is not a count of distinct recovered
physical failures. Some failures make a previously unsupported construction
supported; those rows correctly have no intact forwarding state to compare.

The complete catalog, graph-failure scores, graph checkpoints and merged JSONL
are local at `target/small-v1/` (approximately 20 GiB including checkpoint copies).
They are intentionally not added to JJ. **Preserve this directory before cleaning
`target`.** The [manifest](manifest.json) records the exact source snapshot,
configuration, coverage, verification and SHA-256 checksums for the principal
dataset files. It contains no runtime timing fields.

[Experiment documentation](../../small-networks.md) defines metric semantics,
sampling, budgets, policy differences and reproduction commands. Catalog routing
uses the canonical dense node labeling; original named generator labelings are
retained in `origins`. Routing is not asserted to be invariant under arbitrary
relabeling with an unchanged hash seed.

## Minimal replay fixture

The [two-router case](two-router-case.json) is exported directly from the campaign.
Both flows deliver in one hop; the topology provides exactly one path per pair.
The [expected result](two-router-result.json) preserves the calculated FIB and full
flow paths:

```sh
nix run .#experiments -- replay docs/sweeps/small-v1/two-router-case.json
```

This fixture uses the explicit research case schema and ℓ=0. It is not an input
for the strict `spraypoint-sim` CLI.

## What this establishes—and what it does not

It establishes reproducible structural and routing observations, explicit
construction rejection, correct forwarding for supported cases, and independent
graph-metric validation. It does not establish that expansion, size, or any other
one feature explains the outcomes. Initial paired load/stretch/diversity queries
are now available in the [ClickHouse findings](clickhouse-findings.md), with a
portable Parquet projection and checked-in query results. Graph-level held-out
analysis and selected larger-network validation remain next research work,
using these observations rather than assuming the answer.

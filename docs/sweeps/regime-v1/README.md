# Structural/size emergence of permutation advantage

Status: **full campaign, exact report replay, artifact verification and Parquet
export completed on 2026-09-22**. The report and analytical tables are local at
`target/regime-v1/`. A [recorded verification adapter](../../../experiments/verification/README.md)
corrected integer-versus-string distance-histogram key ordering without changing
scores, reports or frozen sources. The [2026-09-25 findings synthesis](../findings-v1/README.md)
now summarizes the primary regime result alongside the earlier studies and
bounded n8 traffic follow-ups; it is not an exhaustive interpretation of every
larger-stratum control. This is a multi-day
offline research run, not a VM/dataplane experiment or an AWS performance claim.

The [n8/d4 traffic-control reading](../n8-controls-v1/README.md) now records a
strong traffic-granularity caveat: uniform permutation demand reverses the
intact anchor advantage, while sixteen equal flows strengthen it under skewed
demand. This is a descriptive aliased small-graph panel, not a robustness claim.

## Frozen question and design

Where can a parameter tuple selected without validation outcomes reduce mean
maximum directional utilization by at least 5% relative to SPF-ECMP, consistently
across held-out graphs, routing seeds, workloads and selected failures?

The checked-in protocol is `analysis/regime-v1.json`. The runner is
`analysis/regime_campaign.py`; its companion protocol/statistics/analysis modules
keep generation, discovery-only selection and validation separate.

| Axis | Declared values |
| --- | --- |
| Routers | 8, 12, 16, 24, 32, 48, 64, 128, 256 |
| Degree | 3, 4, 6, 8 where feasible |
| Structure | Short-switch, long-switch, weakly modular, moderately modular |
| Graph slots | Four discovery and four validation lineages per feasible cell |
| Parameters | p,h in unique {1,2,min(4,d),d}; ℓ=0,1,2,3,automatic |
| Routing seeds | Four per cohort; discovery/validation namespaces disjoint |
| Workloads | Four joint cyclic-permutation/heavy-pair assignments per cohort |
| Primary flows | Four equal flows/pair, 80% demand on approximately 20% of pairs |
| Realizations | 128 actual-hash and 128 independent-reference draws per workload |
| States | Intact, edge-after, node-matched-before, node-after |

The nominal upper bound is **983,040,000 primary SprayPoint realizations** before
construction failures and identical-FIB reuse, plus baselines and controls. It is
not a promise that every requested graph slot is a distinct shape.

The frozen catalog contains 1,120 requested slots, 1,040 successfully generated
graphs and 950 distinct shapes. Infeasible slots and cross-cohort aliases remain
explicit in the catalog; generated count is not independent validation coverage.

The two switch treatments are prefixes of one connected degree-preserving
proposal chain: floor(m/4) and 8m proposals. Modular pairs share two regular
halves and have 2 or max(2,2·ceil(n·d/32)) crossing links without changing degrees.
Equal halves must be feasible. The generator is explicitly nonuniform; treatment
names do not assert achieved expansion or random-regular uniformity.

One graph-generation attempt is frozen per lineage, with fixed internal proposal
budgets. Infeasibility, aliases and replication shortfalls are retained, never
replaced according to routing outcomes. Nauty identifies duplicate shapes.
Related variants stay in the same cohort; a validation lineage intersecting
discovery or the recorded historical fixture blacklist is not held-out eligible.
The historical blacklist covers the archived `*/graphs/*.json[.gz]` fixtures,
not every historical experiment. Small populations may have no independently
replicated validation cell; those cells cannot earn a robustness claim.

All links have capacity 1000, cost 1; every router has a host. Failures are chosen
by seeded ranking among physically connectivity-preserving edge/node targets.
Disconnecting exclusions are recorded. Removing a node removes its incident
traffic from both matched states without renormalization. Design degree and
parameters remain fixed after failure. This is not exhaustive failure coverage.

## Selection, controls and interpretation

Discovery selection requires complete construction/delivery support, then
minimizes the worst-state empirical 95th percentile of mean-peak ratios. Ties
within relative 1e-9 use the canonical parameter-key lexical order. No validation
results or favorable routing seeds can select a tuple. This identifies the best
**tested** tuple, not a globally optimal parameterization.

Validation reports the selected tuple and fixed (2,2,1) anchor. A region is robust
only if every requested independent validation graph and every routing/workload
cell supports forwarding, and all simultaneous one-sided 95% bootstrap upper
bounds on the ratio are <=0.95. The 2,000-resample paired hash-block bootstrap
resamples the same columns across related cases. It is conditional Monte Carlo
uncertainty on the fixed panel, not a population guarantee or a causal size test.
Unsupported, incomplete, mixed and inconclusive regions remain explicit.

The full parameter surface remains available. On validation graphs, the selected
tuple and anchor additionally get uniform pair demand, general derangements,
sixteen equal flows/pair and four-flow elephant controls. General derangements
are a separately versioned generator; the old single-cycle permutation semantics
are unchanged. Both SPF-ECMP and SPF-single controls remain in the raw job archive.

Two routers, the four-router diamond, ring, complete graphs and small Clos are
separate descriptive reference cases at (1,1,0)/(2,2,1). The prior tiny census is
recorded as provenance/context, not relabeled as new validation observations.

Primary performance uses `bounded-small-v1`; strict support, errors and matching
FIB digests are also archived. Automatic ℓ with p=1 is a declared invalid design
exclusion, not an attempted case; strict ℓ=0 reports Invalid. Shortened fanout,
achieved destination levels and other calculator diagnostics remain intact.
There is no SPF fallback or weight optimization.

Graph scores reuse the standalone Rust library: exact expansion through n=16,
budget-tagged disjoint-path/other scores, and routing-independent supplemental
overlap/residual profiles and checked numerical spectral values through n=256.
Spectral sweep cuts are witnessed upper bounds, not exact expansion. Predictive
comparisons use fixed alpha=1 ridge fits with discovery-only standardization:
size/degree, structure/degree and combined features, with identical parameter
controls. Held-out error is averaged within lineages before aggregation; density
is not entered alongside size and degree. These are supported-case associations.

## Execution and recovery

From the repository root:

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/regime_campaign.py plan target/regime-v1
nix develop -c python analysis/regime_campaign.py all target/regime-v1
```

`plan` requires a new directory. `all` runs estimate → discovery → select →
validation → controls → references → analyze → check → export. Each phase is
also an individual command. Use `discovery --limit-jobs N` for an intentional
partial run, then resume without the limit. `--workers 1` or `--workers 2`
changes scheduling, not canonical scientific data. The default is two workers;
numerical libraries use one thread. Do not run competing coordinators for one
campaign directory.

The local service for the full run is `spraypoint-regime-v1.service`:

It runs with two workers, a two-CPU quota and nice level 10. The initial launch
was verified active, with the pipeline entering its 80-job calibration stage.

```sh
systemctl --user status spraypoint-regime-v1.service
journalctl --user -u spraypoint-regime-v1.service -n 30 --no-pager
nix develop -c python analysis/regime_campaign.py status target/regime-v1
```

The campaign copies its calculator binary into `bin/`. Current implementation
and input identities are checked at phase entry; subsequent source changes cause
a stop rather than silently mixing implementations. Keep the frozen source
available for a later resume. A stopped worker leaves only completed immutable
checkpoints and disposable `.partial-*` files. Operational timing is isolated
under `operations/` and is excluded from canonical verification.

`estimate` measures predetermined discovery representatives at the smallest,
near-64 and largest sizes. Those jobs are reused. Its elapsed time and artifact
growth are calibration evidence, not a reliable full-grid ETA: unsupported
construction, alias reuse and failure-state costs differ.

## Artifacts and verification

Large artifacts stay beneath `target/regime-v1`, outside JJ auto-snapshotting:

- Frozen protocol/catalog, lineage and shape aliases, source hashes and binary.
- Construction summaries with strict/bounded evidence; deterministic traffic inputs.
- Content-addressed measurements with exact raw peak/capacity, hop work and full
  load-vector digests. Full FIBs and load vectors are reconstructible, not repeated
  for every parameter alias.
- Parameter surfaces, selected/anchor region classifications, transfer/reference
  tables, feature comparisons and typed Parquet projections.
- Compressed verification manifest. `check` rebuilds reports from archived draws,
  rechecks supplemental features and artifact integrity without rerunning traffic.

The shared measurement payload deliberately excludes request-specific case
labels: otherwise two equivalent parameter jobs could archive whichever label
won a worker race. Each job still names its own construction and exact workloads.
`replay-job --job SHA256` reconstructs the actual request and checks an exact
realization replay; it is separate from the archive-only `check` command.

Completed local validation:

- Eleven focused Rust tests passed, including legacy realization/weight override,
  scalar/batch byte equivalence, exact large integers, controlled graphs and
  general permutations.
- Eight Python protocol/statistics tests and the pinned Nix `regime` check passed.
- The final smoke pipeline completed all phases, including reference failures,
  report replay and Parquet export.
- An interrupted one-worker run resumed with two workers produced **1,487
  scientific data artifacts and five reports byte-identical** to the uninterrupted
  run. This is a machinery result, not a regime finding.
- Exact replay of smoke job
  `001798963272e1fa7f8fd190f3750a7a8abb2cee8fefd4028cddcc291dff0169`
  passed, as did repeating Parquet export into the existing output directory.

Smoke evidence remains in `target/regime-smoke-final`. Implementation work was
based on JJ change `onwlvzly`, revision `cb122668`; the campaign records source and
binary content hashes because that working change also contains earlier work.

The full scientific experiment is not complete until all declared phases,
coverage accounting and final verification have finished. No VM tests, database
writes or changes to the existing allocation optimizers were required.

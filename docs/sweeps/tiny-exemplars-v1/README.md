# Tiny-graph exemplars: construction, parameters and traffic

Completed 2026-09-25 using existing `small-v1` observations only. **No routing
calculations, traffic simulations, VM tests or database mutations were run.**
Seven exact graph fixtures cover eight descriptive roles: winner, loser,
traffic reversal, degree-capped winner, eight-node low-link winner, two-router
reference, and the previously preserved construction witness pair.

This is an explanatory case collection, **not a new holdout, a representative
population sample, a recommended network design, or a claim about strict-paper
SprayPoint**. All results use `bounded-small-v1`.

## Selection and provenance

The extractor validates the cached parameter-surface input hashes against the
original `small-v1` manifest, validates all **85,560 intact measurement rows**,
checks the complete schedule and **4,508 construction fingerprints**, and pairs
each successful case with both SPF-ECMP and SPF-single using graph, routing seed,
traffic model and flow count. Unsupported cases remain explicit; missing
performance is null, never zero.

Descriptive ranking fixes `(p,h,ell)=(2,2,1)` and 16 IDs per pair. Candidates must
support all four seeds for all three traffic models. **112 graphs** pass that
screen. Among them, 44 have a mean permutation peak ratio below one; all 112
have an all-pairs ratio above one. These are counts conditional on the selected
traffic panel and complete-support screen, not counts over the 12,112-graph census.

The selection rules and candidate counts are recorded in [report.json](report.json):

- Minimum mean permutation/ECMP peak ratio.
- Maximum mean all-pairs/ECMP peak ratio.
- Maximum all-pairs-minus-permutation ratio gap, requiring opposite win/loss signs.
- Minimum permutation ratio with mean degree <=4.
- Minimum permutation ratio at exactly eight nodes with at most 16 links.
- Fixed two-router reference and existing low/high construction witnesses.

Graph ID breaks ties. The complete eight-node graph fills both the permutation
winner and traffic-reversal roles. The degree-cap rule selected K5: it has degree
four but **100% density**. The explicit eight-node screen was added after seeing
that result; this refinement is recorded, not presented as preregistered.

The source campaign uses routing seeds `[0,1,42,72555]`, traffic seed 909 and
flow-hash seed 271828, with one and sixteen equal flows per endpoint pair. The
same flow-hash seed is used across routing seeds: four routing trials are **not
four independent demand placements or hash realizations**. For several examples
below, all four numerical outcomes coincide.

## Main traffic contrast

Ratios below one mean less peak **directional link utilization** than paired
SPF-ECMP. These are arithmetic means of per-seed ratios on intact graphs, not
throughput gains. Total demand is normalized by the source campaign, and each
baseline comparison uses identical offered traffic.

| Fixture | Nodes / links | Permutation, 1 ID | Permutation, 16 IDs | All-pairs, 16 IDs | Hub, 16 IDs |
| --- | --- | ---: | ---: | ---: | ---: |
| Two-router reference | 2 / 1 | 1.000 | 1.000 | 1.000 | 1.000 |
| Complete K5 | 5 / 10 | 2.000 | **0.688** | **2.125** | 1.250 |
| Complete K7 | 7 / 21 | 2.000 | **0.688** | **2.938** | 1.375 |
| Complete K8 | 8 / 28 | 2.000 | **0.500** | **2.813** | 1.500 |
| Irregular low-link witness | 8 / 10 | **0.667** | **0.854** | **1.140** | 1.000 |

The main settings are `(2,2,1)`; the two-router reference uses `(1,1,0)` because
its maximum degree is one.

**The strongest winner is also a strong counterexample to topology-only
applicability.** K8 halves permutation peak load at sixteen IDs but increases
all-pairs peak load by about 181%. With one ID per pair, even its permutation
case is twice the ECMP peak. On this complete graph, the measured mean-hop ratio
is about 1.88 for permutation/16 and 1.85 for all-pairs/16. Its useful detours for
one demand matrix are extra work for another; this is a mechanistic interpretation
of the archived path/load measurements, not a separately proved causal model.

These are not the newer regime campaign's traffic treatments. That campaign's
primary workload has four equal flows per pair and skewed pair demand, uses
different seeds and includes failure states. Do not combine these percentages
with the newer n8/d4 percentages or interpret them as replications.

### A sparse-looking winner is not automatically a resilient fabric

The eight-node/ten-link fixture has degree distribution `{1:2,2:2,3:2,4:2}`,
diameter 4, and edge **and** vertex connectivity 1. It shows a permutation
benefit but contains single-component failure vulnerabilities. It is neither
regular degree four nor the n8/d4 long-switch case discussed in the regime run.
Its all-pairs mean-hop ratio is about 1.35 and its permutation/16 ratio about
1.23: more hop work can coexist with a lower peak on a selected matrix.

## Parameter sensitivity, without changing support denominators

Each graph's `sensitivity.json` contains **every available intact treatment**,
not only the ranking anchor, with requested/supported/unsupported seed lists,
both baselines, path metrics and matched-anchor peak comparisons. Parameter
comparisons use only seeds successful in both treatments; the full support lists
remain alongside them.

- K5, K7 and K8 have the same peak ratios across their measured p/h/depth grid
  for each traffic/flow-count setting. The dramatic contrast above is not rescued
  by picking another tested tuple. This is a finding for these complete fixtures,
  not a theorem about parameter irrelevance elsewhere.
- On the irregular 8/10 fixture at p=2, ell=1, increasing h=1 to h=2 changes the
  permutation/16 ratio from **0.8598 to 0.8537**; h=4 gives the same 0.8537.
  Its best supported measured all-pairs/16 ratio remains **1.1401**.
- The two-router reference stays at ratio 1 across its available treatments.

## Construction failure is a separate axis

The existing low/high witnesses both have eight nodes and eight edges. Their
original `(1,1,1)` outcomes are **0/4 versus 4/4 supported seeds**. At `(2,1,1)`,
both support all four original seeds. These are finite observed outcomes, not
zero/one construction probabilities. The earlier extended study found 60/256
successful seeds for the low witness, so it is not impossible to construct.

The [previous trace study](../small-v1/witnesses/README.md) explains the rejecting
ring/attachment choices. Full degree distributions distinguish the witnesses,
even though several original coarse scores agree. That mechanism and the
archived construction surfaces are retained here; there are **no old traffic
measurements for either graph**. Do not infer a performance win from construction
success. Their sensitivity arrays are deliberately empty.

## Exact fixtures and replay inputs

IDs below are prefixes for readability; links contain the complete content IDs.
Each folder includes the full canonical graph, graph6 shape, original graph
scores, construction census prefix, compact measurements, parameter sensitivity,
one archived representative observation and a self-contained research case.

| Role | Fixture |
| --- | --- |
| Two-router | [129f26b5](graphs/129f26b50977ac899e18fc36c159e6875395e972aa74d1746cfbf195a99d4fef/catalog.json) |
| Eight-node low-link | [1dcf7aa4](graphs/1dcf7aa4d11d371384fc9b6a33b36852d755df18167884a546fda926e88129e7/catalog.json) |
| K8 winner/reversal | [3d23a3f0](graphs/3d23a3f0f24d4ffb0e510175e7d172fabb12a4554c1ae1e9001b1b61aac67a6c/catalog.json) |
| K5 degree-capped | [5b11ca90](graphs/5b11ca90b804927d8998ac0cc570449fe10ee8a047b026f21643972a55920fec/catalog.json) |
| Construction counterpart | [61afb16f](graphs/61afb16fcd3108924979f571c12f39767d8b7c5098b00b6a33497ad28e09d009/catalog.json) |
| K7 all-pairs loser | [7d6eba60](graphs/7d6eba60f3ed9c7562c0b64b1df3440e1bd6c0544c274cbc3c78865b255bd437/catalog.json) |
| Construction failure | [a6b84089](graphs/a6b8408929c89117d2b64319d36117de6cd37eb0d1c6c4f4084e34d92581e734/catalog.json) |

Representative cases use routing seed 0, not the best-performing seed. Cases were
exported with the existing Rust `export-case` builder and checked against their
archived graph/parameter/seed/failure schedule; exporting does not calculate
routes. The binary digest and original task index/case ID are recorded. The
exported cases have **not** been rerun as new experiments in this study.

## Actual coverage gaps and the next bounded work

1. **The old traffic panel contains none of the six regular n8/d4 graph shapes.**
   All six appear in the construction census, but have `deep=0` in the verified
   cached graph table. Thus the old all-pairs/hub measurements cannot confirm or
   refute the newer n8/d4 permutation benefit. First inspect the newer campaign's
   already-calculated traffic controls. Then, if needed, add matched all-pairs/hub
   measurements on fixed n8/d4 fixtures rather than repeat a population sweep.
2. **Flow-count and realization transfer:** these tiny observations use only
   1/16 IDs and one traffic/hash-seed pair. The K8 reversal motivates a small
   fixed-fixture study at intermediate counts with independent mappings and
   hashes; it does not justify an immediate full Cartesian product.
3. **Construction witnesses lack traffic observations**, and deeper/intermediate
   parameter traffic is absent from the old panel. Fill these only for a
   specific construction-to-performance question. Existing failure measurements
   also remain separate: this extraction is intact-only, not a failure audit.

The eligible-case screen and outcome-selected exemplars must not become a new
"independent" validation population. Heterogeneous capacities, flowlets, queueing,
TCP behavior and hardware throughput remain outside this archive.

## Reproduction and verification

```sh
nix develop -c python -m unittest discover -s experiments/tiny-exemplars -p 'test_*.py' -v
nix develop -c python experiments/tiny-exemplars/exemplars.py target/tiny-exemplars-new
nix develop -c python experiments/tiny-exemplars/check.py target/tiny-exemplars-new --compare docs/sweeps/tiny-exemplars-v1
```

Use a fresh output directory. The local source dataset and parameter-surface
cache are required; no ClickHouse connection is needed. A future explicit packet
or route replay can consume a selected `graphs/<id>/case.json` using the research
`spraypoint-experiments replay` command, not the strict simulator CLI.

Eight focused tests passed, including artifact tampering, unsupported/missing/duplicate seed handling,
paired baseline demands, common-success parameter comparisons, deterministic
selection and degree-versus-density separation. The archive checker reproduced
all sensitivities exactly. Two separate extractions produced **43 data files
byte-identically**, covering seven graphs and **2,880 compact measurement rows**.
The [manifest](manifest.json) hashes the data, and the
[check receipt](../../../experiments/tiny-exemplars/verification.json) records
exact replay and cross-process identity. Ruff lint/format checks passed.

The previous regime campaign separately completed exact report replay, verification
of 2,926,835 artifacts and Parquet export on 2026-09-22 at 13:45 CEST. That does
not turn these outcome-selected tiny examples into held-out evidence.

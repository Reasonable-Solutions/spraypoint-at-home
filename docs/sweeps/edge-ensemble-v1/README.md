# Traffic-weighted edge ensembles: capacity cost versus concentration

Completed 2026-09-08, following the [16–64-router allocation study](../allocation-scale-v1/README.md).
This explains the all-pairs/permutation contrast on the selected degree-6 graphs
under an explicit idealized allocation model, not a universal topology predictor
or measured hardware throughput.

## Findings

For the six regular degree-6 fixtures, SprayPoint `(p,h,ℓ)=(2,2,1)` spends about
**61% more total link capacity** than ECMP under both all-pairs and permutation
traffic. What changes is how concentrated that work is:

| Traffic | Capacity-cost ratio | Concentration ratio | Expected peak ratio | Measured peak ratio, 1 ID/pair | Measured peak ratio, 16 IDs/pair |
|---|---:|---:|---:|---:|---:|
| All-pairs | 1.612 | 1.017 | 1.639 | 1.668 | 1.618 |
| Hub | 1.606 | 0.748 | 1.201 | 1.331 | 1.202 |
| Permutation | 1.606 | 0.450 | 0.722 | 1.495 | 0.832 |

Ratios are SprayPoint / ECMP: average matched cases within each graph, then give
each graph equal weight. Below one means less cost, concentration or peak load.
Products of these separately averaged arithmetic means need not equal the mean
product. The report also includes graph-balanced geometric means, which preserve
the multiplicative identities defined below.

All-pairs gets essentially no expected concentration benefit, so the extra
path-length/capacity cost drives its loss. Permutation reduces concentration by
about 55%, enough to offset that cost: expected peak load falls about 28%.
At 16 flow IDs per pair, measured peak load falls about 17%. Finite-flow/hash
realization **erodes**, rather than creates, this expected advantage. At only
one ID per pair it reverses the advantage entirely.

For permutation, measured peak / expected peak is 2.509 for SprayPoint versus
1.262 for ECMP at one ID, and 1.182 versus 1.022 at 16 IDs. This realization
gap includes possible mismatch between the independent-choice model and the
actual deterministic hash; it is not necessarily all sampling variance.

The three bridged controls have expected peak ratios 1.026 for all-pairs and
1.040 for permutation; measured 16-ID ratios are 1.028 and 1.042. Every supported
h=2 all-pairs/permutation profile has a peak-load edge on the cross-half bridge.
More internal paths cannot remove that physical cut. The 16-router bridge
supports only two of four routing seeds; its averages are conditional on support.

## Scope and controls

Selection was outcome-independent within the existing panel: all six regular
degree-6 graphs (n=16/32/64, generator seeds 42/72555), plus all three bridged
degree-4 controls (n=16/32/64, generator seed 42). Routing seeds are
0/1/42/72555; p=2, ℓ=1, h=1/2, policy `bounded-small-v1`. Both `spf_ecmp` and
`spf_single` baselines remain in the report.

Total offered demand is normalized to n. All-pairs uses traffic seed 909;
seeded cyclic permutation and bidirectional seeded hub use 909–912. Saved actual
measurements use hash seeds 271828–271831 and 1/16 IDs per pair, subdividing the
same demand. One-ID flow assignments are not generally nested subsets of the
16-ID assignments.

The run produced 1,296 expected profiles, 1,260 supported, and joined 10,368
SprayPoint/baseline comparisons to saved measurements. There were 144 routing
calculation attempts, not one per profile. No new flow simulations, VM tests,
database writes or routing/dataplane changes were required.

## Model and definitions

`spraypoint-experiments edge-ensemble REQUEST.json` interprets the existing
calculator's declarative FIB, not a second routing algorithm. Each next-hop
probability is installed weight / total group weight. Initial forwarding uses
Spray context, subsequent hops Pointing. Complete paths are **not** uniformly
weighted: their probabilities multiply the branching probabilities. Memoized
expected traversal counts avoid exhaustive complete-path enumeration.

`independent-weighted-nexthop-v1` assumes independent choices at forwarding
decisions. It is neither the exact expectation over deterministic hash seeds
nor optimal path allocation. Version 1 accepts only intact graphs and positive
non-self demand. For directed edge e, pair k, demand dₖ and capacity Cₑ:

- qₖₑ: expected number of traversals of e by pair k.
- Lₑ = Σₖ dₖqₖₑ: expected edge demand, or traffic-weighted forwarding
  betweenness. Count traversals, not merely path membership.
- Uₑ = Lₑ/Cₑ: directional utilization. Opposite directions are separate
  resources; unused directions remain in the output.
- W = Σₑ Lₑ: total link demand, equal to offered demand times demand-weighted
  mean hops. This is capacity work, not concentration.
- μ = W/Σₑ Cₑ: capacity-weighted mean utilization.
- K = maxₑ Uₑ/μ: peak-to-mean concentration. With uniform capacities this is
  ordinary peak-to-mean across all directed edges.
- Variance = Σₑ Cₑ(Uₑ−μ)²/Σₑ Cₑ: squared-utilization units, not normalized
  for mean load; K separates cost from shape.

Each edge also records its top five pair contributors and shares, Σₖ uₖₑ²,
and Σₖ<ⱼ uₖₑuⱼₑ, where uₖₑ=dₖqₖₑ/Cₑ. Thus Uₑ² splits into within-pair
squares plus twice the cross-pair products. This is demand-weighted overlap of
expected occupancy, **not** packet covariance or a disjoint-path count.

`effective_pairs = Uₑ²/Σₖ uₖₑ²` is inverse concentration of pair contributions
on that edge, null when unused. Large values are not automatically good: many
pairs can share an overloaded link. Raw overlap and effective-pair counts depend
on the number and weights of pairs, so are not universal quality scores.

On the same physical graph, per-case identities separate the mechanisms:

```text
expected peak ratio = (W_spray / W_baseline) × (K_spray / K_baseline)
measured peak ratio = capacity-cost ratio × concentration ratio × realization factor
realization factor  = measured peak ratio / expected peak ratio
```

The peak of expected edge loads is **not** the expected maximum realized load.

## Inspect an actual hotspot

Four complete edge profiles share the same 64-router degree-6 graph,
generator/routing seed 42 and traffic seed 909:

- [SprayPoint permutation](examples/spraypoint-permutation.json) peaks at
  14→17 with load 1.5 and effective pair count 4.63; the largest
  pair, 16→17, contributes 0.5833 (38.9%).
- [ECMP permutation](examples/spf_ecmp-permutation.json) peaks at 42→18 with
  load 2.1667. Three pairs contribute 1, 2/3 and 1/2, effective count 2.77.
  Its peak-to-mean is 5.104 versus SprayPoint's 2.349, despite SprayPoint using
  total link demand 245.25 versus 163.
- [SprayPoint all-pairs](examples/spraypoint-all-pairs.json) uses total link
  demand 246.254 and peaks at 1.0132, versus 156.540 and 0.6039 for
  [ECMP all-pairs](examples/spf_ecmp-all-pairs.json). Peak-to-mean is 1.580
  versus 1.481: no concentration saving pays for the extra work.

These are explanatory examples, not an independently sampled extra cohort.
All directed edges, including zeros, are available for inspection.

## Reproduction and artifacts

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/edge_ensemble.py run target/new-ensemble
nix develop -c python analysis/edge_ensemble.py analyze target/new-ensemble --result target/new-ensemble/report.json
nix develop -c python analysis/check_ensemble_reference.py target/new-ensemble
```

Default measured source: `target/allocation-scale-v1`; relocate with `--source`.
The comparison needs that original dataset. For just an expected profile shard,
extract one request from [requests.json](requests.json) and pass it to
`edge-ensemble`; old traffic measurements are not needed. Use fresh output paths.
`run` resumes verified checkpoints only with unchanged source/binary; partial or
error files are retained. Analysis never reruns traffic.

Local `target/edge-ensemble-v1/` is approximately 114 MiB including analysis
replay: nine profile shards, exact requests, markers, report and all-profile
top-three hotspots. Preserve before cleaning `target`. Prior measurements did
not retain complete actual per-edge vectors; this analysis joins their actual
peak scalars, not invented per-edge measurements.

[plan.json](plan.json) pins source/binary identity, JJ revision, selection and
input hashes. [report.json](report.json) contains all cohort/size/h/baseline/
traffic/flow-count summaries and shard checksums. [verification.json](verification.json)
records integrity and tests. All nine requests and four illustrative full-edge
profiles are retained here.

Four Rust tests (including 32 property cases), four Python tests, clippy with
warnings denied and format/lint checks passed. Independent exact Fraction
full-path enumeration checked eight 16-router profiles and 4,859 paths; maximum
absolute edge-demand error was 6.7e-16. A separate process reproduced one full
144-profile shard byte-for-byte. Report/hotspot analysis replay is byte-identical;
archived examples match their source rows.

## Limits and next experiment

These are bounded-small-policy fixed-parameter observations, not AWS behavior
or a general size-effect estimate. Four routing/hash seeds and a few traffic
matrices do not establish a population distribution. The decomposition diagnoses
these cases but does not predict unseen graphs from topology alone. Broader ℓ
sweeps, failure ensembles and controlled size effects remain untested here.

The [held-out graph/count validation](../ensemble-holdout-v1/README.md) is now
complete: six new degree-6 graphs and 1/2/4/8/16 IDs per pair. It retains the
aggregate contrast but quantifies weak thin-flow prediction and exceptions.
Optimal allocation over permitted paths, if added later, must be labeled an
analytical bound rather than existing dataplane behavior.

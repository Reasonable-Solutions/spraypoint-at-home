# Population obstruction audit and construction slack

This extends the witness mechanism to **all 12,112 connected simple graph shapes
with 2–8 nodes**, at `(p,h,ℓ)=(1,1,1)` under `bounded-small-v1`, using the four
original routing seeds. It is not a traffic experiment or an AWS performance
claim. No forwarding behavior was changed.

The [report](report.json) preserves provenance, checksums, counts, fixed risk
definitions' results and counterexamples. Per-graph profiles and per-trial slack
remain in `target/obstruction-v1-slack/audit.jsonl`; the matching original
ClickHouse rows and their SQL are in that directory's `baselines.json`. These
new diagnostic columns have **not** been added to the existing ClickHouse tables
or Parquet export. Preserve the local audit before cleaning `target`.

## Result: the mechanism generalizes, the predictor is still weak

- **48,448** construction trials: **26,596 supported**, **21,852 rejected**.
- Every result and successful FIB digest matches the existing campaign.
- Every rejected trace selects a nonempty union of whole components in the
  residual graph, leaving other components outside and no inner-ring target.
- Independent NetworkX 3.6.1 checks match all **95,716** destination-local graph
  profiles, including component membership, distances and boundary neighbors.

The structural risk rules were defined from the witness mechanism, not fitted
to population outcomes. Excluding the two original witnesses leaves 12,110
graphs; a positive outcome label means at least one rejection on the four seeds.

| Topology-only flag | Flagged, observed failure | Flagged, no observed failure | Unflagged, observed failure | Unflagged, no observed failure |
| --- | ---: | ---: | ---: | ---: |
| Has a leaf | 3,548 | 537 | 4,254 | 3,771 |
| Some closed-neighborhood deletion is disconnected | 7,802 | 3,117 | 0 | 1,191 |
| Small shallow-component choice risk | 7,802 | 2,990 | 0 | 1,318 |

The refined flag catches all observed failing graphs, but only about **72.3%**
of flagged graphs have a rejection in these four seeds. It certifies absence of
this specific necessary condition on only 1,318/12,110 graphs. Thus it is a
necessary-condition filter, not a sufficient classifier, rejection probability,
or general suitability score. Excluding the witnesses is not a claim of a
pristine statistical holdout; this is a fixed mechanistic audit of a previously
explored census.

Leaves are not necessary: **4,254 of the 8,025 leafless graphs** outside the pair
have an observed rejection. These results extend beyond the original unicyclic
witnesses: trees and multicyclic graphs also exhibit the obstruction.

## Topology-only definitions and necessary-condition argument

For destination d, let N[d] contain d and its immediate neighbors. Let
R = G − N[d], restricted to d's original connected component. The standalone
graph library records R's connected components, their original distance
histograms, and each neighbor's candidate edges into R. It contains no routing
or SprayPoint dependency.

At p=1 and ℓ=1, the actual calculator selects W1 from distance-two vertices,
at most one per parent with eligible candidates. The inner ring is precisely
the external vertex boundary of W1 inside R. Consequently, if that boundary
is empty, W1 must be a union of whole components of R. If outer routers remain,
at least one component is unselected: R must be disconnected.

Let k be the number of parents with nonempty candidate sets. Any fully selected
component must have at most k vertices and contain only distance-two vertices.
The refined flag asks whether R is disconnected and every active parent has at
least one neighbor in the union of such small, shallow components. An actual
obstruction necessarily satisfies that test, but the converse need not hold:
choices might not complete components, or might cover all of R and leave no
outer routers.

Bounded empty-frontier stopping is treated separately: it retains W0, not an
empty W1 subset. No obstruction was silently inferred from that case. The
necessary-condition argument and flag here are **restricted to p=1, ℓ=1**;
extending them to additional levels or fanout needs a new analysis.

## Defining construction slack without implying one-to-one attachment

Let I be the actual inner ring and O the outer routers requiring attachment.
The audit records these post-construction diagnostics for each reached
destination:

| Field | Definition | Interpretation |
| --- | --- | --- |
| `inner_candidates` | \|I\| | Available inner-ring target routers |
| `residual_requiring_attachment` | \|O\| | Outer routers, not offered traffic demand |
| `inner_outer_balance` | \|I\| − \|O\| | Proposed count balance; not a capacity deficit |
| `inner_nonempty_margin` | \|I\| − 1 when O is nonempty; otherwise null | Margin to the nonempty-inner requirement; zero suffices for this condition |
| `waypoint_choice_slack[parent]` | Eligible waypoint candidates − p | Choice surplus; negative means bounded-policy shortening |

Inner targets are reusable: one inner router can serve several outer routers.
There is no one-inner-per-outer requirement. In the population audit there are
**20,855 reached destination constructions with negative balance that did not
reject**, alongside 21,852 negative-balance rejections. There are also 93,620
reached non-rejected destinations with at least one shortened parent. Neither
negative measure alone implies failure under the bounded policy.

These counts cover **306,575 reached destinations**. Whole-graph calculation
stops at its first rejection, so later destinations are censored. A reached,
non-rejected destination is not a claim that its entire graph/seed trial
succeeded. No success probability or population-wide destination prevalence is
estimated from the censored counts. These slack fields are construction
diagnostics, not inputs to the topology-only risk evaluation.

A capacity- or traffic-weighted slack measure would require a separate allocation
model; subtracting router counts cannot establish capacity headroom.

## Preserved counterexamples

- [K2,3 case](leafless_failure-case.json): a five-node, six-edge graph with no
  leaves that rejects. Its [catalog record](leafless_failure-catalog.json)
  preserves graph identity and original scores.
- [P5 case](risk_without_observed_failure-case.json): the five-node path is
  flagged by the refined necessary condition, but constructs on every tested
  seed. Its parents have at most one eligible candidate, so the choices in this
  profile are seed-independent. This is a genuine insufficiency of the flag,
  not merely a rare failure missed by four seeds.
- [Negative-balance case](negative_balance-case.json): seed 0, destination 2
  has one inner target and two outer routers (balance −1) without rejecting.

The first two are selected by minimum (n, m, graph ID) among qualifying census
records outside the witness pair. Selection is for explanation/regression only;
the flags were not tuned against these examples.

## Reproduce and verify

```sh
nix develop -c cargo build --release -p spraypoint-experiments
# Requires the existing local ClickHouse baseline and a fresh output directory.
nix develop -c python analysis/obstruction.py target/new-obstruction-audit
nix develop -c python analysis/check_neighborhood_reference.py target/small-v1/catalog.jsonl target/new-obstruction-audit/audit.jsonl

nix develop -c cargo run -p spraypoint-experiments -- trace docs/sweeps/small-v1/obstruction/leafless_failure-case.json
nix develop -c cargo test -p spraypoint-graph --test neighborhood
nix develop -c cargo test -p spraypoint-experiments --test obstruction
```

Focused tests cover hand-verifiable graphs, relabeling invariance, agreement with
physical graph deletion, generated necessary-condition checks, negative-slack
successes, and the preserved counterexamples. Python checks reject baseline
mismatches/incomplete coverage and keep negative balance separate from rejection.
Ruff and focused Clippy pass. No traffic campaign or VM suite was run.

Next: tighten the static filter by asking whether a residual component can
actually be left unselected while every parent makes its required choice. P5
shows why this matters: its two residual components are both forced. Then test
generalization across p and ℓ rather than assuming this one-level condition
explains all parameter regimes.

Update: the [forced-coverage refinement](../coverage/README.md) now tests
component avoidability using these saved profiles. It removes 2,296 flags on
observed-success graphs without missing an archived rejection; collective
coverage and parameter generalization remain next steps.

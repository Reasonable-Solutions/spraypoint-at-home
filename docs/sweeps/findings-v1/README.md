# SprayPoint outside its asymptotic regime: consolidated findings

Evidence cut: **2026-09-25**, after the completed structural/size campaign and
matched n8/d4 permutation, flow-count, all-pairs and hub follow-ups.

## Main answer

The experiments support a conditional account of SprayPoint's usefulness, not
a universal minimum network size or a topology-only suitability score:

1. **Construction viability** depends on topology, parameters and seeded choices.
2. **Useful expected allocation** depends on how the permitted paths and their
   weights distribute a particular demand matrix, relative to their extra
   capacity cost.
3. **Realized performance** additionally depends on flow granularity and placement.

Small networks can show substantial benefits, but the same graph and FIB can
also lose when traffic changes. Finer flows can recover a favorable expected
allocation; they need not rescue an unfavorable one. That distinction is the
clearest contribution of the latest n8/d4 experiments.

This document consolidates findings, not datasets into one estimator. Panels,
policies, seeds, failure definitions and denominators differ. Numerical claims
link to their source studies; [evidence.json](evidence.json) preserves source
hashes and extracts the large-campaign and recent n8 summaries reproducibly.

## Scope: what implementation and outcome are being studied?

These algorithmic findings concern the explicitly named **bounded-small-v1**
research policy. It permits shortened fanout and stopping before an empty
waypoint level, and permits explicit ℓ=0. It is not a claim that strict-paper
construction specifies these degenerate cases, nor evidence about AWS's deployed
implementation. Strict/default simulator and physical-backend behavior must not
be silently substituted when transferring a fixture to a VM test.

The principal outcome is peak **directional link utilization** for a specified
offered-demand matrix. Lower peak utilization indicates more headroom under
that model; it is not a measured TCP throughput, latency, or packet-loss result.
Physical links are modeled full-duplex. Expected-load maxima, means of realized
maxima and tail quantiles are different outcomes. See the
[model and policy definitions](../../small-networks.md).

## 1. Coarse graph scores do not determine construction

The original matched witnesses share n=8, m=8, degree bounds, diameter,
connectivity, expansion and conductance, yet support 0/4 versus 4/4 original
routing seeds at `(1,1,1)`. This disproves sufficiency of that particular coarse
score tuple for those outcomes—not the usefulness of graph structure generally.

Two important corrections emerged from the investigation:

- The full degree distributions are **not identical**. One graph is a seven-cycle
  with one leaf; the other has a five-cycle and two branches. Degree bounds hid
  that difference, and finer distance/betweenness profiles distinguish them too.
- The initial 0/4 is **not impossibility**: extending the original labels to
  256 seeds gives 60/256 versus 256/256 successes.

Recorded calculator traces explain the failure: a seed-dependent waypoint
choice can leave outer-ring routers but no inner-ring attachment target. The
physical graph remains connected. Construction support is therefore separate
from physical reachability. This is an explained local mechanism, not a
universal classifier. [Witness evidence](../small-v1/witnesses/README.md).

## 2. Parameters strongly affect support; more is not always better

Across all 11,117 connected non-isomorphic n=8 simple graphs, with four seeds,
h=1 and ℓ=1, support increases from **54.78% at p=1 to 85.87% at p=2**. But a
separate matched traffic-panel comparison has five graph/seed cases that lose
support as p rises, so this is not pointwise monotonicity.

Increasing h changes path choices and load without changing the observed
construction fingerprints in the tested small panel. Increasing requested ℓ
often loses support or stops early rather than producing useful additional
structure: at n=8, p=2, ℓ=2, 97.09% of successful census cases have at least one
early-stopped destination. Those statements have different denominators and
do not establish that deeper levels are useless on larger fabrics.

The evidence supports studying topology-dependent parameters, not declaring
one universal best tuple. The latest n8 traffic controls deliberately retain
the `(2,2,1)` anchor and do not optimize it separately for each matrix.
[Parameter response surface](../small-v1/parameters/README.md).

## 3. Path diversity and allocation quality are different

Traffic-weighted analysis separates expected capacity cost from concentration.
For one case, if `C` is total expected capacity-normalized edge work and
`Q = max(E[edge utilization])/C`, then expected peak is `E = C × Q`.
Additional paths may reduce concentration but incur too much extra work.

Earlier degree-6 fixtures already showed this: roughly 61% more capacity work
under both all-pairs and permutation, but much greater concentration reduction
for permutation. Expected peak ratios were approximately 1.639 for all-pairs
and 0.722 for permutation. These are that study's graph-balanced ratios, not
pooled estimates with the newer n8 panel.
[Traffic-weighted ensembles](../edge-ensemble-v1/README.md).

Allocation bounds provide a finer separation:

`R/P = (A/P) × (E/A) × (R/E)`

Here P is the unrestricted physical fractional optimum, A is the optimum over
the actual context-preserving permitted paths, E is the calculated allocation's
maximum expected edge utilization, and R is its mean realized maximum. These
terms distinguish path-set restriction, allocation and finite-flow realization.

On a degree-6 all-pairs witness, SprayPoint's permitted optimum matches the
physical optimum despite its calculated allocation losing to ECMP. Therefore
“the current forwarding loses” does **not** mean “the permitted paths are bad.”
Conversely, a good fractional bound does not imply the current dataplane attains
it. LP reweighting and unsplittable-flow oracles establish additional possibilities
on bounded panels, not an installed adaptive production allocator.
[Allocation bounds](../allocation-bound-v1/README.md),
[unsplittable-flow oracle](../unsplittable-oracle-v1/README.md).

The E/A and R/E terms also trade against each other, and both are installable.
Because a flow's traversal indicator has variance q(1−q), the flat min-max
optimum is close to the variance-maximizing point of the allocation polytope.
Coarsening its split ratios removes the realization excess entirely but costs
expected peak, so the realized peak is lowest strictly between the two. On this
bounded panel that is worth 3.1% under leave-one-out selection by an analytic
surrogate, concentrated on the elephant cases that finer flows cannot reach.
[Variance-aware weights](../allocation-variance-v1/README.md).

## 4. n8/d4 now demonstrates two distinct kinds of loss

The following matched studies reuse eight labeled graph slots representing
three shapes, four routing seeds and fixed FIBs. Links have equal capacity and
cost. The graph has 16 of 28 possible links: density **57.1%**, not a large-fabric
sparsity argument. None of these slots is independently held-out eligible.

Ranges below are the two generator-treatment means (long/short-switch), not
confidence intervals or min/max individual cases. Each mean averages paired
SprayPoint/ECMP ratios of mean peaks over 128 hash draws.

| Traffic | 4 flows/pair | 16 flows/pair | 64 flows/pair | Maximum expected edge-load ratio |
| --- | ---: | ---: | ---: | ---: |
| Skewed permutation | 0.629–0.733 | 0.503–0.631 | 0.456–0.602 | 0.425–0.617 |
| Uniform permutation | 1.188–1.214 | 0.987–0.992 | **0.891–0.899** | 0.844–0.852 |
| Uniform all-pairs | 1.570–1.584 | 1.537–1.552 | **1.524–1.539** | 1.522–1.547 |
| Bidirectional hub | 1.220–1.223 | 1.143–1.167 | **1.129–1.145** | 1.134–1.153 |

Permutation uses four mappings; all-pairs has one unique matrix; hub averages
all eight hub locations. All normalize total offered demand to eight and keep
pair demand fixed across counts. Skewed n8 permutation puts 80% on one pair.
The demand matrices differ intentionally; do not pool their cell counts.

**Realization-limited loss:** uniform permutation has favorable expected loads
but loses at four flows. Sixteen flows are approximately break-even; sixty-four
recover a 10–11% mean advantage. At sixteen flows only 73/128 individual cells
win, versus 126/128 at sixty-four. Skewed permutation also loses at one flow per
pair before benefiting from splitting. Independent-choice reference results
closely track the main transition, arguing against a hash-only explanation.

**Expected-allocation loss:** all-pairs and hub already lose in expectation.
Their calculated allocation uses **60% more capacity work** than ECMP. All-pairs
reduces concentration only 3–5%; hub reduces it 28–29%, still insufficient.
Even at sixty-four flows, all-pairs loses every cell and hub wins only one of
256. More flows improve realization but do not reverse those panel means.

This does not prove that no weights or parameter tuple could rescue these
matrices; neither was optimized. No new n8 permitted-path LP was solved.
[Granularity results](../n8-granularity-v1/README.md),
[all-pairs/hub results](../n8-matrices-v1/README.md).

## 5. The large campaign finds conditional regions, not a size cutoff

The verified regime campaign spans n=8–256, feasible degrees 3/4/6/8,
switch/modular treatments and a bounded parameter grid: 1,120 requested graph
slots, 1,040 generated, 950 distinct shapes. Discovery selects parameters;
validation excludes lineages overlapping discovery or the recorded historical
fixture blacklist. Generated slots and independent validation coverage differ.

The declared practical criterion is stringent: complete independent graph
coverage and construction, with every cell's simultaneous one-sided bootstrap
upper bound on its peak ratio at or below 0.95. Two **selected-parameter**
strata satisfy it for primary skewed-permutation traffic and the selected
intact/failure states:

| Stratum | Selected `(p,h,ℓ)` | Mean ratio | Worst cell | Largest simultaneous upper bound |
| --- | --- | ---: | ---: | ---: |
| n24, degree 8, short-switch | (4,4,1) | 0.7406 | 0.8114 | 0.8625 |
| n256, degree 8, long-switch | (8,4,2) | 0.7450 | 0.8685 | 0.9079 |

The n24 stratum also passes with the fixed (2,2,1) anchor. Among 140 requested
selected strata, classifications are 85 mixed, 22 no-supported-selection,
16 insufficient-independent-graphs, eight not-practically-robust, four
inconclusive-margin, three unsupported-or-incomplete and two robust. These are
design-cell counts, not a graph-population success probability.

“Robust” is conditional on the fixed validation panel, sampled seeds/workloads
and chosen failures. The bootstrap describes paired hash-draw uncertainty and
is simultaneous within a tested region; it is not a global multiple-comparison
guarantee over the entire search, nor a guarantee for future traffic or graphs.
The n8 follow-ups cannot receive this label because their shapes overlap cohorts.

Supported-case ridge comparisons have held-out-lineage RMSE:

| Predictor group, with common parameter controls | RMSE |
| --- | ---: |
| Size + degree | 0.1189 |
| Structure + degree | 0.0885 |
| Combined | 0.0872 |

Structure carries predictive information beyond the size/degree model in this
design. The small further combined improvement does not prove size irrelevant,
and neither comparison is causal identification. There is no established rule
that a fabric becomes suitable above N routers. The full cross-size controls
remain available for further analysis; the new traffic interpretation here is
focused on n8, not an exhaustive re-analysis of every larger stratum.
[Regime protocol and evidence](../regime-v1/README.md).

## 6. Failure resilience and traffic robustness must stay separate

Bounded graph/failure/seed/demand-placement studies show that connected failures
can remain routable and retain equal-flow permutation gains, while elephant
flows or bottleneck families lose that performance advantage.

In the demand-placement pilot, regular/equal traffic wins all 192 failed
graph/failure/placement/routing-seed comparisons; regular/elephant wins 58/192
and no graph/failure cell wins across every seed combination. Bridged/equal
wins 9/192; bridged/elephant 0/192. These are repeated treatments of a limited
graph panel, with connectivity-preserving targets and matched surviving demand,
not 192 independent topology trials. They establish neither arbitrary failure
robustness nor distributed reconvergence timing.
[Failure demand-placement replication](../failure-demand-placement-v1/README.md).

## A defensible thesis statement

> In the studied small and structured fabrics, SprayPoint behavior is not
> characterized adequately by network size, a coarse expansion score, or path
> count alone. Construction depends on local topology and parameterized seeded
> choices. Forwarding benefit is demand-dependent: concentration reduction must
> offset additional capacity work, and finite-flow realization can erase that
> benefit. Controlled experiments on unchanged forwarding states separate these
> effects and identify both favorable examples and concrete counterexamples.

This is a bounded empirical conclusion about the recorded research policy and
experimental populations. It does not claim a complete structural predictor,
universal small-network viability, or production throughput improvements.

## What is closed, and what remains

The planned bounded all-pairs/hub follow-up and this findings synthesis are
complete. They require no further broad sweep to establish the reported contrast.

The recorded **flowlet VM experiment** is now particularly well motivated:
test whether gap-delimited steering can recover permutation's realization
benefit, retaining all-pairs as a negative control. Match offered demand and
forwarding semantics; measure packet reordering, delivery, utilization and
throughput, and record burst/gap settings. More simulated independent flows
are not automatically equivalent to flowlets from a transport connection.
No flowlet implementation or VM run has been performed by these studies.

Other distinct open questions remain construction-probability surfaces,
validated topology-dependent parameter selection, heterogeneous capacities and
metrics, and broader topology/traffic transfer. Existing joint-maximum studies
do not establish universal tail calibration. These are follow-on research
questions, not missing checks that invalidate the completed bounded results.

## Evidence maintenance

The new all-pairs/hub run completed 368,640 flat-CPU realizations plus 9,216
original-interpreter differential realizations. Seven focused tests passed,
all FIB identities and delivery checks passed, and archived arithmetic/report
replay passed. Prior campaign verification was reused, not repeated wholesale.
The synthesis extractor is read-only:

```sh
nix develop -c python experiments/n8-matrices/consolidate.py \
  docs/sweeps/findings-v1/evidence.json --check
```

This reproduces the compact numerical evidence and checks the recent report
receipts. It does not rerun routing, traffic, LPs, graph scoring or the full
regime artifact audit. Earlier study-specific denominators and limitations
remain authoritative in their linked reports.

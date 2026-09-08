# Next research direction: outside the asymptotic regime

Research direction from the 2026-09-08 discussion. The roadmap below separates
completed bounded studies from open generalization; it is not an established
universal causal explanation.

Completed studies:

- [Witness study](witnesses/README.md): replayable fixtures, construction traces,
  seeds/relabelings and a two-witness parameter surface.
- [Population obstruction audit](obstruction/README.md): census graphs at
  p=h=ℓ=1, topology-only necessary conditions and separate construction slack.
- [Parameter response surface](parameters/README.md): coverage audit, matched
  p/h/ℓ comparisons and a common 12-treatment cohort with both baselines.
- [Fixed-FIB replication](allocation/README.md): traffic/hash-seed replication
  retains the h × flow-count interaction and demonstrates matrix sensitivity.
- [24-fixture 16–64-router study](../allocation-scale-v1/README.md): transfer
  check at p=2, ℓ=1, including regular and bridged controls.
- [Traffic-weighted edge ensembles](../edge-ensemble-v1/README.md): separates
  expected capacity cost, concentration and finite-flow realization, explaining
  the degree-6 all-pairs/permutation contrast without rerunning traffic.
- [Held-out graphs and flow counts](../ensemble-holdout-v1/README.md): six new
  non-isomorphic degree-6 fixtures, 1/2/4/8/16 IDs per pair. The aggregate contrast
  transfers, but thin-flow prediction remains weak and individual exceptions stay
  explicit.
- [Family/flow-size transfer](../weighted-transfer-v1/README.md): grids, Clos,
  bridged and irregular graphs with fixed pair totals and 80%-elephant flows.
  Unchanged sampled paths can change a win to a loss; unsupported construction
  remains separate from conditional performance.
- [Crossed pair/flow skew](../demand-cross-v1/README.md): fixed graphs and FIBs,
  independent pair assignments and flow sizes, with disjoint calibration/test
  assignments. Effective-count/concentration correction improves numeric error
  modestly but harms win/loss agreement; demand placement remains important.

- [Edge-local concentration](../edge-local-v1/README.md): fresh assignment split,
  six predeclared models. Local-only nearly ties global effective count at
  h=2/ECMP; combined features improve numeric error but still lose winner
  agreement versus the unadjusted expectation. Benefits vary by configuration.

- [Routing-choice variance](../routing-variance-v1/README.md): independent-flow
  traversal moments and a fixed near-peak competition score on fresh assignments.
  No consistent advantage over simpler corrections; h=2/SPF-single is encouraging,
  while h=2/ECMP favors global effective-flow count. Marginal scores are not a
  distribution of the maximum.

- [Realization-gap diagnostic](../realization-gap-v1/README.md): 64 fixed cases,
  512 realizations in each of two modes. Whole-path reference sampling reproduces
  large peak inflation while marginal variances track the ideal model closely.
  A matched equal/elephant witness holds expected loads fixed but changes mean
  peaks from 2.00× to 2.70× expectation; near-max shape alone is insufficient.

- [Allocation bound](../allocation-bound-v1/README.md): 40 numerical LPs reuse the
  fixed 64-case realization panel, preserving spray/pointing contexts. On the
  degree-6 all-pairs witness, h=2's permitted paths match the physical optimum
  while current allocation loses to ECMP. On permutation, ECMP's path restriction
  costs 5× versus h=2's 1.11×; elephant realization can erase h=2's advantage.
  These are checked fractional analytical bounds, not deployable allocation.

- [Installed optimum](../allocation-weights-v1/README.md): the same certificates
  become integer nexthop weights on the same 64 cases, checked by the runner as
  a pure reweighting. Expected peaks match the permitted bound; mean realized
  peaks fall in 30/32 SprayPoint cases, up to 47%. The realization factor still
  worsens on flat optima (degree-6 permutation: 2.00× → 2.85×, elephant 2.70× →
  4.11×), and ECMP reweighted with its own certificate recovers most of the
  all-pairs margin. Weighting is a lever, not the whole gap.

- [Installed optimum at sixteen IDs](../allocation-weights-count-v1/README.md):
  same panel, sixteen flows per pair, both weightings. Equal-flow realization
  factors fall (original 1.19 → 1.07, installed 1.35 → 1.19, geometric means)
  while the installed penalty persists in 18/32 cases; elephant cases do not
  move. Flatness of the min-max optimum, not four-flow thinness, is the main
  source. LP weights lower mean peaks in 31/32 cases.

- [Hop-work regularization](../allocation-weights-slack-v1/README.md): 96 LPs
  minimize hop work within 0/2/5/10% of the permitted optimum, installed at four
  and sixteen IDs (393,216 realizations). Zero slack beats the min-max vertex by
  about 1.6% in mean peak and cuts mean hops (2.67 → 2.31 on the degree-6
  permutation witness); every percent of slack buys less than a percent of
  realization. The LP realization penalty is structural to min-max objectives,
  not vertex choice. A squared-utilization or mean-plus-deviation objective is
  the untested alternative.

- [Plateau-energy QP](../allocation-weights-quadratic-v1/README.md): Clarabel
  minimizes Σ(z_e/z*)² + α·hop work within 0/5% slack on the same 48 cases and
  both flow counts (96 KKT-checked QPs, 393,216 realizations). Near-maximum
  edges fall from 23 to 15 (or 9 at 5% slack) but the realized peak stays within
  2% of the LP weightings. The absolute excess (R − E)/P is nearly invariant
  across calculated, min-max, hop-minimal and quadratic weights because their
  summed ideal choice variance is nearly the same; lowering E lowers R by about
  the same amount and no more. Reducing the excess needs fewer split states,
  finer flows or pinned heavy flows, not another expected-load objective.

- [Variance-aware weights](../allocation-variance-v1/README.md): 224 restricted
  LPs and 983,040 realizations install the "fewer split states" lever the QP
  study named. Because a flow's traversal indicator has variance q(1−q), the
  flat min-max optimum nearly maximizes placement variance; coarsening its split
  ratios drives the absolute excess from 0.52 to 0.00 while costing up to 47% in
  expected peak, so the realized peak is lowest strictly between the two. An
  analytic surrogate max_e(mean+k·sd) picks the coarseness per case, worth 3.1%
  under leave-one-out, and k fitted at four IDs transfers to sixteen. The gain
  concentrates on elephants, which finer flows cannot reach; at sixteen IDs with
  equal flows there is nothing left to reclaim.

- [Selective coarsening](../allocation-selective-v1/README.md): 2,304 restricted
  LPs and 2,424,832 realizations test whether gating coarsening to peak-risk
  states dominates the uniform frontier. It does not, at either flow count, and
  the reason generalizes: the expected-load cost of coarsening already lives in
  the states a gate would keep, so excluding two thirds of the edges saves only
  2–7% of it. Gating repairs over-coarsening at aggressive thresholds — up to
  11% on sixteen equal flows — but never beats a gentle uniform threshold. The
  one-sigma envelope gate beats the expected-load gate only when the risk set is
  a single edge. On the bridge, a one-edge risk set reaches the optimum.

- [Iterated gating](../allocation-iterated-v1/README.md): 4,608 restricted LPs
  and 3,211,264 realizations recompute the risk set after every coarsening pass,
  which is what the single-pass study blamed for its own refutation. At four flow
  IDs all twelve chains improve on their first pass and leave-one-case-out
  surrogate selection reaches 1.5007 against the uniform rule's 1.5086, 3.6%
  below the flat min-max optimum. At sixteen equal flows iteration gains nothing:
  the realization loss it attacks has already been removed by flow granularity.
  Supports shrink monotonically in all 768 chains, but only 83% reach a fixpoint
  inside the six-pass budget, and eight of twelve chains are still improving at
  it, so the measured frontier is a lower bound.

- [Unsplittable-flow oracle](../unsplittable-oracle-v1/README.md): 192 MILPs
  assign each flow (or each pair) to one permitted path minimizing the peak. For
  equal flows the discrete optimum D is within 5.5% (four IDs) or 2.2% (sixteen)
  of the fractional bound A; elephants 22–26%, pair-level 39%. Hash realizations
  are 1.73× D with calculated weights and 1.26–1.28× D with LP weights, so the
  excess is random placement, not discreteness. The best of 512 seeds lands
  within 6% of D under min-max weights, which makes hash-seed selection the next
  installable test; per-flow placement needs per-flow state.

- [Joint-maximum dependence diagnostic](../joint-maximum-v1/README.md): product of
  empirical edge CDFs versus the empirical joint maximum on the same 64 cases,
  without new traffic or recombination sampling. The degree-6 witness's 2.00× /
  2.70× inflation largely survives removal of dependence (<1% mean change), while
  the grid/permutation/elephant case changes by 8–9%. Smaller near-max subsets
  still miss important competitors. This is in-sample ablation, not calibration.

- [Held-out maximum prediction](../maximum-holdout-v1/README.md): four fresh graph
  instances, predictions frozen from 1,024 reference draws before 2,048 hash and
  2,048 fresh reference evaluations per supported case. Of 64 cases, 56 support
  construction; eight Clos/SprayPoint traffic rows retain two failed construction
  configurations. Joint prediction improves mean full-CDF distance on supported
  SprayPoint cases, but not p95 tail error; p95 quantile losses nearly tie. This
  is limited graph-instance transfer, not established universal tail calibration.

- [Training uncertainty](../training-uncertainty-v1/README.md): six inspected
  fixtures, eight independent training batches with nested 256/1,024/4,096
  prefixes, crossed with four evaluation batches per mode. Training-axis p95
  spread shrinks substantially; some product-CDF error persists, while p95
  quantile losses still nearly tie. The bounded replication is complete, not
  an extreme-tail or universal calibration guarantee. The ECMP hash/reference
  discrepancy remains an explicitly recorded limitation.

- [Failure-state transfer](../failure-transfer-v1/README.md): six structurally
  selected failures on regular, grid and bridged fixtures; 96 matched-demand
  pairs, 40,960 realizations and 100 certified fractional allocation LPs. All
  connected failed cases route; bridged disconnections remain explicit. The
  regular/permutation equal-flow advantage survives, while elephant cases still
  lose to ECMP. Grid/permutation edge removal leaves the physical optimum fixed
  but worsens h=2's permitted-path bound by 50%. Relative improvement under a
  failure need not mean absolute improvement or a realized win. Calculator
  restoration is checked, not dataplane convergence timing.

- [Graph/failure replication](../failure-replication-v1/README.md): eight fresh
  regular/bridged fixtures, 32 connectivity-preserving failure targets, 512
  matched pairs and 262,144 realizations; all states construct and deliver.
  H=2 equal-flow permutation benefit survives all 16 regular graph/failure
  combinations across four graphs, but elephant cases win only 5/16. A new
  regular/router-failure witness keeps the physical optimum unchanged while
  worsening the permitted-path optimum 12.5%. Thirteen regular/h=2/all-pairs/equal
  failed cases win in expectation but only three win under actual-hash mean
  peaks. Bottleneck cases mostly tie or slightly lose. All 560 LP certificates
  and deterministic report replay pass. Failures are conditional on connectivity;
  repeated traffic/hash treatments are not independent graph replicates.

- [Routing-seed replication](../failure-routing-seeds-v1/README.md): four seeds
  crossed with the unchanged graph/failure/traffic panel, reusing the anchor
  and SPF data. All 448 distinct construction configurations succeed; 393,216
  new realizations and 1,232 checked LPs. H=2 equal-flow permutation benefit
  survives all 64 failed regular graph/failure/seed comparisons, while only
  four of 16 elephant cells win under every seed and no all-pairs/equal cell
  does. The regular/router witness's permitted-path penalty varies from 0%
  to +33.3% across seeds despite an unchanged physical optimum. This is finite
  seed sensitivity, not a construction-probability or universal robustness claim.

The bounded **failure-state transfer, graph/failure and routing-seed replication**
studies are complete. [Endpoint-demand-placement replication](../failure-demand-placement-v1/README.md)
is also complete for the bounded h2/permutation pilot: equal and elephant flows,
all eight graphs/failures and both SPF controls, with two new heavy-pair assignment
seeds and the four routing seeds fixed. All 393,216 new realizations and 784 LP
models verify. Regular/equal traffic wins all 192 failed placement/routing-seed
comparisons; no regular/elephant graph/failure cell wins across every placement
and routing seed. Bridged hash losses can grow to about 25–28%. This does not
duplicate the weight-optimization or flow-to-path-placement branch: FIBs, weights
and hash schedules remain fixed. Inspecting those demand-dependent reversals is
a focused next analysis; changing permutation mappings remains unperformed. Neither
the selected failure sets nor the eight-graph/four-seed panel is a population estimate.
Heterogeneous capacities/metrics and flowlet realization remain separate future
branches, not implied completions of this steady-state experiment.
Further predictor-fitting, extreme-tail guarantees and broad calibration campaigns
are not scheduled; the inspected fixtures are no longer untouched holdouts.
Keep `E[max L]`, `max E[L]`, and tails of `max L` distinct. Do not rebrand marginal
variance or another scalar concentration score as a joint-distribution model.

The [structural/size regime campaign](../regime-v1/README.md) completed report
replay, artifact verification and Parquet export on 2026-09-22. It covers a broad
parameter-dependent grid through 256 routers with disjoint discovery/validation
lineages, fresh workload assignments and limited failures. The
[findings consolidation](../findings-v1/README.md), completed 2026-09-25, brings
together the construction, allocation, realization and regime evidence, including
the n8 traffic controls. Broader cross-size control interpretation and general
graph/family transfer remain open beyond that bounded synthesis.
Deeper obstruction work is parked; do not infer missing studies from completed checks.

The [tiny-graph exemplar extraction](../tiny-exemplars-v1/README.md), completed
2026-09-25, reuses the old dataset without new simulations. Seven exact fixtures
preserve winners, losers, the K8 traffic/flow-count reversal, a low-link irregular
case, the construction witness pair and the two-router limit. All tested intact
parameter cells and both baselines remain visible. These are post-hoc explanatory
cases, not holdouts. A concrete gap is that the old 130-graph traffic panel has
none of the six regular n8/d4 shapes, despite their presence in the construction
census. The [n8/d4 regime-control reading](../n8-controls-v1/README.md), also
completed 2026-09-25 without new simulations, finds that uniform permutation
demand reverses the intact primary advantage: mean peak ratios rise from
0.63–0.73 to 1.19–1.21. Sixteen equal flows help and elephant flows erode the
benefit. The independent-choice reference reproduces the uniform loss despite
favorable expected-load ratios. The subsequent
[bounded pair-skew × flow-count study](../n8-granularity-v1/README.md) is complete:
uniform/16-flow is approximately break-even; uniform/64 reduces mean peaks by
10–11%, with expected edge-load ratios unchanged. Skewed traffic also loses
at one flow per pair. The subsequent
[matched all-pairs/hub study](../n8-matrices-v1/README.md) is also complete:
at 64 flows/pair, all-pairs still has 52–54% higher mean peaks than ECMP and hubs
13–15% higher. Those matrices already lose in expectation: 60% more capacity
work is not offset by the concentration reduction. The planned small-panel
follow-up and [findings consolidation](../findings-v1/README.md) are complete;
no new broad sweep is needed for this contrast.

### Follow-up: smaller flows → flowlet VM tests

User-requested note, 2026-09-25: **“Smaller flows is a substantial gain; try
flowlets on the VM tests.”** The n8/d4 granularity results motivate testing
whether gap-delimited flowlets can realize more of the existing path ensemble
than fixed per-flow hashing on the same physical fabric and offered demand.
Keep fixed-flow hashing as the baseline; measure link-load distribution and
peak utilization alongside delivery, throughput and packet reordering. Record
burst sizes and the idle-gap threshold, and test a controlled reordering budget.
More independent simulated flows are not automatically equivalent to flowlets
from one transport connection. This is a proposed integration experiment, not
an implemented backend feature or a demonstrated throughput gain.

Research question: **What determines SprayPoint construction and performance
outside its asymptotic regime?** Small graphs make exhaustive populations and
concrete counterexamples accessible, rather than being an end in themselves.

Keep four questions separate:

1. Given topology and p, h, ℓ, does construction succeed?
2. What permitted path set does successful construction produce?
3. How does the forwarding hash allocate a given traffic matrix over that set?
4. What reachability, stretch, link load and failure outcomes result?

## First: explain the witness pair

Preserve the following catalog graphs as standalone regression fixtures with
canonical graph serialization, labeling, original policy/configuration,
implementation revision and per-seed results:

- 0/4 supported: `a6b8408929c89117d2b64319d36117de6cd37eb0d1c6c4f4084e34d92581e734`
- 4/4 supported: `61afb16fcd3108924979f571c12f39767d8b7c5098b00b6a33497ad28e09d009`

The original parameters are `(p,h,ℓ)=(1,1,1)`, seeds `[0,1,42,72555]`, and
`bounded-small-v1`. Both share n=8, m=8, degree bounds 1–3, diameter 4,
edge/vertex connectivity 1, expansion 0.5 and conductance 0.25.

This disproves sufficiency of that particular score tuple for the observed
four-seed support outcome. It does not establish equal full degree distributions,
zero predictive value of those scores, seed-independent support probabilities,
or irrelevance of size. Canonical labeling and deterministic hash choices are
also potential contributors: control them explicitly before attributing the
entire difference to an unlabeled structural invariant.

Instrument the existing calculator, without changing its routing decisions, to
record destination, ring/frontier, candidate set, selection and the precise
rejection condition. Trace all original seeds on both graphs. The first useful
artifact is an annotated construction trace explaining where each failed
construction runs out of valid choices, with the successful counterpart for
comparison. Visualize those recorded decisions rather than reconstructing an
independent approximation of the algorithm.

Then compare finer structure, prioritizing features suggested by those traces:

- Full degree distribution, local neighborhood overlap and common-neighbor counts.
- Triangles, short cycles and their per-node/per-edge distributions.
- Pairwise distance profiles and neighborhood growth around each destination.
- Node/edge betweenness distributions rather than a single maximum.
- Cut-size profiles across subset sizes, not only the minimum expansion.
- Full relevant spectral distributions, with the matrix and normalization stated.

Extend routing seeds and perform explicitly recorded relabeling experiments.
Isomorphism-invariant graph scores must remain unchanged; forwarding choices for
the same numeric hash seed need not. Avoid mining many features on this one pair
and treating a distinguishing feature as a validated general predictor.

## Second: map parameter response surfaces

Audit existing campaign coverage before scheduling new work. Reuse ClickHouse
observations where available, then fill missing meaningful p × h × ℓ cells.
The existing-data analysis is now complete; intermediate p/h, traffic at ℓ≥3,
and a broader failure grid remain missing. Prioritize those gaps using the
observed response, rather than automatically filling the entire product.
Keep unsupported and degenerate configurations explicit. Do not privilege
`(2,2,1)` merely because it was used in the initial summary.

Report support by graph and graph class, then conditional path/load metrics.
Compare parameters on common graph populations as well as their individually
supported populations, so changing support does not masquerade as improved
performance. Name and version the research policy; distinguish its behavior
from strict-paper construction and the large-fabric regime.

## Third: separate path diversity from traffic allocation

For fixed graph, parameters and routing seed, hold forwarding state constant
while varying traffic matrices and flow-hash seeds. Retain both `spf_single`
and `spf_ecmp` baselines. Report permitted versus sampled paths, overlap,
hop-capacity cost, peak directional utilization and physically reachable demand.

The all-pairs/permutation difference motivates this experiment; it does not
already identify a causal allocation mechanism or establish a throughput gain.
If a path-set allocation bound is later added, label it as an analytical oracle,
not as a new behavior of the current dataplane.

## Validation and scale-up

Use graph-level and topology-family-held-out validation for candidate predictors.
Only after the witness mechanism and small-n response surfaces are understood,
test selected 16–64-node graphs and optional larger fixtures. Assess whether size
adds explanatory power after accounting for structure and parameters; do not
assume that it disappears.

No broad simulation rerun, VM campaign or dataplane change is required merely to
preserve these observations or plan the work. Start with the two fixed witnesses
and reuse the existing dataset before expanding the experiment budget.

# Joint maximum versus independent edge marginals

The large degree-6 peak-inflation witness **does not disappear when edge
dependence is removed**. Its actual-hash mean maximum changes by less than 1%
under the empirical independent-edge counterfactual. Dependence matters more on
the grid/permutation/elephant case: removing it raises the mean maximum by 8–9%.
This is a fixed-panel diagnostic, not a calibrated model for unseen networks.

## Experiment

Reuse every case and sample from [realization-gap-v1](../realization-gap-v1/README.md):
64 fixed cases, 512 samples in each of two modes, four graph fixtures,
SPF-single/SPF-ECMP and SprayPoint h=1/h=2. The graph, FIB, demand matrix, flow
sizes and seed schedules remain unchanged. No routing calculation or new network
realization runs in this study. Selection and measurements were frozen in
`plan.json` before computing the diagnostic.

There are two separate axes; **do not confuse them**:

- Input sampler: actual fixed-flow **hash**, or **independent whole-path choices**.
  The latter still produces dependent edge loads: a flow consumes a complete path.
- Dependence treatment: original **joint** load vectors, or the **product of edge
  marginals** taken from those same vectors.

For samples `L[s,e]`, define the empirical edge CDF and two maximum CDFs:

```text
F_e(t)       = count_s[L[s,e] <= t] / N
F_joint(t)   = count_s[max_e L[s,e] <= t] / N
F_product(t) = product_e F_e(t)
```

The product law preserves *every empirical edge marginal*, including all its
atoms, rather than only a mean or variance. It removes their empirical dependence.
We calculate it directly—no shuffled samples, fitted distribution, Gaussian
approximation, or new Monte Carlo noise. A product-law vector need not satisfy
node conservation or be physically realizable; this is an analytical ablation,
not a forwarding policy or attainable allocation bound.

Sorted utilization thresholds use exact rational demand/capacity arithmetic.
CDF counts/products, means, Wasserstein distance and quantile comparisons are
computed with integers/Fractions. The output rounds CDF probabilities and summary
statistics to floating point; threshold numerators/denominators remain exact.
Normalization by the archived ideal expected peak uses that archive's floating
value. The exact product can be regenerated from the checksummed raw observations.

## Measurements and definitions

For each case/mode, compare the all-edge distributions and five smaller edge sets:
top 1/2/4/8 by **ideal expected load**, and edges at least 95% of the expected peak.
Ties in expected rank use canonical edge order. Selections never use observed
winning edges. Small graphs truncate top-k to the available edge count.

- Mean maximum and 50th/90th/95th/99th percentiles. Quantile q is the smallest
  support value with CDF ≥q.
- `joint_minus_product_mean`: signed dependence effect in utilization units;
  positive means the empirical joint law has a larger mean maximum.
- Wasserstein-1: integral of the absolute CDF difference, in utilization units.
  The normalized version divides by the archived maximum expected edge load E.
- Kolmogorov distance: supremum of the absolute CDF difference, in probability
  units. No hypothesis-test p-value or independence significance claim is made.
- Strict exceedance probabilities at the **same product-law quantile**, reported
  for both laws. With discrete loads, neither comparison should assume the
  product-law exceedance equals exactly `1-q`.
- Subset capture: fraction of original vectors whose full maximum is attained by
  at least one edge in the subset; ties count as captured. Also report how much
  the subset's mean maximum misses.

All comparisons use the same observations to estimate the marginal and joint
laws. These are **in-sample empirical differences**, not out-of-sample errors or
evidence of calibration. In particular, 512 samples give weak information about
the 99th percentile and none about an unobserved extreme tail.

## Findings

The table shows actual-hash samples. Mean columns are divided by E, the maximum
ideal expected edge load—not by the sample's maximum mean.

| Fixed case | Joint mean max / E | Product mean max / E | Product mean change relative to joint |
| --- | ---: | ---: | ---: |
| Regular16, h=2, permutation, equal | 2.0007 | 2.0166 | +0.80% |
| Regular16, h=2, permutation, elephant | 2.7034 | 2.7273 | +0.88% |
| Regular16, h=2, all-pairs, equal | 1.3629 | 1.3590 | −0.29% |
| Grid16, h=2, permutation, elephant | 1.3455 | 1.4550 | +8.13% |
| Bridge32, h=2, all-pairs, equal | 1.0004 | 1.0004 | 0% |

### The degree-6 gap mostly survives the ablation

For the matched permutation witness, product-law means remain about 2.02× and
2.73× E despite dropping dependence. Thus a 100–170% expected-to-realized gap in
these samples does not require a comparably large dependence effect. Full
empirical marginals plus maximum-taking retain most of it. This does **not** say
that mean/variance alone predict the full marginals, or that dependence is absent.

The independent whole-path sampler gives the same broad diagnostic: equal-flow
joint/product means are 2.0057/2.0209× E; elephant means are 2.7332/2.7245× E.
The sign of the small elephant difference differs between the two sample sets;
we do not interpret that as a robust sign difference between routing processes.

Limiting attention to the two near95 edges remains a much larger omission in the
actual-hash witness: the subset mean maxima are only **1.3968× / 1.5861× E**, versus
full means **2.0007× / 2.7034× E**. They capture a full maximum in only **24.22% /
21.29%** of equal/elephant samples. Less-loaded competitors matter substantially.

### Dependence still matters on the grid

The grid h=2/permutation/elephant case has the largest relative mean change in
this fixed panel: **+8.13%** for actual hashing and **+9.12%** for the independent
whole-path sampler. Its all-edge Kolmogorov distances are **0.1581 / 0.1707**.
The product law therefore is not universally interchangeable with the joint law,
even when supplied the correct empirical marginals. This is an observed panel
extreme, not an independently validated claim about the entire grid family.

### Tail differences require their own measurement

For grid h=1/permutation/equal, the product-law 95th-percentile threshold gives
**4.9795%** product exceedance but **3.125%** joint exceedance under actual hashing,
a **1.85 percentage-point** difference. The reference sampler has a **2.05-point**
difference. These are same-threshold, in-sample comparisons; no significance or
held-out calibration claim follows from them.

As a negative control, the bridge h=2/all-pairs/equal maximum distributions are
identical under joint and product treatments in both sampler modes: W1=KS=0.
Dependencies elsewhere need not matter when one bottleneck determines the peak.

## Artifacts, reproduction and checks

- `plan.json`: selection, hypotheses, definitions, source/environment/revision
  identities and original-input hashes. Only analysis code is required for replay;
  the historical network experiment remains identified through its own archive.
- `cases/*.json.gz`: full all-edge CDF support, canonical edge mapping, metadata,
  and complete summaries for every subset in both modes. Gzip timestamp is zero.
- `report.json`: compact, machine-readable all-edge summaries and subset
  comparisons for all 64 cases; detailed quantiles/CDFs remain in the case shards.
- `verification.json`: checksums of numerical artifacts, **64 byte-identical
  compressed case replays**, **768 case/mode/subset distribution checks**, and
  byte-identical report reconstruction. Documentation is outside this manifest.

Original requests and 65,536 load vectors stay in `../realization-gap-v1/`; inputs
are checksummed, not duplicated. Seven unit tests cover both dependence signs,
degenerate distributions, exact enumeration of marginal Cartesian products on
12 seeded tiny matrices, row/edge permutations, capacity normalization, ties,
discrete quantiles, subset capture, and invalid observations. The dedicated Nix
check passed. No Rust, VM, dataplane, or new traffic campaign ran.

```sh
# Focused hermetic statistics check.
nix build .#checks.x86_64-linux.joint-maximum --no-link

# Recompute archived analysis and verify all output bytes, without routing.
nix develop -c python analysis/joint_maximum_campaign.py check docs/sweeps/joint-maximum-v1

# Deliberate fresh analysis, into a new directory.
nix develop -c python analysis/joint_maximum_campaign.py plan target/joint-maximum-replay-v1
nix develop -c python analysis/joint_maximum_campaign.py run target/joint-maximum-replay-v1
```

## Next: predictive rather than in-sample comparisons

The next distinct step is to freeze new graph/seed cases and separate marginal-
estimation samples from evaluation samples. Compare a marginal-product prediction
with a joint whole-path prediction at predeclared quantiles/thresholds. Preserve
SPF baselines and unsupported constructions; report graph/family-held-out errors
and sampling uncertainty. Choose the sample budget before making tail claims.

Do not fit and validate on these same 64 cases, or call empirical product-CDF
agreement a ready-to-use predictor. The [roadmap](../small-v1/next-research.md)
keeps this calibration/transfer step open.

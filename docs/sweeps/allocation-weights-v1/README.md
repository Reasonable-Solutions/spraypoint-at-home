# Installed optimum: LP split ratios as FIB weights, v1

Installing the permitted-path LP optimum as nexthop weights **removes the
ideal-allocation loss but enlarges the finite-flow realization loss**. On the
32 SprayPoint cases of the frozen panel, the expected peak now matches the
permitted bound to within 0.02%, and the mean realized peak falls in 30/32
cases, by up to 47%. The realization factor nevertheless worsens in 19/32
cases: on the degree-6 permutation witness it moves from 2.00× to 2.85×
expectation with equal flows and from 2.70× to 4.11× with an elephant. Optimal
fractional weights are flat by construction, so four flows per pair scatter
further above them. Weighting is a real lever here; it is not the whole gap.

This is a fixed-panel diagnostic on previously inspected fixtures, not a weight
design for deployment, a routing-algorithm change, or a throughput measurement.

## Frozen inputs, no new LP or routing decisions

Reuse all 64 cases and both sampling schedules of
[realization-gap-v1](../realization-gap-v1/README.md): four graphs (grid16,
irregular16, bridge32, regular16 degree 6), all-pairs/permutation demand,
equal/80%-elephant within-pair sizes, SprayPoint h=1/h=2 with p=2, ℓ=1 and
`bounded-small-v1`, SPF-ECMP and SPF-single. Hash seeds 2000000–2000511 and
independent-sampler replicates 0–511 under master 424242 are unchanged, so every
installed sample pairs with its archived original sample.

Weights come from the archived [allocation-bound-v1](../allocation-bound-v1/README.md)
permitted-path certificates. For each `(destination, router, context)` state with
positive LP outflow, the outgoing flow fractions become integer weights: largest
remainder, total 65,536 per group, minimum weight one. States the LP leaves empty
keep their calculated weights. Groups that the calculator shared between spray
and pointing entries are split so each entry owns its weights. Across the panel
this reweights 9,336 groups, splits 26,752 shared groups, leaves 12,660
multi-nexthop groups untouched, assigns the minimum weight to 25,408 nexthops,
and has maximum quantization error 1.2e-4 of a group's total.

The Rust runner accepts the override only as a **pure reweighting**: identical
routers, ingress contexts, actions and per-entry nexthop sets, checked against
the calculated FIB, and the independent verifier must pass. The header records
both the installed digest and the calculated digest it was reweighted from.
Optimal LP vertices are not unique; the installed weights are one HiGHS
certificate, not a canonical optimum.

## Decomposition before and after installation

Using the same factors as the bound study, R/P = (A/P) × (E/A) × (R/E). Values
are actual-hash means over 512 draws; the independent sampler agrees within a few
percent in every case and is retained in the report.

| Case, SprayPoint h=2 | A/P | E/A: original → installed | R/E: original → installed | R/P: original → installed | Mean hops |
| --- | ---: | ---: | ---: | ---: | ---: |
| Regular16, all-pairs, equal | 1.000 | 2.022 → 1.000 | 1.363 → 1.585 | 2.756 → 1.585 | 2.63 → 1.78 |
| Regular16, permutation, equal | 1.111 | 1.709 → 1.000 | 2.001 → 2.850 | 3.799 → 3.167 | 2.67 → 2.52 |
| Regular16, permutation, elephant | 1.111 | 1.709 → 1.000 | 2.703 → 4.106 | 5.134 → 4.562 | 2.65 → 2.53 |
| Grid16, all-pairs, equal | 1.000 | 1.442 → 1.000 | 1.167 → 1.130 | 1.683 → 1.130 | 3.69 → 2.87 |
| Grid16, permutation, equal | 1.000 | 1.502 → 1.000 | 1.184 → 1.578 | 1.778 → 1.578 | 4.23 → 4.25 |
| Irregular16, permutation, equal | 1.000 | 1.014 → 1.000 | 1.120 → 1.000 | 1.137 → 1.000 | 3.09 → 2.70 |
| Bridge32, permutation, equal | 1.000 | 1.018 → 1.000 | 1.009 → 1.000 | 1.028 → 1.000 | 3.30 → 3.44 |

Three observations, each limited to this panel:

- **Ideal allocation is fully recoverable by weights.** The largest installed E/A
  is 1.00016. This validates the conversion; it is not a finding about traffic.
- **Realization worsens where the optimum is flat.** The degree-6 permutation
  witness's maximum-taking effect rises from +100% to +178% of expectation with
  equal flows and from +172% to +300% with an elephant. The LP levels many edges
  at the bound, and then the maximum over noisy edges climbs further. Where the
  optimum is determined by a single cut, as on the bridge and on irregular16,
  realization reaches exactly one. Across the 24 non-bridge SprayPoint cases the
  geometric-mean realization factor rises from 1.27 to 1.43 while the total
  factor falls from 2.13 to 1.56.
- **Optimal weights also shorten paths.** Mean hop work falls in 28/32 SprayPoint
  cases, by 32% on regular16 all-pairs. The current hash-spread weights send
  demand around detours the LP does not need. The LP has no path-length term,
  so this is incidental to the min-max objective, not an optimized property.

## Against the baselines

Paired mean ratios of SprayPoint h=2 to the archived ECMP samples, actual hash,
with win fractions in parentheses. "Both installed" reweights ECMP's shortest
paths with its own LP certificate as well.

| Family, traffic, sizes | Original / original | Installed / original ECMP | Both installed |
| --- | ---: | ---: | ---: |
| Regular16, all-pairs, equal | 1.281 (0.03) | 0.737 (0.99) | 0.892 (0.85) |
| Regular16, all-pairs, elephant | 1.401 (0.02) | 0.789 (0.95) | 1.058 (0.45) |
| Regular16, permutation, equal | 0.759 (0.83) | 0.633 (0.97) | 0.633 (0.96) |
| Regular16, permutation, elephant | 1.026 (0.78) | 0.912 (0.95) | 0.912 (0.95) |
| Grid16, all-pairs, equal | 1.252 (0.02) | 0.841 (0.98) | 0.981 (0.64) |
| Grid16, permutation, equal | 1.159 (0.08) | 1.028 (0.39) | 0.998 (0.42) |
| Irregular16, all-pairs, equal | 0.999 (0.53) | 0.795 (1.00) | 0.865 (1.00) |
| Irregular16, permutation, equal | 1.120 (0.19) | 0.985 (0.72) | 1.000 (0.00) |

The all-pairs losses on the regular and grid fixtures become wins only while
ECMP keeps equal-split weights; when ECMP is reweighted too, most of that margin
disappears. ECMP's own mean peak falls up to 25% on regular16 all-pairs. The
permutation advantage on regular16 widens under either treatment, and the
elephant case that lost at 1.026× ECMP now wins at 0.912×. The bridge and
single-path SPF cases are controls: their overrides change nothing measurable,
and every SPF-single sample row is byte-identical to the archive.

Win fractions describe 512 paired draws on one graph each. They are not
independent graph samples, confidence intervals or population claims.

## Interpretation and bounds

The bound study asked whether the path set or the allocation carried the loss.
This study answers for the allocation: it can be recovered, at the price of a
larger realization factor, and with the net still favorable in 30/32 cases at
four flows per pair. Whether a less concentrated optimum (a path-length or
entropy term, or simply more flows per pair) keeps the allocation gain while
shrinking the realization loss is not tested here.

Follow-up completed: the [sixteen-ID study](../allocation-weights-count-v1/README.md)
reruns this panel with sixteen flows per pair. Equal-flow realization factors
shrink under both weightings, the installed penalty persists, and elephant cases
are unchanged by flow count. These weights are integers
on the existing group format, so they are installable in the simulator sense
only; no Linux, VPP or Holo behavior is involved, and no hash-friendliness or
weight-update argument is made.

## Artifacts, reproduction and verification

- [plan.json](plan.json): frozen selection, resolution, quantization statistics,
  origin hashes for both source studies, source/binary identity and revision.
- `requests/*.json.gz`: complete realization requests including the installed
  forwarding state; the archived case and schedule are byte-identical to the
  origin request apart from the added `forwarding` field.
- `observations/*.jsonl.gz`: raw integer directional loads, delivered demand and
  hop work for all 65,536 realizations, with analytic edge moments under the
  installed weights in each header.
- [report.json](report.json): per-case factors for both modes, paired baseline
  comparisons and stratum means; [verification.json](verification.json): checksums,
  64 override reconstructions and byte-identical report replay.

```sh
# Read-only replay from the archive: rebuilds every override from the archived
# LP certificates and FIBs, re-derives the report, and checks all hashes.
nix develop -c python analysis/allocation_weights.py check docs/sweeps/allocation-weights-v1

# Fresh campaign into a new directory; runs 65,536 simulator realizations.
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/allocation_weights.py plan target/allocation-weights-replay-v1
nix develop -c python analysis/allocation_weights.py run target/allocation-weights-replay-v1
nix develop -c python analysis/allocation_weights.py analyze target/allocation-weights-replay-v1 \
  --result target/allocation-weights-replay-v1/report.json
nix develop -c python analysis/allocation_weights.py check target/allocation-weights-replay-v1

# Focused hermetic check of quantization, group splitting and LP fidelity.
nix build .#checks.x86_64-linux.allocation-weights --no-link
```

The realization runner gained an optional `forwarding` field; requests without
it produce byte-identical output, and the existing realization tests, the
diamond override test, clippy with warnings denied, rustfmt, Ruff and the new
Nix check pass. A hand-verifiable unit test recovers a 3:1 optimum as 12:4
weights on a diamond with unequal capacities, splits a shared group, and confirms
the exact expected peak equals the LP optimum. No VM suite, dependency change,
database write or rerun of the source campaigns was needed; the local
`target/allocation-weights-v1/` directory holds the uncompressed run.

# Installed optimum at sixteen flow IDs per pair, v1

Sixteen flow IDs per pair shrink the finite-flow realization factor for equal
flows under both weightings, but **the installed optimum keeps most of its extra
realization penalty**. Across the 24 non-bridge SprayPoint cases with actual
hashing, the geometric-mean realization factor moves from 1.19 to 1.07 with the
calculated weights and from 1.35 to 1.19 with the LP weights when the count rises
from four to sixteen. The installed factor still exceeds the original in 18/32
cases at sixteen IDs. Elephant cases barely move at all: their 80% flow stays one
flow. Thin flows explain part of the earlier penalty; the rest is a property of
the installed FIB's routing-choice variance (see the quadratic follow-up), not of
flow count.

The net result strengthens: LP weights lower the mean peak in 31/32 SprayPoint
cases at sixteen IDs, and the degree-6 all-pairs case now beats ECMP even when
ECMP is reweighted with its own certificate.

This is a fixed-panel diagnostic on already inspected fixtures. It is not a
flowlet model, a claim about arbitrary flow-size distributions, or a throughput
measurement.

## Frozen inputs

The 64 [realization-gap-v1](../realization-gap-v1/README.md) cases are regenerated
with the same graphs, routing seed 42, matrix seed 909, pair seed 11001, size seed
12345 and `bounded-small-v1` p=2/ℓ=1, but sixteen IDs per pair instead of four.
Planning reproduced all 64 archived four-ID cases byte for byte first, then checked
that every sixteen-ID case has the same graph, endpoints, routing inputs and exact
pair-demand vector. Flow IDs are globally assigned, so sixteen-ID realizations are
not nested supersets of the four-ID ones.

Each case runs twice with the archived sampling schedules (hash seeds
2000000–2000511; independent replicates 0–511 under master 424242): once with the
calculated FIB, once with the [allocation-weights-v1](../allocation-weights-v1/README.md)
override, which is reconstructed from the archived LP certificates and checked
equal to that study's request. Expected profiles are independent of flow count and
match the four-ID archive to 1e-9 for both weightings. The physical and permitted
optima are unchanged. There are **131,072 realizations**; no new LP was solved.

## Realization factor by flow count

R/E is the mean realized peak over the peak of expected edge loads, actual hash,
512 draws. Four-ID values are the archived ones.

| Case, SprayPoint h=2 | Original weights, 4 → 16 IDs | Installed weights, 4 → 16 IDs | R/P at 16 IDs, original → installed |
| --- | ---: | ---: | ---: |
| Regular16, permutation, equal | 2.001 → 1.414 | 2.850 → 1.916 | 2.685 → 2.129 |
| Regular16, permutation, elephant | 2.703 → 2.675 | 4.106 → 4.040 | 5.080 → 4.490 |
| Regular16, all-pairs, equal | 1.363 → 1.124 | 1.585 → 1.287 | 2.273 → 1.287 |
| Regular16, all-pairs, elephant | 1.705 → 1.719 | 1.942 → 1.958 | 3.476 → 1.958 |
| Grid16, permutation, equal | 1.184 → 1.046 | 1.578 → 1.292 | 1.570 → 1.292 |
| Grid16, all-pairs, equal | 1.167 → 1.067 | 1.130 → 1.064 | 1.538 → 1.064 |
| Irregular16, permutation, equal | 1.120 → 1.035 | 1.000 → 1.000 | 1.050 → 1.000 |

Geometric means over the 24 non-bridge SprayPoint cases, split by flow sizes:

| Flow sizes | Original R/E, 4 → 16 | Installed R/E, 4 → 16 |
| --- | ---: | ---: |
| Equal | 1.192 → 1.066 | 1.349 → 1.188 |
| One 80% elephant | 1.356 → 1.353 | 1.507 → 1.496 |

On the degree-6 permutation witness with equal flows, the maximum-taking effect
falls from +100% to +41% of expectation under the original weights and from
+178% to +87% under the installed weights. The installed profile has many edges
at the bound, so its maximum over noisy edges stays roughly twice as inflated at
every count tested. The independent whole-path sampler agrees with the actual
hash within 1.8% on every installed realization factor.

## Against ECMP at sixteen IDs

Paired mean ratios of SprayPoint h=2 to ECMP, actual hash, win fraction in
parentheses. "Both installed" reweights ECMP with its own LP certificate.

| Family, traffic, sizes | Original / original | Installed / original ECMP | Both installed |
| --- | ---: | ---: | ---: |
| Regular16, all-pairs, equal | 1.157 (0.04) | 0.655 (1.00) | 0.766 (1.00) |
| Regular16, all-pairs, elephant | 1.418 (0.01) | 0.800 (0.97) | 1.071 (0.44) |
| Regular16, permutation, equal | 0.537 (1.00) | 0.426 (1.00) | 0.426 (1.00) |
| Regular16, permutation, elephant | 1.016 (0.87) | 0.898 (0.98) | 0.898 (0.98) |
| Grid16, all-pairs, equal | 1.195 (0.00) | 0.827 (1.00) | 0.991 (0.59) |
| Grid16, permutation, equal | 1.032 (0.37) | 0.849 (0.96) | 0.833 (0.95) |
| Irregular16, all-pairs, equal | 0.988 (0.62) | 0.793 (1.00) | 0.865 (1.00) |

At four IDs the regular16 all-pairs equal case was 0.892 with both reweighted; at
sixteen it is 0.766 with every draw a win. The elephant all-pairs cases remain
near parity or losses once ECMP is reweighted. These are 512 paired draws on one
graph each, not independent graph samples or confidence intervals.

## What this settles and what it leaves open

The realization penalty of the installed optimum is not primarily a four-flow
artifact: it shrinks with more flows at the same rate as the original weights'
penalty and remains larger. This study attributed the rest to the flatness of a
pure min-max optimum. The [hop-work](../allocation-weights-slack-v1/README.md)
and [plateau-energy](../allocation-weights-quadratic-v1/README.md) follow-ups
show that reshaping the plateau does not move it either: the absolute excess of
realized over expected peak is set by the FIB's routing-choice variance, which
no expected-load objective changes. Elephant flows are unaffected by flow count
under either weighting; that is the granularity limit the hash cannot cross.

Follow-ups completed: zero-slack hop minimization improves on the min-max
vertex by about 1.6%, peak slack of 2 to 10% costs more than it returns, and the
plateau-energy QP reshapes the near-maximum set without moving the realized peak.

## Artifacts, reproduction and verification

- [plan.json](plan.json): regenerated-case checks, origin hashes for the gap,
  bound and installed-weights archives, source/binary identity and revision.
- `requests/*-original.json.gz` and `requests/*-installed.json.gz`: complete
  requests; the installed variant adds only the archived override.
- `observations/*.jsonl.gz`: raw integer loads, delivered demand and hop work for
  every realization, with expected edge moments in each header.
- [report.json](report.json): per-case factors for both modes with the four-ID
  reference, paired baseline comparisons and stratum means;
  [verification.json](verification.json): checksums, 64 override reconstructions
  and byte-identical report replay.

```sh
# Read-only replay of the archive: rebuilds every override, checks demand
# invariance against the four-ID archive and re-derives the report.
nix develop -c python analysis/allocation_weights_count.py check docs/sweeps/allocation-weights-count-v1

# Fresh campaign into a new directory; 131,072 simulator realizations.
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/allocation_weights_count.py plan target/allocation-weights-count-replay-v1
nix develop -c python analysis/allocation_weights_count.py run target/allocation-weights-count-replay-v1
nix develop -c python analysis/allocation_weights_count.py analyze target/allocation-weights-count-replay-v1 \
  --result target/allocation-weights-count-replay-v1/report.json
nix develop -c python analysis/allocation_weights_count.py check target/allocation-weights-count-replay-v1

# Focused hermetic check shared with the installed-optimum study.
nix build .#checks.x86_64-linux.allocation-weights --no-link
```

No Rust changed for this study; the runner and binary are those of the preceding
study. A unit test covers demand-matrix invariance under flow subdivision and
case naming. Ruff and the Nix check pass. No VM suite, dependency change or rerun
of the source campaigns was needed. The uncompressed run is in
`target/allocation-weights-count-v1/`.

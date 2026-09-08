# Held-out graphs and fixed-FIB flow-count response

Completed 2026-09-08. Follow-up to the
[edge-ensemble decomposition](../edge-ensemble-v1/README.md).

## Result

The all-pairs/permutation contrast transfers to six new degree-6 graphs, but
the ideal expected-load model is a poor predictor of thin permutation traffic.
Increasing flow count progressively exposes its concentration benefit:

| IDs per pair | All-pairs peak ratio | Hub peak ratio | Permutation peak ratio | Permutation model log error | Permutation direction agreement |
|---:|---:|---:|---:|---:|---:|
| 1 | 1.653 | 1.270 | 1.428 | 0.641 | 3.1% |
| 2 | 1.603 | 1.255 | 1.207 | 0.473 | 12.5% |
| 4 | 1.557 | 1.176 | 1.068 | 0.374 | 27.1% |
| 8 | 1.594 | 1.222 | 0.923 | 0.254 | 60.4% |
| 16 | 1.584 | 1.171 | 0.859 | 0.179 | 85.4% |

Peak ratios are measured SprayPoint / ECMP for `(p,h,ℓ)=(2,2,1)`. Ratios below
one favor SprayPoint. Means give equal weight to each graph after averaging its
matched routing/traffic/hash cases. Log error and direction agreement compare
each actual ratio with its own FIB/matrix expected ratio before averaging.

The expected peak ratios, independent of flow count, are 1.561 all-pairs,
1.177 hub and 0.739 permutation. Capacity-cost ratios are 1.603/1.593/1.624;
concentration ratios are 0.974/0.740/0.458. All-pairs' small concentration saving
cannot repay the extra forwarding work; permutation's much larger saving can.
Separately averaged arithmetic factors need not multiply to the averaged peak
ratio; geometric means are also reported and preserve that identity.

All six graph-level permutation averages lose at one ID and win at 16 IDs.
The population-average crossover lies between the tested counts 4 and 8; this
is not a universal threshold or a guarantee for an individual matrix/hash.
At 16 IDs, 84.4% of matched permutation cases actually beat ECMP.

The expected permutation advantage is not universal either: it holds for 23/24
distinct graph/routing-seed/matrix cells. The exception is the 64-router graph
generated with seed 104729, routing seed 42, traffic seed 909: expected peak
ratio **1.00410**, a small loss rather than a construction failure. Its exact
identity, expected summaries and every paired measured count/hash result are in
[permutation-exception.json](permutation-exception.json).

## What the validation does and does not establish

The algebraic cost × concentration identity is not itself predictive validation.
The predeclared hypotheses were the expected all-pairs loss, expected permutation
win, and falling model error from 1 to 16 IDs. All-pairs loses in every tested
expected and measured h=2/ECMP case. Permutation has the exception above.

For each case define R as measured peak ratio and E as expected peak ratio.
Prediction error is `abs(ln(R/E))`, in natural-log units, not a percentage.
Direction agreement requires the same win/tie/loss classification, with values
within relative tolerance 1e-12 of one treated as ties. Unsupported outcomes
remain in requested denominators and have no invented performance values.

For permutation, mean error falls from 0.641 to 0.179; 91.7% of paired hash
cases improve from 1 to 16. All-pairs error falls 0.085→0.036 and hub
0.156→0.060, with 72.9% and 78.1% of paired cases improving. Every adjacent
count transition is retained, not just endpoints: all-pairs mean error actually
increases from 4 to 8 IDs. More flows are not monotonically better for every
realization.

Two simple prediction controls are included: parity (`R=1`) and capacity cost
alone (assume unchanged concentration). At one permutation ID, both have less
error than the full ensemble model: 0.325 and 0.240 versus 0.641. At 16 IDs,
ensemble error is 0.179 versus 0.190 for parity and 0.648 for cost alone.
Thus the direction transfers much better with more flows, but the model's
quantitative advantage over a parity guess at 16 IDs is still modest.

The model assumes independent weighted next-hop choices. Its peak of expected
edge loads is not the expected maximum realized load, nor an exact expectation
over the deterministic hash. The realization gap includes both finite-flow
effects and possible model mismatch. Flow IDs are globally assigned; count
changes are paired by graph/FIB/matrix/hash seed, not nested flow-ID samples.

## Predeclared scope

[selection.json](selection.json) was written before graph generation or routing:

- Six regular degree-6 graphs: n=16/32/64 × generator seeds 104729/130363.
- Routing seeds 42/72555; traffic seeds 909/910 (all-pairs uses 909 only).
- Hash seeds 271828–271831; flow counts 1/2/4/8/16 per pair.
- SprayPoint p=2, ℓ=1, h=1/2, `bounded-small-v1`; ECMP and SPF-single baselines.
- All-pairs, bidirectional hub and seeded cyclic permutation, total demand n.

NetworkX checked connectedness, degree and non-isomorphism against the old
24-fixture panel and other new fixtures, before routing. No graph was replaced
based on outcomes. This holds out **graphs within one family**, not topology
families or unseen traffic-generation rules. It does not isolate network size
causally or establish performance on arbitrary irregular networks.

There are 4,800 measured rows and 240 expected profiles, all supported. The
existing allocation runner reuses one calculation/path cache per graph/strategy/
routing seed: 48 FIB calculations for measurements, another 48 for ensembles.
All forwarding digests match across traffic matrices, hash seeds and flow counts,
and between expected and measured runners. All offered demand was delivered.

There was no Rust/dataplane change, dependency change, rebuild or VM test. The
existing release binary and its source fingerprint matched the verified prior
study. Only the new bounded campaign ran, plus a single 16-router shard replay
to check reproducibility; earlier campaigns were not rerun.

## Reproduction and retained data

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/ensemble_holdout.py plan target/new-holdout
nix develop -c python analysis/ensemble_holdout.py run target/new-holdout
nix develop -c python analysis/ensemble_holdout.py analyze target/new-holdout --result target/new-holdout/report.json
nix develop -c python -m unittest discover -s analysis -p test_ensemble_holdout.py
```

Use a fresh planning/output directory. Run checks source/binary/input hashes and
resumes completed graph checkpoints. Partial/error files are preserved rather
than overwritten. Analysis requires a fresh report path and never simulates
traffic. The old archived request set is needed only for planning's holdout test.

Retained here:

- [plan.json](plan.json): revision, source/binary/input hashes and workload.
- [requests.json](requests.json): six self-contained requests; generators are
  not needed to reconstruct their physical graphs.
- [panel-summary.json](panel-summary.json): graph identity → generator mapping.
- `observations/*.jsonl`: all 4,800 original measured rows, byte-identical to
  the campaign, including case/FIB/matrix hashes and both baselines.
- [profile-summary.jsonl](profile-summary.jsonl): all 240 expected profiles
  with only the bulky per-edge vectors omitted. These retain everything needed
  for the reported ratio decomposition and prediction comparisons.
- [report.json](report.json): full graph/size/h/baseline/traffic/count summaries,
  paired count transitions, support and raw-shard hashes.
- [verification.json](verification.json): focused tests, replay and archive checks.

The complete local directory `target/ensemble-holdout-v1/` also retains full
per-edge profiles and graph scores. Preserve it before cleaning `target`.
To regenerate a full shard, extract a request and run `edge-ensemble REQUEST`;
to reconstruct a full measured case, use `allocation-case REQUEST INDEX`.
Exception artifacts record those observation indices explicitly.

Three focused Python tests and lint/format checks passed. A separate process
reproduced the same 16-router 800-row measurement shard and 40-profile expected
shard byte-for-byte. Full analysis replay is byte-identical. Prior Rust tests
were not repeated because neither the Rust sources nor binary changed.

## Next research boundary

We now have evidence that the traffic-count effect transfers within degree-6
regular graphs, not just an explanation of the original fixtures. The next
useful extension is a held-out **topology-family** test with heterogeneous demand
sizes, rather than declaring eight IDs sufficient or launching a broad new
parameter sweep. It should explicitly retain the weak-prediction thin-flow cases.

That [family/flow-size experiment](../weighted-transfer-v1/README.md) is now
complete, holding pair totals fixed to isolate unequal flow sizes. It preserves
construction failures and a replayable same-paths win-to-loss witness.

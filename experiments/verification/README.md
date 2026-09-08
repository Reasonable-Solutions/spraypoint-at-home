# Regime-v1 exact feature verification recovery

On 2026-09-22, the campaign finished analysis but failed in the graph-feature
replay portion of `regime_analysis.verify`: `ValueError: feature replay differs`.
The original exact report replay had already passed before that exception.

## Cause and narrow fix

`structural_features` returns `distance_histogram` with integer keys. The JSON
writer sorts those keys numerically, then converts them to strings. Reading the
archive returns string keys, which the next write sorts lexicographically.
For distances 1 through 10, numeric ordering puts 10 last; string ordering puts
it between 1 and 2. Thus `encoded(fresh_features) != encoded(saved_features)`
even though the histogram counts and distances are identical.

The first sorted archived witness is
`012326847a9ddccdb20aa9bb242825934592df5a2514d79214312c8f11641a1e`, a 128-node
graph of diameter 10. A simple 11-node path reproduces the same problem and is
the permanent tiny regression test. The original audit checked all **3,083**
archived scores: **261** needed this key-order correction and **zero** needed
any numerical or other feature changes.

`features.py` converts only newly calculated distance-histogram keys to strings
before serialization. Every comparison still requires exact canonical bytes.
There is no floating-point tolerance, dropped feature, relaxed cut-witness
check, or modification of archived values. Unexpected key types fail closed.

The frozen analysis sources, source fingerprints, protocol, graph fixtures,
simulation checkpoints, selection and reports are intentionally unchanged.
This explicit adapter is used because changing the frozen implementation would
invalidate the campaign's provenance. Future campaigns should normalize JSON
object keys at feature creation before freezing their implementation.

## Commands

From the repository root, in the pinned Nix environment:

```sh
nix develop -c python -m unittest discover -s experiments/verification -p 'test_*.py' -v
nix develop -c python experiments/verification/diagnose.py target/regime-v1
nix develop -c python experiments/verification/audit.py target/regime-v1 target/verification-recovery-v2/score-audit.json
nix develop -c python experiments/verification/resume.py target/regime-v1 --audit target/verification-recovery-v2/score-audit.json
```

The audit is an inexpensive fail-fast pass over unique graph scores, not a repeat
of the full simulation/report pipeline. Its receipt binds the plan, source files
and entire score inventory. Use a new receipt path when sources change. The v1
receipt records the initial audit; v2 uses the final formatted/tested adapter.

The resume command holds the existing exclusive coordinator lock, validates the
original frozen-source and executor activation gates, and then runs only:

1. The original verification routine, with normalized feature keys and progress
   logging. This includes exact report replay, strict-construction consistency,
   independent feature recomputation, and artifact hashing.
2. The original Parquet exporter, only if verification succeeds.

It records the amendment, adapter source hashes, audited score hashes and report
hashes under `target/regime-v1/executors/feature-json-v1/`. These records are
included in the original verifier's artifact manifest. Existing reports must
remain byte-identical through verification; adapter source changes also abort
before export. No simulation or routing work is rerun.

Report replay now emits progress every 10,000 rows; feature replay every 100
graphs. Report-row progress includes discovery, validation, selected-panel
revisits, controls and references, so it is not a unique-job counter.

## Verification evidence

The focused tests reproduce the original failure at distance 10, prove JSON
round-trip equality after normalization, reject changed counts/scalars/schema,
and exercise the original verifier against a tiny archived graph without
rewriting its saved score. Resume tests reject changed audit inventory, plan
and source hashes.

Full verification and export remain separate evidence stages: a successful
unique-score audit alone does not establish that the complete archive is
verified or exported. Follow `spraypoint-regime-v1.service` for live status.

Recovery launched on 2026-09-22 at approximately 08:41 CEST, invocation
`54288955186b444b81b3329a3127597b`. Startup passed the frozen-source, executor
and score-audit gates and entered exact report replay (including its cached
selection check). Seven focused tests and Ruff lint/format checks passed.
`score-audit-summary.json` retains the final 3,083-score audit summary and source
hashes; the complete inventory is in the v2 receipt and campaign amendment.
At handoff, full verification/export are running, not yet claimed complete.

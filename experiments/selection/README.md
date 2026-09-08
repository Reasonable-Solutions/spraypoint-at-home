# Exact selection acceleration, without interrupting the campaign

Update, 2026-09-10 21:33: the full 520-group output matched the original exactly.
The original reference arrived after the accelerated run had finished, so the
saved-output comparison was completed separately without rerunning calculation.
The campaign has now been relaunched with the composed flat-CPU/cached-selector
executor; live verification is tracked by the [guarded handoff](../cached-campaign/README.md).
The measurements and initial-run account below are retained as historical evidence.

This standalone experiment reads `target/regime-v1` and writes only to separate
cache/result directories. It does **not** patch, stop, restart, or replace the
running campaign, its frozen sources, flat-CPU activation, or selection file.

## What the profile found

A predetermined 768-job slice (256 SprayPoint jobs each from n=16/64/256,
degree 6, first discovery long-switch graph) spent 12.9 of 14.1 profiled seconds
in measurement-summary rebuilding. JSON decoding accounted for 4.8 seconds and
sample validation/summarization for 5.3 seconds (nested timings, not additive).
Actual comparisons took only 0.15 seconds. The original 64-entry cache had 619
misses and 809 hits. This is a bounded profile, not a whole-run CPU attribution.

## Implementation

- Graph-local reuse of job metadata, verified summaries and shared baselines.
- A SQLite WAL cache keyed by the SHA-256 of the **compressed input bytes**.
  Every new input hash undergoes the original complete `compact_summary`
  validation. Only the fields needed for comparison are retained afterward.
- Cache namespaces include selector/reference source hashes, Python and NumPy
  versions. Payload hashes detect cache corruption. Changed inputs cannot reuse
  prior content-hash entries; in-process file changes are rejected.
- Original `stats.comparison` and `stats.select` are called unchanged. No new
  approximations, means, quantiles, eligibility rules or tie-breaking rules.
- Independent graph groups run in a bounded process pool (default two workers).
  Results merge in deterministic catalog order. All discovery job files,
  including SPF-single, contribute to the original discovery-input digest.
- Progress reports name completed graph groups, total groups, cache builds and
  hits. A failed worker or reference mismatch fails the run.

The cache retains exact round-tripping float values, original ordered seed
arrays and realization peaks. Warm runs still read/hash input bytes and validate
job/workload/FIB identities; they skip repeated decompression of full measurements
and repeated sample validation only when a verified matching cache entry exists.
The cache is disposable and is not authoritative scientific data.

## Verification and observed timings

See [verification.json](verification.json) and [profile.json](profile.json).

| Check | Original | Accelerated | Equality |
| --- | ---: | ---: | --- |
| 768-job panel, cold cache | 15.69 s | 16.25 s | Exact comparison bytes |
| Same panel, warm cache, pass 2 | 14.28 s | 0.638 s | Exact comparison bytes |
| Same panel, warm cache, pass 3 | 13.61 s | 0.642 s | Exact comparison bytes |
| Complete n16/d3 long-switch stratum, cold, one worker | 23.52 s | 11.33 s | Exact selection bytes |
| Same stratum, warm, two workers | 23.52 s reference above | 1.20 s | Exact selection bytes |

The complete stratum includes four discovery lineages, 36 eligible candidates,
and selects `p2-h1-l1`. Every candidate score and the complete discovery-input
digest agreed, not just the winning tuple.

Thus repeated selection is about 21–22x faster on the panel. Cold-cache gains
depend on reuse: no improvement on the sampled panel, about 2.1x on the complete
stratum. The final row combines caching and parallelism and is **not** a pure
parallel-scaling measurement. These are limited local timings with the original
campaign and unrelated applications still running, not full-campaign speedups.

Three focused unit tests passed: cold/warm equivalence plus invalid new input,
cache-corruption rejection, and retention of exact comparison inputs. Ruff
lint/format checks passed. Existing simulator/VM/GPU tests were not rerun because
the routing and dataplane code is unchanged.

## Full comparison is a separate gate

On 2026-09-10 a full run was launched as
`spraypoint-selection-check-v1.service`, with two workers, CPUQuota=200%, nice 15.
Its result is `target/selection-full-v1/selection.json`, compared against the
original campaign's `target/regime-v1/selection.json` when finished. The report's
`reference_equal` must be true before treating full-dataset equivalence as proven.
If the original file is not yet available, comparison fails rather than claiming
success; retain the separate candidate for a later exact comparison.

**The full comparison was still running when this note was written. No selector
switch has been made.** The current campaign does not automatically consume the
new cache. A future explicit, versioned execution amendment must preserve the
original freeze checks and verify the complete selection output before adoption.

```sh
journalctl --user -u spraypoint-selection-check-v1.service -n 20 --no-pager
systemctl --user status spraypoint-selection-check-v1.service
```

## Reproduce

Use new output directories; the scripts refuse to overwrite existing results.

```sh
nix develop -c python experiments/selection/test_selector.py
nix develop -c python experiments/selection/profile_selector.py \
  target/regime-v1 target/selection-profile-v1
nix develop -c python experiments/selection/verify_selector.py \
  target/regime-v1 target/selection-verify-v1
nix develop -c python experiments/selection/selector.py \
  target/regime-v1 target/selection-full-v1 --workers 2 \
  --reference target/regime-v1/selection.json
```

The full run defaults to a source-versioned cache under
`target/selection-cache-v1`. Reusing that cache with the same sources exercises
the warm path; new cache directories measure first-pass behavior. The complete
stratum timing deliberately uses the original full parameter grid, not a reduced
smoke protocol.

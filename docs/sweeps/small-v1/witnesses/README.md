# Witness study v1: where construction runs out of an inner ring

This preserves the original two graphs, their full catalog scores, eight
construction observations, replayable cases and eight traces from the **existing
Rust calculator**. Routing decisions and the strict/default policy are unchanged.
The [study summary](study-summary.json) records the seed extension, every label
mapping, parameter cells, original per-destination ring states, source/binary
identity and checksums. Full trial rows also remain in
`target/witness-study-v1/report.json`.

## The initial contrast survives, but 0/4 was not impossibility

Both witnesses use `(p,h,ℓ)=(1,1,1)` and `bounded-small-v1`.

| Trial set | Low witness | High witness |
| --- | ---: | ---: |
| Original seeds 0, 1, 42, 72555 | 0/4 | 4/4 |
| Original labels, seeds 0–255 | 60/256 | 256/256 |
| 16 relabelings, seeds 0–63 per labeling | 274/1024 | 1024/1024 |
| Success count range across those relabelings | 9–24 / 64 | 64 / 64 |

These are deterministic trial counts, not exact probabilities or independent
random graph samples. Relabelings use the recorded SHA-256 ordering scheme and
preserve edge identities and metadata. They are not exhaustive over labelings.

The high witness is a seven-cycle with one attached leaf. The low witness is a
five-cycle with a one-edge branch and a two-edge branch. Thus, although the
original coarse scores agree, **full degree distributions already distinguish
them**: high has counts `{1:1, 2:6, 3:1}`, low has `{1:2, 2:4, 3:2}`. Their pairwise
distance histograms and betweenness distributions also differ. Both happen to
have the same mean pairwise distance, 61/28. There is no need to invoke an
unmeasured spectral feature to establish that they differ structurally.

## Exact failure mechanism, original labels

In the low witness, the cycle is `2–3–4–6–7–2`; the attached branches are `7–0`
and `6–5–1`. The calculator chooses one new waypoint per parent at ℓ=1, then
forms the inner ring from unassigned neighbors of the last waypoint level.

For destination 6, W0 is `{4,5,7}`. Parent 4 must choose 3; parent 5 must choose 1.
Parent 7 chooses between 0 and 2:

| Parent 7 chooses | W1 | Inner ring | Outer ring | Result for destination 6 |
| ---: | --- | --- | --- | --- |
| 2 | `{1,2,3}` | empty | `{0}` | Reject |
| 0 | `{0,1,3}` | `{2}` | empty | Construct |

The rejection is not physical disconnection: leaf 0 is connected through 7.
It is **incompatibility with the constructed ring partition**: an outer router
exists, but there is no inner-ring target to point toward. Seed 0 takes the
rejecting choice; see [its full trace](low-seed-0-trace.json).

For destination 7, W0 is `{0,2,6}`. Parent 0 has no eligible candidate (explicitly
allowed to shorten under bounded-small-v1); parent 2 must choose 3. Parent 6
chooses between 4 and 5:

| Parent 6 chooses | W1 | Inner ring | Outer ring | Result for destination 7 |
| ---: | --- | --- | --- | --- |
| 4 | `{3,4}` | empty | `{1,5}` | Reject |
| 5 | `{3,5}` | `{1,4}` | empty | Construct |

Seed 1 takes this rejecting choice; see [its full trace](low-seed-1-trace.json).
All original seeds were also traced with each destination isolated, because a
normal calculation stops at its first error. Original failure destinations:
0→6, 1→7, 42→7, 72555→6. A focused regression checks all eight destinations for
seeds 0–63: rejection occurs exactly at the two bad choices described above;
the other destinations construct successfully in those trials.

This explains the local mechanism, not a universal graph classifier. The high
witness's [seed-0 trace](high-seed-0-trace.json) retains viable inner rings wherever
outer routers exist. Its observed seed/relabeling robustness is not proof over
all possible hash seeds.

## Parameter surface on these two witnesses

We ran all p,h in 1–3 and ℓ in 0–7, using the four original seeds: **576 cases**.
The following support counts are identical for each tested h:

| p | ℓ | Low | High |
| ---: | --- | ---: | ---: |
| 1 | 0 | 4/4 | 4/4 |
| 1 | 1 | 0/4 | 4/4 |
| 1 | 2–7 | 0/4 | 0/4 |
| 2–3 | 0–7 | 4/4 | 4/4 |

More requested levels are not automatically better: the high witness loses
support at p=1, ℓ≥2 for all four original seeds. Increasing p addresses these
cases; increasing h does not. The observed error occurs during ring formation,
before h limits pointing nexthops. These are construction results only, with
no new traffic performance claim. Higher requested levels may stop early under
the explicit bounded policy; success does not imply all requested levels were
realized. Full response surfaces across graph populations and traffic matrices
remain separate work.

## Reproduce

```sh
nix develop -c cargo build -p spraypoint-experiments
nix develop -c cargo run -p spraypoint-experiments -- trace docs/sweeps/small-v1/witnesses/low-case.json --seed 0

# New directory required. 3,208 small construction calls, no traffic simulation.
nix develop -c python analysis/witnesses.py target/new-witness-study

# Focused regression tests; no VM suite required.
nix develop -c cargo test -p spraypoint-experiments --test witnesses
```

`trace CASE.json [--seed N]` returns the normalized replay case and its digest,
the actual calculation result (including rejection), ordered frontiers,
eligible candidate ranks, selected candidates, ring membership and first error.
Candidate hash fields are full u64 values: use an integer-preserving JSON reader,
not JavaScript Number conversion. Rank snapshots sort copies only. Normal
calculation does not allocate or retain trace events; opt-in traces are
unbounded and intended for small diagnostic cases.

Original full-graph traces retain the original endpoint set. The isolated
destination runs in the summary intentionally narrow that set and do not claim
whole-graph forwarding success. Study trials reuse the binary directly; they
do not implement independent waypoint or pointing logic in Python.

## Verification and next step

- All eight original results match; all four successful FIB digests match the
  previously recorded campaign values.
- Traced and untraced results match under 64 generated property cases spanning
  strict/bounded policies, parameter changes and edge failures.
- Candidate selections match the lowest-ranked eligible sets; traces are
  byte-identical across independent CLI processes.
- The two local rejection conditions pass 512 isolated-destination checks.
- Python tests check deterministic, identity-preserving relabeling and retention
  of zero-support parameter cells in the archival summary.
- Verification passed: 13 existing core tests, four focused witness tests
  (including the property test), two Python tests, Ruff and focused Clippy with
  warnings denied. Archived trace/fixture SHA-256 values match the study record.
  No full campaign, VM tests or packet-performance tests were rerun.

Next, test whether the identified **residual routers with no inner-ring target**
mechanism can be predicted from destination-local structure on other graphs.
Use full degree and distance profiles as inexpensive starting baselines. Do not
fit a general explanation to this pair alone. No routing fallback or allocation
change has been introduced to make the witnesses succeed.

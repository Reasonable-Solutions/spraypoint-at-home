# Forced-coverage refinement

We refined the p=1, ℓ=1 topology-only obstruction filter by requiring that **at
least one residual component can be left unselected while every active parent
still has an eligible choice**. No routing decisions, hashes or dataplane
behavior were changed.

This pass reused the saved 95,716 destination profiles and the outcomes of
48,448 original trials across all 12,112 connected 2–8-node graphs. It executed
**zero routing calculations, traffic simulations or VM tests**. Input/output
checksums, code identity, counts, strata and example profiles are preserved in
the [report](report.json). Full rescored profiles are local at
`target/coverage-refinement-v1/coverage.jsonl`, not in the earlier ClickHouse or
Parquet projections.

## Results

As before, evaluation excludes the two original witness graphs. A positive
observed label means at least one rejection among seeds 0, 1, 42 and 72555.

| Measure | Previous shallow-component flag | Avoidable-component refinement |
| --- | ---: | ---: |
| Flagged graphs with an observed failure | 7,802 | 7,802 |
| Flagged graphs with no observed failure | 2,990 | 694 |
| Unflagged graphs with an observed failure | 0 | 0 |
| Unflagged graphs with no observed failure | 1,318 | 3,614 |
| Precision against these four-seed labels | 72.3% | 91.8% |

The refinement removes 2,296 flags on observed-success graphs, a **76.8%**
reduction, without missing any of the 21,852 archived rejection events. Every
rejected destination—not merely another destination on the same graph—still
satisfies the refined condition.

Within this census the new graph flag agrees with all four-seed labels for
n=2–6 and for all trees. The 694 remaining flagged-but-unobserved graphs consist
of 23 seven-node and 671 eight-node graphs; 693 are multicyclic and one is
unicyclic. These are descriptive counts on an already explored population, not
held-out statistical validation or a universal correctness/suitability claim.

## Definition and why it is necessary

Retain the previous notation: R = G − N[d], k is the number of parents with
nonempty waypoint candidate sets, and S is the union of residual components
that contain only distance-two vertices and have size at most k.

For each proposed omitted component C, test every active parent u:

`remaining_choices(u,C) = |candidates(u) ∩ (S \ C)|`

If any parent has zero remaining choices, that omission is blocked. The refined
flag requires the previous shallow-component flag and at least one component
with no blocking parent. In a real empty-inner obstruction, the selected W1 is
a nonempty union of complete residual components and leaves some component C
untouched. Every actual parent choice then belongs to S outside C, so the test
is necessary.

The test is **not sufficient**: giving each parent an available choice does not
prove that choices can collectively cover every vertex in every selected
component. It also does not predict which choices the deterministic hash makes.
No hash seeds or observed outcomes enter this predicate.

The rule remains limited to the one-level p=1 bounded-small-v1 construction.
We have not generalized the claim to p>1, ℓ>1, other policies or traffic load.

## Coverage slack

Each omission records:

- `omitted_component`: the candidate unselected component's node IDs.
- `blocking_parents`: parents with no eligible choice outside that component
  in S; parents with no original candidates are inactive and excluded.
- `minimum_choice_slack`: min(remaining choices − 1) over active parents;
  null if there are no active parents. −1 blocks the omission; zero supplies
  exactly one choice per parent and suffices for this necessary test.

This is a **topology-only choice margin**, distinct from post-construction
`inner_outer_balance`. Nonnegative coverage slack does not establish a complete
coverage assignment or capacity headroom.

The preserved [five-node path](../obstruction/risk_without_observed_failure-case.json)
explains the improvement. At its center, the two residual components are both
forced by different parents. Omitting either leaves one parent with zero
choices: both omission margins are −1. The previous flag marked this graph as
risky; the refinement correctly rules out this obstruction.

## Remaining example

The smallest remaining flagged-but-unobserved graph, selected by (n,m,graph ID),
has seven nodes and eight edges:
`af110e3c28bb883fdd7f2cca23563ee3d998cf61ac07f370ac0859bfc52a9c7c`.
Its [catalog](remaining_unobserved_risk-catalog.json) and
[replay case](remaining_unobserved_risk-case.json) are preserved. All four
original seeds succeeded. This pass did not execute extra seeds, so we do not
know whether its remaining flag represents a rare realizable rejection or an
insufficient static condition.

Next: distinguish those explanations by checking whether a proper union of
residual components can actually be covered by one choice per parent. That
requires collective coverage, not just the per-parent availability tested here.
Only then interpret the remaining gap as seed sensitivity where appropriate.

## Reproduce and verification

```sh
nix develop -c cargo build --release -p spraypoint-experiments
nix develop -c python analysis/coverage_refine.py target/new-coverage-refinement
nix develop -c cargo test -p spraypoint-experiments --test coverage
nix develop -c python -m unittest discover -s analysis -p test_coverage_refine.py
```

The runner verifies the original audit and catalog SHA-256 values before
rescoring; no live ClickHouse connection is needed. It refuses an existing
output directory and checks complete graph/trial coverage, preservation of the
old confusion matrix, and every archived rejected destination.

Focused Rust tests pass for the forced-path counterexample and both original
failure locations. A property test enumerates every possible candidate union
on 64 generated tiny graph cases, independently of hash selection, and confirms
that every feasible empty-inner obstruction satisfies the refinement. This is
a finite-set reference test, not an alternative routing implementation. Python
tests cover denominators, missing/duplicate records and missed rejections.
Focused Clippy and Ruff pass. Existing successful construction, graph-library
and VM suites were not rerun.

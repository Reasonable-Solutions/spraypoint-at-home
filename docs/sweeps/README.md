# First parameter sweep: 128-router fabrics

SprayPoint substantially reduces peak link load for a many-flow permutation
workload on the denser fabrics in this sample. That benefit reverses for elephant
flows and does not transfer to hub, clique, or all-pairs traffic. Construction
robustness and safe transitions between FIBs remain separate constraints.

This campaign ran 7,200 construction cases, 13,200 paired traffic comparisons, and
204 completed recovery schedules, plus four rejected held-out constructions.
All raw observations, including rejections, are retained. The
[generated tables](summary.md) contain the complete aggregates;
[verification](verification.json) records selected normal-CLI cross-checks;
[manifest](manifest.json) records source and data hashes.

## Findings

The following configurations minimize median peak-load ratio for **permutation
traffic with 16 equal flows per pair**, among configurations passing the initial
construction screen. Selection uses the same 20 cases as the traffic measurements,
so these are exploratory fitted results, not held-out performance estimates.

All load/work ratios below are **SprayPoint / SPF**, calculated for each matched
case before taking the median. A peak ratio below 1 means a lower busiest-link load.

| Degree | Selected p / h / levels | Peak ratio, 16 equal permutation flows | Peak ratio, 16 elephant permutation flows | Peak ratio, 4 equal all-pairs flows | Demand × hops ratio, equal permutation |
|---:|---|---:|---:|---:|---:|
| 4 | 1 / 2 / 1 | 0.967 | 1.120 | 1.680 | 1.510 |
| 8 | 4 / 2 / 1 | 0.615 | 1.146 | 1.400 | 1.468 |
| 16 | 4 / 4 / 1 | 0.480 | 1.200 | 1.707 | 1.700 |

**Traffic shape matters more than a single winning parameter set.** The degree-8
and degree-16 selections lower peak load in all 20 equal-16-flow permutation
cases. They cost roughly 47% and 70% more total demand × hops, respectively. The
median per-case p95 hop stretch is 3 for all three selections. With all-pairs
traffic, every selected configuration increases peak load in every sampled case.
SPF already distributes this broad traffic over short paths; these observations
are consistent with SprayPoint's longer paths adding load without a compensating
hotspot benefit. This is an interpretation of the measurements, not a throughput
or optimality proof.

**Flow granularity can reverse the result at fixed total demand.** At degree 16,
the selected configuration's median peak ratio moves from 1.500 with one flow per
permutation pair to 0.714 / 0.480 / 0.350 with 4 / 16 / 64 equal flows. Giving one
flow 75% of each pair's demand changes the 16-flow ratio to 1.200. Degree 8 changes
from 0.615 to 1.146 under the same unequal-demand treatment. The sampled path counts
are unchanged by changing demands: the simulator hashes per flow, and an elephant
stays on its selected path. Counting available or sampled paths alone therefore
overstates the benefit for this workload.

**More levels are not a safe default.** At degree 4, p=2 with one level passes all
healthy, single-link, and single-router cases, but only 15/20 random-two-link cases
and 0/20 adjacent-two-link cases. Two levels fail even on healthy fabrics. At
degree 8, p=2 with two levels passes 19/20 healthy cases and 17/20 adjacent-two-link
cases; p=4 with two levels fails all cases. At degree 16, p=4 with two levels also
fails all cases. All 2,199 screen rejections are `insufficient waypoint candidates`;
there are no invalid-FIB/verifier failures. In this screen, h changes performance
but never changes construction acceptance.

**The initial screen was insufficient to establish reliability.** The selected
degree-8 p=4/h=2/L=1 configuration passes all 100 screen cases but fails on adjacent
link failures in all four fresh topology/routing combinations. Both fresh graphs
leave a waypoint parent with insufficient candidates. Degree-4 and degree-16
selections pass all tested held-out cases. A production degree-8 default cannot be
justified by the fitted peak-load result; p=2/L=1 is a useful more conservative
candidate for a larger, independent failure screen, not an already-proven fix.

**Correct final FIBs do not make intermediate updates loop-free.** On the held-out
recovery panel, transient loops occur in 40/96 accepted SprayPoint schedules and
31/108 SPF schedules. The different denominators reflect four rejected SprayPoint
constructions, each excluded from all three update orders. These counts describe
the selected schedules, not independent estimates of a deployment failure rate.
Five SprayPoint schedules temporarily lose more reachable demand than immediately
after the fault. All completed schedules eventually deliver all physically reachable
demand. Ordering changes disruption, but ascending, descending, and hashed orders
do not provide a general loop-freedom guarantee.

The largest observed loop affects 12,288/524,288 demand units (2.34%) at one
snapshot, on degree 4, graph seed 101, routing seed 404, two adjacent failed links,
and descending reconciliation. It is recovery row 32, retained as
[transient-loop.json](transient-loop.json). Its worst total reachable-demand loss
is 4.69%, and stable delivery arrives at reconciliation step 126. This is mixed
old/new state across routers; it does not contradict verification of either
complete FIB. SPF also exhibits this class of transient loop.

## Method and bounds

- Four 128-router regular graphs per degree: degrees 4/8/16 and graph seeds
  0/1/42/72555. The generator uses degree-preserving edge swaps and is not uniform
  over regular graphs. One host attaches to each router; links have equal capacity
  1000 and latency 1.
- Routing seeds 0/1/42/72555/20260907 are crossed with graph seeds, giving 20
  combinations, not 20 independent graphs. Routing seed controls both waypoint
  choice and flow hashing. Traffic seed 909 is fixed separately across configurations.
- Construction: p and h each 1/2/4; levels 1/2/automatic, omitting undefined p=1
  automatic settings. Design degree stays fixed after failures. Five states are
  healthy, one link down, one router down, two hash-selected links down, and two
  links adjacent to a hash-selected router down. Fault locations are fixed per
  graph across parameters and routing seeds. This samples failure locations; it
  does not exhaust every single or double failure. SPF succeeds on all 60 distinct
  physical screen topologies as an unconditional control.
- Traffic: retain all configurations accepted in all 100 screen cases, collapsing
  equivalent automatic/explicit levels. This leaves 33 configurations. Each uses
  the same topology, hosts, flows, demands, flow IDs, and routing seed as its paired
  SPF control. All traffic cases deliver every offered flow under both strategies.
  Traffic performance is conditional on the construction screen, whose rejected
  cases remain visible separately.
- Permutation and hub traffic use 1/4/16/64 flows per pair; clique and all-pairs use
  1/4. Every active pair offers exactly 4096 demand units regardless of flow count.
  Uniform flows split that equally; elephant mixtures give one flow 3072 and split
  the remaining 1024 across the others. The one-flow mixture is not duplicated.
  Clique selects half the hosts by hash, not by topological proximity. Permutation
  is a single cycle through the hash-ordered hosts. These are synthetic workloads.
- Recovery: select the lowest median peak-load ratio on equal-16-flow permutation
  traffic per degree, breaking ties lexicographically by (degree,p,h,levels).
  Fresh graph seeds 101/202 and routing seeds 303/404 give four combinations per
  degree. Use link/router/adjacent-two-link faults and ascending/descending/hashed
  router update orders. Traffic is permutation with four equal flows per pair.
  Down routers lose their FIB. Every live router is visited once, including no-op
  visits; each visit applies its complete operation plan. Construction errors are
  retained and never replaced by automatic SPF fallback.
- Recovery step 0 observes stale state after all physical failures. Later steps
  reconcile individual routers against one common, current view. Operations
  within a router are not separately observed. Lost-demand steps sum snapshot
  deficits, including step 0; they are not time, bytes, or a convergence latency.
  Physically unreachable demand is recorded separately. The scalar looped-demand
  metric includes all active flows; the quoted worst case has no unreachable pairs.
- Hop stretch is actual hops divided by physical shortest-path hops, for delivered
  flows. Its quantiles are unweighted by demand. Demand × hops counts every
  traversed hop, including finite prefixes of dropped/looped traces. Path diversity
  counts distinct delivered paths/first hops, not disjoint paths. FIB JSON size is
  serialized bytes, not heap use or hardware resource consumption.
- Quantiles use nearest rank. All descriptive distributions reuse four base graphs
  and one traffic seed; no confidence interval or universal probability claim is
  made. Fixed degree, fixed router count, equal capacities, and the absence of
  queues/congestion control limit generalization. Utilization can exceed one and
  represents placement of offered demand, not measured throughput or packet loss.

## Reproduce

No new dependencies or runtime behavior changes are required. Run from the
repository root in the pinned development shell:

```sh
mkdir -p target/sweep-rerun
nix develop -c cargo run -p spraypoint-sim --example sweep --release -- screen target/sweep-rerun/screen.jsonl
nix develop -c cargo run -p spraypoint-sim --example sweep --release -- traffic target/sweep-rerun/traffic.jsonl target/sweep-rerun/screen.jsonl
nix develop -c cargo run -p spraypoint-sim --example sweep --release -- recovery target/sweep-rerun/recovery.jsonl target/sweep-rerun/traffic.jsonl
nix develop -c python3 docs/sweeps/summarize.py target/sweep-rerun > target/sweep-rerun/summary.md
```

The harness refuses to overwrite output files. Each phase can run separately.
Records are deterministic and omit wall-clock timings. SHA-256 hashes in the
manifest cover uncompressed JSONL and reproducible gzip archives (empty gzip
filename, timestamp zero). Large raw files are stored compressed in source;
`summarize.py` and `verify.py` transparently read either form.

Materialize any row from an uncompressed dataset as a standalone scenario, using
one-based row numbers, then use the ordinary replay CLI:

```sh
nix develop -c cargo run -p spraypoint-sim --example sweep --release -- replay target/sweep-rerun/recovery.jsonl 32 /tmp/sweep-case.json
nix develop -c cargo run -p spraypoint-sim --release --bin spraypoint-sim -- replay /tmp/sweep-case.json --output /tmp/sweep-result.json
```

The committed loop example can be replayed directly:

```sh
nix run . -- replay docs/sweeps/transient-loop.json --output /tmp/sweep-loop-result.json
```

Verification builds both executables, regenerates selected cases, and checks them
through the normal CLI. Recovery comparisons cover every step's loss/loops and
operation counts; traffic comparisons include an independent Python BFS for hop
stretch and both paired strategies. Expected construction errors are also replayed.

```sh
nix develop -c cargo build -p spraypoint-sim --release --bin spraypoint-sim --example sweep
nix develop -c python3 docs/sweeps/verify.py docs/sweeps
```

Validation passed: all 52 Rust tests, the Nix tests/Clippy/formatting checks, Python
lint/format checks, and normal-CLI checks of eight selected rows plus two SPF
baselines. Source/data hashes and exact table regeneration from the compressed
archives were verified. The ordinary Rust suite includes measurement equivalence
and constant-demand checks. No kernel changes were made; VM checks were not rerun
for this campaign.

## Next experiments

1. Broaden the independent failure panel around degree-8 p=2 versus p=4, and vary
   router count. The held-out rejection is more consequential for production than
   the fitted load win.
2. Investigate an update protocol with an explicit transient-safety argument,
   then sweep it against these retained mixed-FIB loop cases. Picking an arbitrary
   router order is insufficient. *(Closed via reverse-Kahn wave staging
   `ReconcilePlan::staged_between` in `crates/spraypoint-core/src/reconcile.rs`,
   mechanized in `lean/SpraypointProofs/ContextSafety.lean` and swept across all
   204 retained schedules in `analysis/verify_hitless_ofib.py`: `0 / 96` SprayPoint
   and `0 / 108` SPF transient loops in 5–6 parallel waves.)*
3. Add independently seeded, application-shaped demand matrices and examine
   elephant handling. Any packet spraying or flowlet experiment would require
   extending the model; changing the number of flow IDs is not equivalent.

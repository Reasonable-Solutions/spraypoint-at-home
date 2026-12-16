# Part 3: Testing Every 8-Node Graph in Existence — Why Connected Networks Reject SprayPoint

*Part 3 of [SprayPoint at Home](./). Previous: [Part 2: Same FIB, Real Packets](02-same-fib-real-packets.md). Next: [Part 4: Why More Paths Can Make Your Network 50% Worse](04-more-paths-higher-load.md).*

At the end of [Part 2](02-same-fib-real-packets.md), a 128-router degree-8 SprayPoint configuration (`p=4, h=2, L=1`) sailed through 100 healthy and faulted screening topologies, then failed construction on **4 out of 4 fresh held-out graphs** when two links adjacent to a single router went down.

Sampling random regular graphs and squinting at aggregate rejection rates wasn’t going to tell me *why* connected graphs break SprayPoint’s construction rules. In a sampled sweep, you never know whether a rejection happened because the graph was too small, because its expansion was too weak, because the parameters were greedy, or because you got unlucky with a hash seed.

Below nine vertices, however, you don’t have to sample. The total number of connected, non-isomorphic simple undirected graphs with $n = 2 \dots 8$ vertices is:

$$1 + 2 + 6 + 21 + 112 + 853 + 11{,}117 = \mathbf{12{,}112\text{ graphs.}}$$

So I built [`spraypoint-graph`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-graph) and [`spraypoint-experiments`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments) around `nauty 2.9.3` (`geng -cq -l` and canonical `labelg`), computed exact `u128`-rational structural invariants on every single one of those 12,112 topologies, and ran a **2,814,552-case** census ([`docs/small-networks.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/small-networks.md), [`docs/sweeps/small-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/README.md)).

What came back killed two of my pet hypotheses on day one—and led to an exact topological characterization of how SprayPoint’s ring partition breaks.

---

## Separating degenerate-parameter strictness from true structural failure

Before running 12,112 small graphs through the calculator, I had to separate two very different reasons strict SprayPoint says `Unsupported`:

1. **Trivial degree exhaustion:** If a graph has a degree-2 router and you demand $p = 2$ *new* waypoints outside $t$ and $\text{WP}_0$, a parent with only one unassigned neighbor fails immediately.
2. **Structural ring breakdown:** Even if you let low-degree parents take *up to* $p$ available candidates and stop before appending an empty waypoint level, can the resulting rings still form a valid, loop-free pointing DAG?

To study the second question cleanly without polluting the production simulator or router daemons, I added an explicitly opt-in research policy: **`bounded-small-v1`** (`ConstructionPolicy::BoundedSmallV1`). Under `bounded-small-v1`:

- $p \ge 1$ means **up to $p$** eligible candidates (with identical SplitMix64 ranking).
- Explicit $\ell = 0$ is permitted (where $\text{WP}_0 = N(t)$ points directly to $t$, $\text{IR}$ is distance-2 nodes, and $\text{OR}$ is everything farther).
- If a waypoint expansion produces an empty frontier, construction stops cleanly at the last non-empty level rather than aborting.
- **No `SPF` fallback and no fake inner rings:** if $\text{OR}$ is non-empty and $\text{IR}$ is empty, construction still fails with `Unsupported("outer ring has no inner-ring target")`. And wherever `Strict` succeeds, `BoundedSmallV1` is tested to produce the **exact same `ForwardingState`**.

Across the staged `small-v1` campaign—2,020,152 construction census cases across all 12,112 graphs plus 794,400 traffic/failure panel rows—every single supported case passed the core all-choices verifier, delivering **106,896,952 flows** with **zero** routing-correctness failures (checked by ten independent ClickHouse audit queries in [`clickhouse-findings.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/clickhouse-findings.md)).

Yet **297,134** census constructions still rejected! Even with shortened fanouts and early level stopping, small graphs were failing in droves.

---

## Parameters help—but support isn’t even monotonic in $p$

Across all 11,117 connected 8-node graphs and four routing seeds (`0, 1, 42, 72555` = 44,468 trials per row) at $h = 1$:

| Waypoint fanout $p$ | $\ell = 0$ | $\ell = 1$ | $\ell = 2$ |
| ---: | ---: | ---: | ---: |
| **1** | 100.00% | 54.78% | 37.01% |
| **2** | 100.00% | **85.87%** | **80.66%** |

Two surprises jumped out of the parameter response surface ([`parameters/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/parameters/README.md)):

1. **Raising $p$ is not a pointwise rescue.** Increasing $p$ from `1` to `2` at $\ell = 1$ lifts census support from 54.8% to 85.9%. On the 129-graph matched traffic panel ($h = 2, \ell = 1$), $p: 1 \to 2$ rescues **125** failed graph/seed cases—**but breaks 5 cases that succeeded at $p = 1$!** Recruiting *more* nodes into $\text{WP}_1$ can swallow the very vertices that were supposed to serve as the Inner Ring for everyone else.
2. **Deeper levels mostly mirage-stop on small graphs.** Requesting $\ell = 2$ loses support everywhere, and at $(p = 2, \ell = 2)$ **97.09%** of "successful" $n = 8$ cases actually hit an empty frontier and stop early on at least one destination. Meanwhile, varying pointing fanout $h$ never changed a single construction verdict across all 4,508 distinct panel fingerprints—because rejection happens during *ring formation*, before $h$ ever trims pointing nexthops.

---

## The twin witnesses that broke "expansion explains it"

The sharpest surprise came from SQL query `10_same_scores_different_support` in [`clickhouse-findings.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/clickhouse-findings.md).

Since SprayPoint was designed for expanders, my working assumption was that exact edge expansion $\min_{|S| \le n/2} |\partial S|/|S|$ and conductance would cleanly separate viable small graphs from broken ones. Instead, the database returned seven connected 8-node, 8-edge unicyclic graphs sharing **identical** coarse structural scores:

- Vertices $n = 8$, edges $m = 8$
- Minimum degree `1`, maximum degree `3`
- Diameter `4` (and identical mean pairwise hop distance `61/28`!)
- Edge connectivity `1`, vertex connectivity `1`
- Exact edge expansion **`0.5`**, exact conductance **`0.25`**

At $(p, h, \ell) = (1, 1, 1)$, graph `61afb16f…` ("high witness") constructed on **4/4** seeds. Graph `a6b84089…` ("low witness") constructed on **0/4** seeds.

Before jumping to grand conclusions, I built a non-intrusive step-by-step trace mode (`spraypoint-experiments trace`) and audited both graphs across more seeds and relabelings ([`witnesses/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/witnesses/README.md)). That investigation immediately forced two self-corrections:

1. **Coarse degree bounds hid different degree histograms.** Both graphs had $\delta = 1, \Delta = 3$, $n = 8, m = 8$, and mean distance `61/28`, *but* they aren’t co-degree: the high witness is a **7-cycle with one leaf** (`{1:1, 2:6, 3:1}`), whereas the low witness is a **5-cycle (`2–3–4–6–7–2`) with a 1-edge branch (`7–0`) and a 2-edge branch (`6–5–1`)** (`{1:2, 2:4, 3:2}`).
2. **`0/4` was seed bad luck, not impossibility!** Extending from 4 seeds to 256 seeds gave **60/256** successes on the low witness versus **256/256** on the high witness (and `274/1024` across 16 SHA-256 relabelings $\times$ 64 seeds).

Why did 196 out of 256 seeds fail on that 5-cycle-with-two-branches? Reading [`low-seed-0-trace.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/witnesses/low-seed-0-trace.json) made the mechanism obvious:

```text
          0 (leaf)
          │
     3 ── 2
     │    │
     4 ── 6 ── 5 ── 1 (leaf)
      \  /
       7      (5-cycle is 2-3-4-6-7-2, with 7-0 and 6-5-1 attached)
```

Look at destination **`6`** at $(p, h, \ell) = (1, 1, 1)$:
- **`WP0`** (neighbors of `6`) is `{4, 5, 7}`.
- Now each parent in `WP0` picks $p = 1$ unassigned neighbor for **`WP1`**:
  - Parent `4` has only one unassigned neighbor (`3`), so it must pick `3`.
  - Parent `5` has only one unassigned neighbor (`1`), so it must pick `1`.
  - Parent `7` has **two** unassigned neighbors: leaf `0` and cycle node `2`.

Watch what happens depending on parent `7`’s hash coin-flip:

| Parent `7` picks | Resulting `WP1` | Inner Ring (`N(WP1)` unassigned) | Outer Ring (remaining) | Outcome |
| :---: | :---: | :---: | :---: | --- |
| **`0`** | `{0, 1, 3}` | `{2}` (neighbor of `3`) | $\emptyset$ | **Valid FIB!** |
| **`2`** | `{1, 2, 3}` | **$\emptyset$** (`1, 2, 3` have no unassigned neighbors!) | **`{0}`** | **`Unsupported`!** |

Look at the second row. Leaf `0` is physically connected to destination `6` in two hops (`0 -> 7 -> 6`). Nothing in the physical network is partitioned! Yet because parent `7` picked `2` instead of `0`, `WP1 = {1, 2, 3}` has **zero edges back out to the unassigned residual graph**, leaving `Inner Ring = ∅` while `Outer Ring = {0}` has nowhere to point!

The exact same failure mode—not physical disconnection, and not insufficient degree—is also what kills **4-spine Clos topologies** (`K_{12,4}` and `K_{28,4}` fail `0/4` seeds at `(2, 2, 1)` in [`allocation-scale-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-scale-v1/README.md) with `outer ring has no inner-ring target`!). Crucially, this obstruction belongs specifically to AWS’s uncoordinated `(p, h, ℓ)` waypoint-ring recruitment—not to two-context `Spray -> Pointing` routing itself, which reaches `100.00%` admissibility across all 12,112 graphs and Clos fabrics once `WaypointRings` is swapped for `ShortestPathDag` or `Slack1Dag` in [Part 14](14-swapping-the-dag-underneath.md).

---

## Auditing all 12,112 graphs—and building a 91.8%-accurate static filter

Did this single witness pair explain the entire $n = 2 \dots 8$ census, or was it just a quirk of unicyclic graphs with leaves?

I ran a full population obstruction audit across all **12,112 graphs $\times$ 4 seeds = 48,448 trials** (`26,596` supported, `21,852` rejected) and cross-checked all **95,716** destination-local residual graphs against NetworkX ([`obstruction/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/obstruction/README.md)).

**Every single one of the 21,852 rejections** at $(1, 1, 1)$ followed the exact same topological law:

Let $R = G - N[d]$ be the residual graph after removing destination $d$ and its closed neighborhood $\text{WP}_0 \cup \{d\}$. At $\ell = 1$, $\text{WP}_1 \subseteq R$ is chosen from distance-2 vertices, and the Inner Ring is the external vertex boundary of $\text{WP}_1$ inside $R$. For the Inner Ring to be empty while the Outer Ring is non-empty:

1. **$R = G - N[d]$ must be disconnected**, and
2. **$\text{WP}_1$ must be a non-empty union of *entire* connected components of $R$**, leaving at least one other component of $R$ completely untouched!

Notice two immediate corollaries that wrecked naive heuristics:
- **Leaves are not required:** **4,254 out of 8,025 leafless graphs** fail! The minimal leafless counterexample is complete bipartite **$K_{2,3}$** (5 nodes, 6 edges, preserved in [`leafless_failure-case.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/obstruction/leafless_failure-case.json)): deleting a 2-side node and its three neighbors leaves the *other* 2-side node isolated in $R$!
- **Fewer inner-ring routers than outer-ring routers (`|I| < |O|`) is completely fine:** **20,855** destination constructions succeeded with negative `|I| - |O|` balance, because multiple outer-ring routers can point toward the *same* inner-ring target.

Can we predict this risk purely from static graph structure—without running SprayPoint or picking hash seeds?

In Pass 1 (`obstruction.py`), flagging graphs where some destination $d$ has a disconnected $R = G - N[d]$ whose active parents all touch small ($\le k$), purely distance-2 components caught **100% of the 7,802 failing graphs** (zero false negatives!), with 2,990 false positives (**72.3% precision**).

Why did 2,990 graphs survive despite having disconnected shallow components? The minimal false positive was **$P_5$**, the 5-node path (`0–1–2–3–4`). For center node `2`, $N[2] = \{1, 2, 3\}$ and $R = \{0\} \sqcup \{4\}$—two shallow singleton components! Why can $P_5$ *never* fail on *any* seed? Because parent `1` is **forced** to pick `{0}` and parent `3` is **forced** to pick `{4}`—neither component can ever be left unselected!

Adding that exact **avoidable-component condition** in [`coverage/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/coverage/README.md)—requiring at least one component $C \subset R$ that can be omitted while every active parent $u$ retains $\ge 1$ candidate in $S \setminus C$—slashed false positives by **76.8%** without running a single new route calculation:

| Topology-only static predicate ($n = 2\dots 8$, excluding 2 witnesses) | True Positives | False Positives | False Negatives | Precision (vs. 4-seed labels) |
| --- | ---: | ---: | ---: | ---: |
| Has a degree-1 leaf | 3,548 | 537 | 4,254 | — (misses 55%!) |
| Shallow disconnected $G - N[d]$ | 7,802 | 2,990 | **0** | 72.3% |
| **Avoidable shallow component** (`coverage_refine.py`) | **7,802** | **694** | **0** | **91.8%** |

Across all graphs with $n \le 6$ and **all trees up to $n = 8$**, the avoidable-component test has **zero** false positives and **zero** false negatives. (Because `91.8%` precision is scored against the 4-seed empirical labels `{0, 1, 42, 72555}`, any of the 694 "false positive" graphs that only fail on an untested 5th seed make true $\exists$-failing-seed precision at least `91.8%`.)

---

## Construction is only half the battle

Understanding `G - N[d]` explained *when SprayPoint builds a valid FIB*. What it didn’t explain was the far stranger result sitting in the traffic half of our `small-v1` database:

On the complete 8-node graph $K_8$—where every router connects directly to every other router, $G - N[d]$ is empty, and construction succeeds 100% of the time—SprayPoint `(2, 2, 1)` **halved** peak link utilization on 16-flow permutation traffic (`0.500× ECMP`), yet made all-pairs traffic **181% worse (`2.813× ECMP`)**!

Why does giving a network 3× more paths make peak congestion 50–180% worse on some workloads and 50% better on others—and is there *any* router count $N$ where SprayPoint becomes universally safe?

That’s **[Part 4: Why More Paths Can Make Your Network 50% Worse](04-more-paths-higher-load.md)**.

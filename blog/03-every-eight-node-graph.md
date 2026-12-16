# Part 3: Testing Every 8-Node Graph in Existence — Why Connected Networks Reject SprayPoint

*Part 3 of [SprayPoint at Home](./). Previous: [Part 2: Same FIB, Real Packets](02-same-fib-real-packets.md). Next: [Part 4: Why More Paths Can Make Your Network 50% Worse](04-more-paths-higher-load.md).*

At the end of [Part 2](02-same-fib-real-packets.md), a 128-router degree-8 configuration (`p=4, h=2, L=1`) passed 100 screening topologies and then failed construction on 4 of 4 held-out graphs after two adjacent link faults. Sampling random regular graphs cannot separate small-graph effects, weak expansion, greedy parameters, and unlucky hash seeds.

Below nine vertices, sampling is unnecessary. The total number of connected, non-isomorphic simple undirected graphs on $n = 2 \dots 8$ vertices is:

$$1 + 2 + 6 + 21 + 112 + 853 + 11{,}117 = 12{,}112\text{ graphs.}$$

We built [`spraypoint-graph`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-graph) and [`spraypoint-experiments`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-experiments) around `nauty 2.9.3` (`geng -cq -l` and canonical `labelg`), computed exact `u128`-rational structural invariants on all 12,112 graphs, and ran a `2,814,552`-case census ([`docs/small-networks.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/small-networks.md), [`docs/sweeps/small-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/README.md)). The results ruled out spectral/expansion thresholds and isolated the exact residual-graph obstruction behind SprayPoint’s ring failures.

---

## 1. Separating Degree Exhaustion from Structural Ring Failure

Strict SprayPoint rejects small graphs for two distinct reasons:

1. **Degree exhaustion:** Demanding $p = 2$ new waypoints from a parent that only has one unassigned neighbor outside $t \cup \text{WP}_0$ aborts immediately.
2. **Ring-partition breakdown:** Even when low-degree parents take *up to* $p$ candidates and stop at the last non-empty level, the resulting rings can still fail to connect the Outer Ring to the Inner Ring.

To isolate the second mechanism without loosening production daemons, we added an opt-in research policy, **`bounded-small-v1`** (`ConstructionPolicy::BoundedSmallV1`):

- $p \ge 1$ recruits *up to* $p$ available candidates with identical SplitMix64 ranking.
- Explicit $\ell = 0$ is allowed ($\text{WP}_0 = N(t)$ points to $t$, $\text{IR}$ holds distance-2 nodes, and $\text{OR}$ holds distance $\ge 3$).
- Empty waypoint frontiers stop cleanly at the last non-empty level.
- No SPF fallback: if $\text{OR}$ is non-empty and $\text{IR}$ is empty, construction still fails with `Unsupported("outer ring has no inner-ring target")`. Wherever `Strict` succeeds, `BoundedSmallV1` emits the identical `ForwardingState`.

Across `2,020,152` census constructions and `794,400` traffic/failure panel rows, every accepted FIB passed the reverse-Kahn all-choices verifier, forwarding `106,896,952` flows with zero loop or blackhole errors ([`clickhouse-findings.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/clickhouse-findings.md)). Even under `bounded-small-v1`, **`297,134`** constructions rejected.

---

## 2. Support Is Not Monotonic in $p$

Across all `11,117` connected 8-node graphs and four routing seeds (`0, 1, 42, 72555` = `44,468` trials per cell) at $h = 1$:

| Waypoint fanout $p$ | $\ell = 0$ | $\ell = 1$ | $\ell = 2$ |
| ---: | ---: | ---: | ---: |
| **1** | 100.00% | 54.78% | 37.01% |
| **2** | 100.00% | **85.87%** | **80.66%** |

Two details in [`parameters/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/parameters/README.md) run counter to intuition:

1. **Raising $p$ is not a pointwise superset:** Moving $p: 1 \to 2$ at $\ell = 1$ lifts aggregate support from `54.8%` to `85.9%` and rescues `125` failed cases on the 129-graph traffic panel ($h = 2, \ell = 1$), but **breaks `5` cases that succeeded at $p = 1$**. Recruiting more nodes into $\text{WP}_1$ can consume the vertices needed to form the Inner Ring.
2. **Deeper levels mostly early-stop at $n = 8$:** Requesting $\ell = 2$ lowers support across the board, and at $(p = 2, \ell = 2)$, `97.09%` of accepted $n = 8$ cases hit an empty frontier and stop at $\ell = 1$ on at least one destination. Varying pointing fanout $h$ never changed a single admissibility verdict across `4,508` panel fingerprints because rejection occurs during ring recruitment, before $h$ prunes pointing edges.

---

## 3. Twin Witnesses With Identical Expansion

Query `10_same_scores_different_support` in [`clickhouse-findings.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/clickhouse-findings.md) tested whether exact edge expansion $\min_{|S| \le n/2} |\partial S|/|S|$ or conductance predicts admissibility. It returned seven connected 8-node, 8-edge unicyclic graphs with identical summary invariants: $n = 8$, $m = 8$, $\delta = 1$, $\Delta = 3$, diameter `4`, mean pairwise distance `61/28`, edge and vertex connectivity `1`, exact edge expansion `0.5`, and exact conductance `0.25`.

At $(p, h, \ell) = (1, 1, 1)$, graph `61afb16f…` succeeded on `4/4` seeds while `a6b84089…` succeeded on `0/4`. Auditing both with step-by-step construction traces (`spraypoint-experiments trace`, [`witnesses/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/witnesses/README.md)) clarified two things:

1. **Same $(\delta, \Delta)$, different degree histograms:** The `4/4` graph is a 7-cycle with one leaf (`{1:1, 2:6, 3:1}`); the `0/4` graph is a 5-cycle (`2–3–4–6–7–2`) with a 1-edge branch (`7–0`) and a 2-edge branch (`6–5–1`) (`{1:2, 2:4, 3:2}`).
2. **Seed sensitivity, not impossibility:** Across `256` routing seeds, the 5-cycle witness succeeded on `60/256` seeds (`274/1024` across 16 vertex relabelings $\times$ 64 seeds) versus `256/256` on the 7-cycle witness.

[`low-seed-0-trace.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/witnesses/low-seed-0-trace.json) shows why 196 of 256 seeds fail on destination `6`:

```text
          0 (leaf)
          │
     3 ── 2
     │    │
     4 ── 6 ── 5 ── 1 (leaf)
      \  /
       7      (5-cycle is 2-3-4-6-7-2, with 7-0 and 6-5-1 attached)
```

For destination `6`, `WP0` is `{4, 5, 7}`. Each `WP0` parent recruits $p = 1$ unassigned neighbor into `WP1`: parent `4` must pick `3`, parent `5` must pick `1`, and parent `7` chooses between leaf `0` and cycle node `2`:

| Parent `7` picks | Resulting `WP1` | Inner Ring (`N(WP1)` unassigned) | Outer Ring (remaining) | Outcome |
| :---: | :---: | :---: | :---: | --- |
| **`0`** | `{0, 1, 3}` | `{2}` (neighbor of `3`) | $\emptyset$ | Valid FIB |
| **`2`** | `{1, 2, 3}` | $\emptyset$ | `{0}` | `Unsupported` |

Leaf `0` is two physical hops from destination `6` (`0 -> 7 -> 6`). Yet when parent `7` recruits `2`, `WP1 = {1, 2, 3}` has zero edges to the remaining unassigned vertex `{0}`, leaving `IR = ∅` and `OR = {0}` stranded.

The same mechanism—not physical disconnection and not low degree—causes 2-tier **4-spine Clos topologies** (`K_{12,4}` and `K_{28,4}`) to fail `0/4` seeds at `(2, 2, 1)` in [`allocation-scale-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-scale-v1/README.md) with `outer ring has no inner-ring target`. This obstruction belongs specifically to AWS’s uncoordinated `(p, h, ℓ)` `WaypointRings` recruitment, not to two-context `Spray -> Pointing` routing itself; swapping `WaypointRings` for `ShortestPathDag` or `Slack1Dag` in [Part 14](14-swapping-the-dag-underneath.md) brings admissibility to `100.00%` across all 12,112 graphs and every Clos fabric.

---

## 4. Exact Obstruction Law Across All 12,112 Graphs

We audited all `12,112` graphs $\times$ `4` seeds = `48,448` trials (`26,596` supported, `21,852` rejected) and cross-checked all `95,716` destination-local residual graphs against NetworkX ([`obstruction/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/obstruction/README.md)).

Every one of the `21,852` rejections at $(1, 1, 1)$ satisfied the same condition on the residual graph $R = G - N[d]$ obtained by deleting destination $d$ and its closed neighborhood $\text{WP}_0 \cup \{d\}$:

1. $R = G - N[d]$ is **disconnected**, and
2. $\text{WP}_1 \subseteq R$ absorbs **entire connected components of $R$**, leaving at least one other component of $R$ untouched (so the external vertex boundary of $\text{WP}_1$ in $R$ is empty while residual vertices remain).

Two corollaries follow directly:
- **Leaves are not required:** `4,254` of `8,025` leafless graphs fail. The minimal leafless failure is complete bipartite $K_{2,3}$ (5 nodes, 6 edges, [`leafless_failure-case.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/obstruction/leafless_failure-case.json)), where removing a 2-side vertex and its three neighbors leaves the other 2-side vertex isolated in $R$.
- **`|IR| < |OR|` is harmless:** `20,855` destination constructions succeeded with fewer inner-ring than outer-ring vertices because multiple `OR` routers can converge on a single `IR` router.

Flagging graphs where some destination $d$ has disconnected $R = G - N[d]$ with active parents touching shallow ($\le k$), purely distance-2 components caught 100% of the `7,802` failing graphs (`0` false negatives, `2,990` false positives, `72.3%` precision). The minimal false positive was the 5-node path $P_5$ (`0–1–2–3–4`): around center `2`, $R = \{0\} \sqcup \{4\}$ has two singleton components, but parent `1` is forced to pick `0` and parent `3` is forced to pick `4`, so neither component can ever be omitted.

Requiring an **avoidable shallow component** ([`coverage/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/coverage/README.md))—a component $C \subset R$ that can be skipped while every active parent retains at least one candidate outside $C$—cut false positives by 76.8%:

| Topology-only static predicate ($n = 2\dots 8$, excluding 2 witnesses) | True Positives | False Positives | False Negatives | Precision (vs. 4-seed labels) |
| --- | ---: | ---: | ---: | ---: |
| Has a degree-1 leaf | 3,548 | 537 | 4,254 | — (misses 55%) |
| Shallow disconnected $G - N[d]$ | 7,802 | 2,990 | **0** | 72.3% |
| **Avoidable shallow component** (`coverage_refine.py`) | **7,802** | **694** | **0** | **91.8%** |

Across all graphs with $n \le 6$ and all trees up to $n = 8$, the avoidable-component test has zero false positives and zero false negatives. (Because `91.8%` precision is scored against 4-seed labels `{0, 1, 42, 72555}`, any of the `694` remaining graphs that fail on an untested 5th seed only raise true $\exists$-failing-seed precision above `91.8%`.)

---

## 5. Admissibility Does Not Guarantee Lower Load

Understanding $G - N[d]$ explains when `WaypointRings` builds a valid FIB, not when that FIB improves congestion. On the complete graph $K_8$, where $G - N[d]$ is empty and construction always succeeds, SprayPoint `(2, 2, 1)` halved peak link load on 16-flow permutations (`0.500×` ECMP) and increased peak load by 181% on all-pairs traffic (`2.813×` ECMP). [Part 4](04-more-paths-higher-load.md) dissects why.

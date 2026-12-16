# Part 4: Why More Paths Can Make Your Network 50% Worse — Demand Matrices, Flow Granularity, and the Size Myth

*Part 4 of [SprayPoint at Home](./). Previous: [Part 3: Testing Every 8-Node Graph in Existence](03-every-eight-node-graph.md). Next: [Part 5: The Flat-Optimum Trap](05-the-flat-optimum-trap.md).*

If you look at path diversity alone, SprayPoint on small networks looks like a triumph. Across the 125 supported graphs in our initial small-network traffic panel at $(p, h, \ell) = (2, 2, 1)$, SprayPoint exposed an average of **4.16 FIB-permitted paths** (and **2.85 edge-disjoint paths**) per endpoint pair, compared to **1.32** for `SPF-ECMP` ([`clickhouse-findings.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/clickhouse-findings.md)).

Yet across those exact same all-pairs runs, SprayPoint’s peak link utilization was **49.8% higher than `SPF-ECMP`**—losing in **every single graph**.

Even wilder: take $K_8$, the complete 8-router clique with all 28 links present ([`tiny-exemplars-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/tiny-exemplars-v1/README.md)). At `(2, 2, 1)`:
- With **16 equal flows/pair permutation traffic**, SprayPoint cuts peak link load in half (**`0.500× ECMP`**).
- With **1 flow/pair permutation traffic** on the exact same FIB, SprayPoint **doubles** peak link load (**`2.000× ECMP`**).
- With **16 equal flows/pair all-pairs traffic** on the exact same FIB, SprayPoint increases peak link load by **181%** (**`2.813× ECMP`**).

Why does the same forwarding table swing from `0.50×` to `2.81×` when only the traffic matrix or flow count changes—and does scaling the fabric up to 64, 128, or 256 switches make those reversals go away?

Answering both questions took an exact algebraic identity, a controlled `n=8, degree=4` flow-granularity dissection, and a 950-shape cross-scale campaign (`regime-v1`).

---

## Cost $\times$ Concentration: the $E = C \times Q$ tradeoff

Counting available paths hides a basic conservation law: **every non-shortest detour consumes extra link capacity somewhere in the fabric.**

In [`edge-ensemble-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/edge-ensemble-v1/README.md), I built an exact memoized FIB walker (`spraypoint-experiments edge-ensemble`) that computes each directed link $e$’s expected utilization $U_e$ under independent weighted nexthop choices—without Monte Carlo noise or exhaustive path enumeration.

Define two numbers for any routing strategy and demand matrix:
1. **Capacity cost $C = \sum_e U_e$:** Total capacity-normalized edge work across all directed links (with uniform link capacities, offered demand $\times$ demand-weighted mean hop count).
2. **Peak-share concentration $Q = (\max_e U_e) / C$:** What fraction of all fabric work lands on the single busiest directed link.

Then expected peak link utilization is identically:

$$E = \max_e U_e = C \times Q.$$

Look at what happens on six regular degree-6 fabrics ($n \in \{16, 32, 64\}$) at $(p, h, \ell) = (2, 2, 1)$, expressed as `SprayPoint / SPF-ECMP` ratios:

| Traffic matrix | Capacity-cost ratio ($C$) | Concentration ratio ($Q$) | Expected peak ratio ($E$) | Measured peak, 1 flow/pair | Measured peak, 16 flows/pair |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All-pairs** | `1.612` | `1.017` | **`1.639`** | `1.668` | `1.618` |
| **Bidirectional hub** | `1.606` | `0.748` | **`1.201`** | `1.331` | `1.202` |
| **Cyclic permutation** | `1.606` | **`0.450`** | **`0.722`** | `1.495` | **`0.832`** |

That single table explains the entire mystery:

- **SprayPoint always pays the detour tax up front:** Regardless of whether you send all-pairs, hub, or permutation traffic, SprayPoint’s initial spray hop plus pointing DAG stretches paths enough to burn **~61% more total link capacity** ($C \approx 1.61\times$).
- **All-pairs gets zero concentration payback:** Uniform all-pairs traffic *already* loads an `SPF-ECMP` regular graph fairly evenly (`peak-to-mean = 1.48`). Spraying detours onto 61% more hops achieves zero de-concentration ($Q = 1.017$), so peak utilization rises by the full detour tax (`1.64×`).
- **Permutation gets a massive 55% concentration drop:** Sparse permutation matrices create hot shortest-path collisions under `SPF-ECMP` (`peak-to-mean = 5.10` on a 64-router witness, vs. `2.35` under SprayPoint). Cutting $Q$ to `0.450×` easily pays back the `1.606×` detour tax, yielding a **28% lower expected peak (`0.722×`)**.
- **Bridged bottlenecks are immune to internal diversity:** On our bridged-regular negative controls (two degree-4 halves joined by one cut link), switching $h: 1 \to 2$ exposed **45% more sampled paths** while changing the peak-load ratio by **0.0%**—because every cross-half path still has to cross the bridge ([`allocation-scale-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-scale-v1/README.md)).

When I froze six brand-new non-isomorphic degree-6 graphs before routing (`ensemble-holdout-v1`), the exact same split held out of sample: permutation lost at 1 flow/pair (`1.428×`), crossed parity between 4 (`1.068×`) and 8 flows/pair (**`0.923×`**), and reached **`0.859×`** at 16 flows/pair (winning 84.4% of cells), while all-pairs stayed pinned around `1.58×`.

---

## Same FIB, same 256 paths, opposite winner: the elephant witness

Even 16 flow IDs per pair only help if the flows carry comparable weight.

In [`weighted-transfer-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/weighted-transfer-v1/README.md), I held every endpoint pair’s total demand strictly constant while comparing 16 equal flows (`1/16` each) against **one 80%-elephant flow + 15 mouse flows** (`4/3`% each). Because ECMP hashes packet headers rather than byte counts, **every single one of the 256 flows traverses the exact same physical path in both runs**—and the expected edge-load profile $E$ is bit-for-bit identical!

On a 4×4 grid (`witness-equal-case.json` vs. `witness-elephant-case.json`), changing *only* those flow weights flipped SprayPoint’s peak-load ratio from **`0.652× ECMP` (a 35% win) to `1.193× ECMP` (a 19% loss)**. At $k = 16$ flows with one 80% elephant, the inverse-Herfindahl effective flow count per pair ($1 / \sum s_i^2$) collapses from `16.0` all the way down to **`1.556`**.

---

## Two distinct ways SprayPoint loses on small networks (`n8/d4`)

In [`n8-controls-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/n8-controls-v1/README.md), [`n8-granularity-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/n8-granularity-v1/README.md), and [`n8-matrices-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/n8-matrices-v1/README.md), we isolated eight 8-router, degree-4 regular slots at `(2, 2, 1)`—keeping the physical graphs, routing seeds, and FIB digests strictly unchanged—and swept 1, 4, 16, and 64 equal flows/pair across four demand shapes (128 hash draws + 128 independent-choice draws per cell):

| Traffic matrix (`n=8, d=4`, fixed `(2,2,1)` FIBs) | 4 flows/pair | 16 flows/pair | 64 flows/pair | Expected-peak ratio ($E$) |
| --- | ---: | ---: | ---: | ---: |
| **Skewed permutation** (80% on 1 pair) | `0.629–0.733` | `0.503–0.631` | **`0.456–0.602`** | `0.425–0.617` |
| **Uniform permutation** | `1.188–1.214` | `0.987–0.992` | **`0.891–0.899`** | `0.844–0.852` |
| **Uniform all-pairs** | `1.570–1.584` | `1.537–1.552` | **`1.524–1.539`** | `1.522–1.547` |
| **Bidirectional hub** (all 8 hubs) | `1.220–1.223` | `1.143–1.167` | **`1.129–1.145`** | `1.134–1.153` |

*(Ranges show the `short-switch` and `long-switch` generator treatment means; `< 1.0` favors SprayPoint.)*

Look at rows 2 and 3 side by side:

1. **Realization-limited loss (`Uniform permutation`):** At 4 flows/pair, uniform permutation looks like a clear SprayPoint loss (`~1.20×`). In expectation, however, SprayPoint is **already winning (`0.84–0.85×`)**—4 discrete flows per pair are simply too coarse to realize the ensemble without random pileups! At 16 flows it breaks even (`73/128` cells win); at 64 flows it recovers a **10–11% advantage (`126/128` cells win)**.
2. **Expected-allocation loss (`All-pairs` & `Hub`):** Both burn `1.600×` capacity work for only a 3–5% (all-pairs) or 28–29% (hub) concentration reduction. Splitting pairs into 64 tiny flows removes realization noise—and leaves SprayPoint **losing 128/128 all-pairs cells (`+52–54%`) and 255/256 hub cells (`+13–15%`)**.

Finer flow splitting can recover a good expected allocation; it can **never** rescue a bad one.

---

## Killing the "minimum network size" cutoff (`regime-v1`)

Maybe small networks are just noisy, and above some router count $N$ SprayPoint settles into reliable wins?

To test that directly without cherry-picking, [`regime-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/regime-v1/README.md) froze a preregistered discovery/validation campaign (`analysis/regime-v1.json`) spanning **nine network sizes** ($n \in \{8, 12, 16, 24, 32, 48, 64, 128, 256\}$), **four degrees** ($3, 4, 6, 8$), and **four structural treatments** (`short-switch`, `long-switch`, `weakly-modular` 2-bridge halves, and `moderately-modular` halves):

- **1,120** requested graph slots $\to$ **1,040** generated $\to$ **950 distinct non-isomorphic `nauty` shapes**.
- Strict cohort isolation: parameter tuples `(p, h, ℓ)` were selected *only* on discovery graphs (minimizing the worst-state p95 peak ratio across intact, link-down, and node-down states). Validation lineages intersecting discovery shapes or any historical repo fixture were **blacklisted** from robustness claims.
- A deliberately tough bar for calling a stratum **"practically robust"**: 100% construction/delivery support across all independent validation graphs, routing seeds, workloads, and failure states, with **every cell’s simultaneous one-sided 95% paired hash-block bootstrap upper bound $\le 0.95$** ($\ge 5\%$ guaranteed reduction on skewed permutation).

After verifying all **2,926,835 campaign artifacts**, out of 140 requested strata, **exactly two** passed that unconditional bar:

| Robust stratum | Selected `(p, h, ℓ)` | Mean SprayPoint/ECMP ratio | Worst cell | Largest simultaneous 95% UB |
| --- | :---: | ---: | ---: | ---: |
| **`n = 24`, degree 8, `short-switch`** | `(4, 4, 1)` *(and `(2,2,1)` anchor!)* | `0.7406` | `0.8114` | `0.8625` |
| **`n = 256`, degree 8, `long-switch`** | `(8, 4, 2)` | `0.7450` | `0.8685` | `0.9079` |

Every other stratum landed in conditional territory (`85` mixed across seeds/workloads/failures, `22` no-supported-selection, `16` insufficient independent shapes, `8` not-practically-robust, `4` inconclusive margin). Notice that **24 routers at degree 8 passed**, while larger modular or lower-degree strata at 64, 128, and 256 routers did not! That refutes any *size-only* cutoff at fixed modest switch radix ($d \le 8$, $n \le 256$)—separate from AWS’s joint high-radix regime ($d = 64, n = 1{,}000$), which we test directly in [Part 14](14-swapping-the-dag-underneath.md).

Fitting fixed $\alpha = 1$ ridge regressions on discovery lineages and scoring held-out validation lineages confirmed the same lesson quantitatively:

- **`Size + degree` + parameter controls:** held-out RMSE = `0.1189`
- **`Structure + degree` + parameter controls:** held-out RMSE = **`0.0885`**
- **`Combined` (`Size + structure + degree`):** held-out RMSE = **`0.0872`**

And our dedicated failure replication series ([`failure-demand-placement-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/failure-demand-placement-v1/README.md)) drove the separation home: across 32 connectivity-preserving edge/router failures, 4 routing seeds, and 3 heavy-demand placements, degree-6 regular graphs won **192/192** failed comparisons under equal flows (`0.573–0.971`), dropped to **58/192** (with **0/16** universally winning graph/failure cells!) under `elephant80` flows, and fell to **9/192** (equal) and **0/192** (elephant) on bridged topologies.

---

## Wait—are SprayPoint’s paths *actually* bad on all-pairs, or are its weights wrong?

Stepping back from `findings-v1`, one nagging question remained.

Throughout Parts 2–4, every time SprayPoint lost on all-pairs or elephant flows, we were measuring SprayPoint’s **equal-weight group hashing**. When host ingress sprays uniformly across all $d$ neighbors, even a neighbor on the direct 1-hop link to the destination only gets $1/d$ of the traffic, while $(d-1)/d$ is forced onto multi-hop detours!

What if SprayPoint’s *permitted path set* is actually great—even on all-pairs—and equal-split hashing is simply throwing that capacity away? And if we replace equal weights with mathematically optimal LP weights, what happens to finite-flow realization?

Spoiler: installing the exact min-max LP optimum walked me straight into a fascinating probability trap. That’s **[Part 5: The Flat-Optimum Trap](05-the-flat-optimum-trap.md)**.

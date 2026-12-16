# Part 4: Why More Paths Can Make Your Network 50% Worse — Demand Matrices, Flow Granularity, and the Size Myth

*Part 4 of [SprayPoint at Home](./). Previous: [Part 3: Testing Every 8-Node Graph in Existence](03-every-eight-node-graph.md). Next: [Part 5: The Flat-Optimum Trap](05-the-flat-optimum-trap.md).*

Measured by path count alone, SprayPoint on small graphs looks strong. Across the 125 supported topologies in our small-network traffic panel at $(p, h, \ell) = (2, 2, 1)$, SprayPoint exposed `4.16` FIB-permitted paths (`2.85` edge-disjoint) per pair versus `1.32` under `SPF-ECMP` ([`clickhouse-findings.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/small-v1/clickhouse-findings.md)). On `all-pairs` traffic across those same 125 graphs, SprayPoint’s peak link utilization was `49.8%` higher than `SPF-ECMP`, losing on every graph.

Even on the complete 8-router clique $K_8$ ([`tiny-exemplars-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/tiny-exemplars-v1/README.md)) with a single fixed `(2, 2, 1)` FIB:
- `16` equal flows/pair permutation: **`0.500×` ECMP**
- `1` flow/pair permutation: **`2.000×` ECMP**
- `16` equal flows/pair all-pairs: **`2.813×` ECMP**

Explaining why one FIB swings from `0.50×` to `2.81×`—and testing whether larger router counts make those reversals vanish—required an exact edge-load decomposition, a controlled `n = 8, d = 4` flow-granularity experiment, and a 950-shape cross-scale campaign (`regime-v1`).

---

## 1. Cost $\times$ Concentration: $E = C \times Q$

Every non-shortest detour consumes extra link capacity somewhere in the network. In [`edge-ensemble-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/edge-ensemble-v1/README.md), we built an exact memoized FIB walker (`spraypoint-experiments edge-ensemble`) that computes each directed link $e$’s expected utilization $U_e$ under independent weighted nexthop choices without Monte Carlo noise or path enumeration.

For any routing strategy and demand matrix, define:
1. **Capacity cost $C = \sum_e U_e$:** Total capacity-normalized edge work across all directed links (for uniform link capacities, offered demand $\times$ demand-weighted mean hop count).
2. **Peak-share concentration $Q = (\max_e U_e) / C$:** The fraction of total fabric work landing on the single busiest directed link.

Expected peak link utilization factors identically as $E = \max_e U_e = C \times Q$. Across six regular degree-6 fabrics ($n \in \{16, 32, 64\}$) at $(p, h, \ell) = (2, 2, 1)$, expressed as `SprayPoint / SPF-ECMP` ratios:

| Traffic matrix | Capacity-cost ratio ($C$) | Concentration ratio ($Q$) | Expected peak ratio ($E$) | Measured peak, 1 flow/pair | Measured peak, 16 flows/pair |
| --- | ---: | ---: | ---: | ---: | ---: |
| **All-pairs** | `1.612` | `1.017` | **`1.639`** | `1.668` | `1.618` |
| **Bidirectional hub** | `1.606` | `0.748` | **`1.201`** | `1.331` | `1.202` |
| **Cyclic permutation** | `1.606` | **`0.450`** | **`0.722`** | `1.495` | **`0.832`** |

The tradeoff is mechanical:

- **Detour tax is paid up front:** Across all three matrices, SprayPoint’s hop-1 spray plus pointing DAG burns ~`61%` more link capacity ($C \approx 1.61\times$).
- **All-pairs gets no concentration payback:** Uniform all-pairs traffic already loads a regular `SPF-ECMP` graph evenly (`peak-to-mean = 1.48`). Spreading traffic over longer paths leaves concentration unchanged ($Q = 1.017$), so peak load rises by the full hop tax (`1.64×`).
- **Permutation cuts concentration by 55%:** Sparse permutations collide heavily on shortest paths (`peak-to-mean = 5.10` on a 64-router witness vs. `2.35` under SprayPoint). Dropping $Q$ to `0.450×` more than pays back the `1.606×` hop tax (`E = 0.722×`).
- **Cut bridges ignore internal path count:** On bridged-regular negative controls (two degree-4 halves joined by a single bridge link), raising $h: 1 \to 2$ exposed `45%` more sampled paths and changed the peak-load ratio by `0.0%`, because every cross-half flow still traverses the bridge ([`allocation-scale-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/allocation-scale-v1/README.md)).

On six held-out degree-6 graphs frozen prior to routing (`ensemble-holdout-v1`), permutation lost at 1 flow/pair (`1.428×`), crossed parity between 4 (`1.068×`) and 8 flows/pair (`0.923×`), and reached `0.859×` at 16 flows/pair (winning 84.4% of cells), while all-pairs stayed near `1.58×`.

---

## 2. Same FIB, Same 256 Paths, Opposite Winner

Sixteen flow IDs per pair only smooth load when the flows carry similar volume. In [`weighted-transfer-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/weighted-transfer-v1/README.md), we held each pair’s total demand constant while comparing 16 equal flows (`1/16` each) against one 80% elephant plus 15 mice (`4/3%` each). Because ECMP hashes headers rather than byte counts, all 256 flows follow the exact same physical paths in both runs, and the expected edge-load vector $E$ is identical.

On a 4×4 grid (`witness-equal-case.json` vs. `witness-elephant-case.json`), changing only flow weights flipped SprayPoint from **`0.652×` ECMP** (`-35%`) to **`1.193×` ECMP** (`+19%`): one 80% elephant collapses the inverse-Herfindahl effective flow count per pair ($1 / \sum s_i^2$) from `16.0` to `1.556`.

---

## 3. Realization Loss vs. Allocation Loss (`n = 8, d = 4`)

In [`n8-controls-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/n8-controls-v1/README.md), [`n8-granularity-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/n8-granularity-v1/README.md), and [`n8-matrices-v1`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/n8-matrices-v1/README.md), we held eight `n = 8, d = 4` graphs, routing seeds, and `(2, 2, 1)` FIBs fixed and swept `1, 4, 16, 64` equal flows/pair across 128 hash draws and 128 independent-choice draws per cell:

| Traffic matrix (`n=8, d=4`, fixed `(2,2,1)` FIBs) | 4 flows/pair | 16 flows/pair | 64 flows/pair | Expected-peak ratio ($E$) |
| --- | ---: | ---: | ---: | ---: |
| **Skewed permutation** (80% on 1 pair) | `0.629–0.733` | `0.503–0.631` | **`0.456–0.602`** | `0.425–0.617` |
| **Uniform permutation** | `1.188–1.214` | `0.987–0.992` | **`0.891–0.899`** | `0.844–0.852` |
| **Uniform all-pairs** | `1.570–1.584` | `1.537–1.552` | `1.524–1.539` | `1.522–1.547` |
| **Bidirectional hub** (all 8 hubs) | `1.220–1.223` | `1.143–1.167` | `1.129–1.145` | `1.134–1.153` |

*(Ranges show `short-switch` and `long-switch` generator means; `< 1.0` favors SprayPoint.)*

Rows 2 and 3 separate two failure modes:

1. **Realization-limited loss (`Uniform permutation`):** At 4 flows/pair, SprayPoint loses (`~1.20×`) even though its expected peak is already lower (`0.84–0.85×`); four flows per pair are too coarse to average out hash collisions. At 64 flows/pair, realization converges toward expectation (`0.89–0.90×`, winning `126/128` cells).
2. **Expected-allocation loss (`All-pairs` and `Hub`):** Both pay `1.60×` hop cost for too little concentration reduction. Splitting into 64 flows/pair removes hash noise and leaves SprayPoint losing `128/128` all-pairs cells (`+52–54%`) and `255/256` hub cells (`+13–15%`). Finer flow granularity can realize a good expected allocation; it cannot rescue a bad one.

---

## 4. Refuting a Size-Only Cutoff (`regime-v1`)

To test whether SprayPoint simply becomes reliable above some router count $N$ at modest switch radix, [`regime-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/regime-v1/README.md) froze a preregistered discovery/validation campaign (`analysis/regime-v1.json`) across nine sizes ($n \in \{8, 12, 16, 24, 32, 48, 64, 128, 256\}$), four degrees ($3, 4, 6, 8$), and four structural generators (`short-switch`, `long-switch`, `weakly-modular`, `moderately-modular`):

- `1,120` requested slots $\to$ `1,040` generated $\to$ `950` distinct non-isomorphic `nauty` shapes (`2,926,835` verified campaign artifacts).
- Cohort isolation: `(p, h, ℓ)` was selected strictly on discovery graphs; validation lineages intersecting discovery shapes or prior repository fixtures were excluded.
- Robustness bar: 100% construction/delivery support across all held-out validation graphs, seeds, workloads, and single-link/node faults, with every cell’s simultaneous one-sided 95% bootstrap upper bound $\le 0.95$ on skewed permutation.

Out of 140 strata, two passed unconditionally:

| Robust stratum | Selected `(p, h, ℓ)` | Mean SprayPoint/ECMP ratio | Worst cell | Largest simultaneous 95% UB |
| --- | :---: | ---: | ---: | ---: |
| **`n = 24`, degree 8, `short-switch`** | `(4, 4, 1)` *(and `(2,2,1)` anchor)* | `0.7406` | `0.8114` | `0.8625` |
| **`n = 256`, degree 8, `long-switch`** | `(8, 4, 2)` | `0.7450` | `0.8685` | `0.9079` |

Twenty-four routers at degree 8 passed, while modular and lower-degree strata at 64, 128, and 256 routers did not (`85` mixed, `22` unsupported, `16` insufficient independent shapes, `8` not robust, `4` inconclusive). Ridge regressions ($\alpha = 1$) fit on discovery lineages confirmed that graph structure + degree (`0.0885` held-out RMSE) predicts outcomes far better than size + degree (`0.1189` RMSE; combined `0.0872`). That refutes any *size-only* cutoff at fixed modest switch radix ($d \le 8, n \le 256$)—distinct from AWS’s joint high-radix regime ($d = 64, n = 1{,}000$), evaluated directly in [Part 14](14-swapping-the-dag-underneath.md).

Our fault-replication suite ([`failure-demand-placement-v1/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/failure-demand-placement-v1/README.md)) showed the same split under 32 link/router faults: degree-6 regular graphs won `192/192` cells under equal flows (`0.573–0.971`), dropped to `58/192` under `elephant80` (`0/16` universally winning fault cells), and fell to `9/192` (equal) and `0/192` (elephant) on bridged graphs.

---

## 5. Path Set vs. Equal Weights

Every SprayPoint loss in Parts 2–4 had one common ingredient: uniform `1 : 1` nexthop weights. When host ingress sprays equally across all $d$ neighbors, a direct 1-hop link to the destination receives only $1/d$ of the traffic while $(d - 1)/d$ is forced onto detours.

[Part 5](05-the-flat-optimum-trap.md) asks whether SprayPoint’s permitted path set is actually competitive on `all-pairs`, and what happens to finite-flow realization when uniform weights are replaced by exact min-max LP weights.

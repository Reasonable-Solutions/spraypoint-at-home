# Part 17: Closing the Clos Loop — Campaign 17 RoCEv2, Elastic Multi-QP Bounds, Hitless `oFIB` Waves, and Lean-Verified WCMP Subsumption

*Part 17 of [SprayPoint at Home](./). Previous: [Part 16: Escaping Networking — Self-Tilting `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch](16-chernoff-mm-oblivious-dispatch.md).*

[Part 15](15-dag-zoo-and-wcmp-valleys.md) left damaged 3-tier Fat-Trees at the myopic-WCMP boundary: tier-free `CapacityHopDecay` recovered Google WCMP’s surviving downstream capacity ratios and added loop-free valley detours, yet static downstream ratios still overloaded ToR–Agg uplinks whenever the active bottleneck sat lower in the tree. [Part 16](16-chernoff-mm-oblivious-dispatch.md) derived self-tilting **`Chernoff-MM`** from two-counter `(sum_d, sum_d2)` sketches outside networking. Meanwhile, [Part 2](02-same-fib-real-packets.md)’s transient micro-loops during asynchronous `POINTING_TABLE` transitions remained the last open control-plane gap in the repository.

This final post closes all three loops:
1. We package `Chernoff-MM` as a zero-dependency Rust crate ([`crates/chernoff-mm`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/crates/chernoff-mm)), wire it into `spraypoint-core` behind local base-DAG verification, run **Campaign 17** (756 Linux 7.3.7 `rdma_rxe` RoCEv2 cells across damaged `clos(16, 4)`, `fat-tree k=4`, and `fat-tree k=6`), and resolve its elastic 4-QP regression in **Campaign 17b** (72 follow-up RoCEv2 cells).
2. We prove **two formal Google WCMP recovery and subsumption theorems**—topological (`CapacityHopDecay`) and variational (`Chernoff-MM`).
3. We close [Part 2](02-same-fib-real-packets.md) and [Part 15](15-dag-zoo-and-wcmp-valleys.md)’s asynchronous `POINTING_TABLE` update gap via reverse-Kahn wave staging (**`ReconcilePlan::staged_between`**), prove a global lexicographic Lyapunov theorem in **Lean 4.35.0 + Mathlib4** ([`lean/`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/lean), zero `sorry`), and sweep all 204 retained 128-router recovery schedules to 0 transient loops.

---

## 1. Campaign 17 & 17b: Damaged Clos & Fat-Tree RoCEv2 (`828` Cells)

In [`analysis/chernoff_damaged_clos_sim.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_damaged_clos_sim.py), quantizing multi-hop `Chernoff-Sketch` weights into `1..=252` `NHA_GROUP` buckets on [Part 15](15-dag-zoo-and-wcmp-valleys.md)’s three damaged fabrics cut simulated fixed-demand peak link load relative to Google WCMP by 31–45% on 1-QP `skewed-permutation` and `MoE-8` (231.8 down to 150.0 on 8-cut `clos(16,4)` `moe-8-1qp`, and 180.3 down to 100.0 on 6-cut `fat-tree k=6` `skewed-perm-1qp`, holding under ±25% telemetry noise).

We wired `Strategy::ChernoffReweight { base, sketches, max_weight, prune_subquantum, resolved }` into [`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)—solving LP steps once at the controller while each switch validates resolved nexthops locally against its reverse-Kahn-verified base DAG in 0.1 ms. Crucially, the solver respects **destination-based switch FIB realizability** with zero per-flow or per-source transit tables: DAG states are `(router, context, destination)`, so per-`(source_switch, destination)` split control exists only at hop 1 in `SPRAY_TABLE` (where only `src`’s local hosts enter `(src, Spray)`), while every transit hop in `POINTING_TABLE` is constrained in the LP to a single shared per-destination split vector across all sources (weighting reverse-mode Jacobians at `(u, Pointing)` by each source’s arrival share $\pi_{s, u}$). We ran **Campaign 17** on `sokk-02` (252 cells $\times$ 3 damaged fabrics = 756 cells, $n = 2$ interleaved reps, 0 QP errors, `0.0000` OOO; full 2-decimal tables in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Damaged Topology & Static RoCEv2 Cell ($n = 2$ mean) | Google `wcmp` | `CapacityHopDecay` | `wcmp_chernoff` | **`spray_chernoff`** | `spray_ch` (±25% noise) | Best Ch vs. WCMP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** `skewed-perm / 1qp` (Mbps) | 98.2 | 96.4 | 125.5 | **127.2** | 114.2 (+16.3%) | **+29.5%** |
| **Fat-Tree `k=4`** `ring / 1qp` step p50 (ms) | 233.5 | 211.7 | **183.8** | 250.0 | 210.0 (-10.1%) | **-21.3%** |
| **Fat-Tree `k=4`** `mixed-fct / 1qp` mice p99 (ms) | 362.0 | 378.5 | 304.7 | 303.6 | **270.1** (-25.4%) | **-16.1%** *(4qp: -15.5%)* |
| **Clos(16, 4)** `elephant-4 / 4qp` (Mbps) | 127.7 | 132.7 | 129.3 | **149.0** | 133.1 | **+16.7%** |
| **Clos(16, 4)** `ring / 4qp` step p50 (ms) | 313.9 | 269.2 | 353.9 | **254.0** | 279.4 | **-19.1%** *(1qp mice: -24.8%)* |
| **Fat-Tree `k=6`** `moe-8 / 1qp` step p50 (ms) | 503.1 | 507.4 | **460.6** | 519.6 | 511.4 | **-8.4%** *(1qp ring: -5.2%)* |
| **Clos(16, 4)** `skewed-perm / 4qp` (Mbps, C17 bug) | **413.7** | 383.2 | 325.4 | 286.8 | 232.8 | -21.4% *(pair $n_{\text{eff}}=1$)* |
| **Fat-Tree `k=6`** `skewed-perm / 4qp` (Mbps, C17 bug) | 355.4 | **371.8** | 244.5 | 252.1 | 238.5 | -29.1% *(pair $n_{\text{eff}}=1$)* |

### Resolving the Elastic Multi-QP Collapse (Campaign 17b, `72` Cells)

Campaign 17’s 1-QP cells delivered +29.5% write goodput (-77% to -80% ECN marks), -19% to -21% Ring latency, and -16% to -25% mixed 64 KB RPC mouse p99, whereas 4-QP `skewed-permutation` bulk writes dropped 21.4% and 29.1%. Inspecting [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py) and `solve_dag_sketch` isolated two causes:

1. **Pair-aggregated $n_{\text{eff}} = 1$ moments on multi-QP cells:** `run_cell` passed `flows_per_pair = 1` instead of `flows_per_pair * qps_per_flow` (and assigned synthetic 4:1 demand skew onto equal-rate `roce-write` pairs), feeding $n_{\text{eff}} = 1$ even on 4-QP and 8-QP cells. Note that per-edge $\Lambda_e(q) = Q \log(1 + a_Q q)$ ($a_Q = e^{\theta M_p / (Q C_e)} - 1 > 0$) is strictly concave in $q$ for *every* $Q \ge 1$; what separates $Q = 1$ pinning from $Q \ge 2$ spreading is the outer `LogSumExp` sum of edge MGFs $\sum_{e=1}^K M_e(q_e) = \sum_{e=1}^K \exp(\Lambda_e(q_e))$ inside $B_\theta(q) = \frac{1}{\theta}\log \sum_e M_e(q_e)$. For a single pair across $K$ symmetric links, $M_e(q_e) = (1 + a_Q q_e)^Q$ has second derivative
   $$M_e''(q_e) \;=\; Q(Q - 1)\, a_Q^2 (1 + a_Q q_e)^{Q - 2}.$$
   At $Q = n_{\text{eff}} = 1$ (`1-QP`), $M_e(q_e) = 1 + a_1 q_e$ is *affine* ($M_e'' = 0$, so $\sum_{e=1}^K M_e(q_e) = K + a_1$ is flat for an isolated flow), and when $P \ge 2$ pairs share links, the product MGF $M_e(q) = \prod_{p=1}^P (1 + a_1 q_{p,e})$ generates cross-collision terms $a_1^2 q_{1,e} q_{2,e} > 0$ that vanish iff pairs snap `0/1` onto single disjoint uplinks (`1 × 25 Mbps`). At true per-QP moments $Q = n_{\text{eff}} \ge 2$ ($d_{\text{eff}} = M_p / Q$), $M_e(q_e)$ is *strictly convex* ($M_e'' > 0$), so Jensen’s inequality on $\sum_{e=1}^K M_e(q_e)$ strictly prefers spreading across parallel uplinks while still allowing opportunistic asymmetric partitioning (such as routing intra-pod traffic through Core-damaged `Agg 12` on `fat-tree k=6` so inter-pod traffic gets Core-healthy `Agg 13, 14`).
2. **Outer-linearized LP plateaus and `FlowCut` pruning:** Replacing each concave $\Lambda_e/\theta$ with its affine tangent $\hat{g}_e(x)$ inside `LogSumExp` leaves convex $\text{LSE}(\hat{g})$; linearizing the outer `LogSumExp` via the pure max-envelope LP ($\min_x z$ subject to $\hat{g}_e(x) \le z$) assigns zero gradient to pairs sitting below the fabric’s single worst damaged cut, parking healthy 4-spine pairs at 2-spine Simplex vertices. Minimizing the hybrid max-envelope + outer-`LSE` softmax-tangent LP $(1 - \varepsilon) z + \varepsilon \sum_e w_e \hat{g}_e(x)$ ($w_e \propto e^{\Lambda_e(x^{(t)})}$, $\varepsilon = 0.05$, followed by damped line search on exact $B(x)$) plus a shortest-hop uniform start (`multi_starts = 2`) breaks non-bottleneck plateaus with zero extra LP rows, while setting `prune_subquantum = false` under `MODE_FLOWCUT` retains 1-quantum backup nexthops for ECN escape. (For overprovisioned or unmodeled hop-1 uplinks $C_{\text{uplink}} \gg C_{\text{trunk}}$, `chernoff-mm` also provides opt-in `elastic_streams` slack split-share bounds $x_a \le \min(1, \beta / \min(Q, K_{\text{eff}, 0}))$.)

Re-running `skewed-permutation / roce-write` across `1qp-static`, `4qp-static`, and `4qp-escape` on all three damaged fabrics in **Campaign 17b** (24 cells $\times$ 3 VMs = 72 Linux 7.3.7 KVM cells, $n = 2$ interleaved reps, 0 QP errors; full `[rep 0, rep 1]` rows in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Damaged Fabric (`campaign-roce-c17-elastic`, $n = 2$) | Treatment | Google `wcmp` | `CapacityHopDecay` | `wcmp_chernoff` | **`spray_chernoff`** | Best Ch vs. WCMP |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** (4 Agg–Core down, 25M) | `roce-1qp-static` | 64.6 | 61.2 | 110.5 | **112.7** | **+74.5%** |
| **Fat-Tree `k=4`** (4 Agg–Core down, 25M) | `roce-4qp-static` / `escape` | **117.1** / 111.0 | 119.0 / 111.3 | 115.1 / 112.8 | 116.2 / **115.6** | -0.8% / **+4.1%** |
| **Fat-Tree `k=6`** (45 sw, 6 cuts, 20M) | `roce-1qp-static` | 232.8 | 227.2 | **243.7** | 237.5 | **+4.7%** |
| **Fat-Tree `k=6`** (45 sw, 6 cuts, 20M) | `roce-4qp-static` / `escape` | **282.4** / 258.5 | 281.6 / 260.5 | 276.8 / 265.3 | 278.2 / **270.2** | -1.5% / **+4.5%** |
| **Clos(16, 4)** (8 leaf–spine down, 25M) | `roce-1qp-static` | 291.9 | 250.8 | 291.8 | **293.5** | **+0.5%** *(+17.0% vs. cap)* |
| **Clos(16, 4)** (8 leaf–spine down, 25M) | `roce-4qp-static` / `escape` | **388.4** / **354.2** | 354.5 / 329.4 | 373.2 / 346.8 | 346.3 / 340.5 | -3.9% / -2.1% *(overlapping)* |

In max-min fair closed-loop 4-QP simulation (`analysis/chernoff_damaged_clos_sim.py`), per-QP `Chernoff-Sketch` ($n_{\text{eff}} = 4$) lifts `clos(16, 4)` from 479.7 (`n_eff = 1`) to 965.5 Mbps (+3.5% over WCMP’s 932.8), `fat-tree k=4` to 373.2 Mbps (+19.9% over WCMP’s 311.3), and `fat-tree k=6` from 473.7 to 869.3 Mbps (+8.4% over WCMP’s 801.7). In real `rdma_rxe` packets, Campaign 17’s -21.4% and -29.1% 4-QP collapses shrink into repeat-overlapping parity (-3.9% to -0.8% static, and +4.1% to +4.5% ahead of Google WCMP under `4qp-escape`) while preserving +74.5% and +4.7% 1-QP gains.

---

## 2. Formal Subsumption and Recovery of Google WCMP

Our framework recovers Google WCMP (Zhou et al., EuroSys 2014) along two independent axes—topologically via tier-free `CapacityHopDecay` and variationally via `Chernoff-MM`’s fluid limit—while extending WCMP across severed valley-free cuts, asymmetric global gathers, and atomic 1-QP elephants.

Let $G = (V_0 \sqcup V_1 \sqcup \dots \sqcup V_L, E)$ be an $(L + 1)$-tier **striped folded Clos / $k$-ary Fat-Tree**: hosts attach to ToRs $V_0$, edges run strictly between adjacent tiers $V_r \leftrightarrow V_{r+1}$ with uniform nominal capacity $C$, and from every apex switch $c \in V_\ell$ there is a unique downward valley-free path to any destination ToR $t \in V_0$ (pods partition tier-$r$ switches into stripes with no higher-tier intra-pod shortcuts). Let $F \subseteq E$ be an arbitrary set of failed links.

### Theorem 1 — Topology-Only WCMP Recovery and Valley Subsumption (`CapacityHopDecay`)

Consider `Strategy::SprayDag { dag: ShortestPathDag { max_fanout: None }, weights: CapacityHopDecay { max_weight: W, decay: γ, prune_subquantum: true } }`, taking zero tier labels as input:

1. **Bipartite parity and $\Delta = 0$ valley-free isolation:** Any walk in $G \setminus F$ from $u \in V_r$ to $t \in V_0$ with maximum tier $\ell \ge r$ takes at least $\ell - r$ upward steps and $\ell$ downward steps, so $\text{len}(P) \ge 2\ell - r$ with equality iff $P$ is valley-free ($r \nearrow \ell \searrow 0$). Because striped pods have no higher-tier intra-pod shortcuts, whenever a valley-free path from $s \in V_0$ to $t \in V_0$ survives at minimum apex tier $\ell_0(s, t)$, every surviving valley-free path has shortest length $d_0 = 2\ell_0(s, t)$ ($\Delta = 0$) while every valley path takes at least $+2$ extra hops ($\Delta \ge 2$).
2. **Exact integer reduction to Google WCMP:** Let $P_0(s, t) = \{v \in N_{G \setminus F}(s) : \Delta_t(v) = 0\}$ have bottom-up pointing-DAG capacities $C_t(v)$, sum $S_0 = \sum_{v \in P_0} C_t(v)$, and maximum $C_{\max, 0} = \max_{v \in P_0} C_t(v) \ge S_0 / |P_0|$. Whenever
   $$\gamma \;>\; \sqrt{2 W |P_0(s, t)|}$$
   (for $W = 252, |P_0| \le 4$, $\gamma = 64$ suffices), every $\Delta \ge 2$ valley port quantizes to 0 and is pruned, and on every $\Delta = 0$ port $v \in P_0(s, t)$ the class sum $S_0$ cancels identically in floor division:
   $$w(s \to v) \;=\; \left\lfloor \frac{W \cdot C_t(v) \cdot S_0 + \frac{1}{2} C_{\max, 0} S_0}{C_{\max, 0} S_0} \right\rfloor \;=\; \left\lfloor \frac{W \cdot C_t(v) + \frac{1}{2} C_{\max, 0}}{C_{\max, 0}} \right\rfloor.$$
   Because `ShortestPathDag` applies the identical bottom-up recursion in `Context::Pointing`, `CapacityHopDecay` produces identical forwarding DAGs and edge-traversal probabilities to Google WCMP across every valley-free-connected pair (verified exhaustively across 10,724/10,724 damaged 2-tier Clos pairs, 5,400/5,400 damaged $k = 6$ Fat-Tree pairs, and 9,984/9,984 arbitrarily damaged $k = 4$ Fat-Tree pairs in [`verify_wcmp_subsumption.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/verify_wcmp_subsumption.py)).
3. **Survivability subsumption:** When $F$ severs all valley-free paths between $(s, t)$ while $G \setminus F$ stays connected (350 pairs in our sweep), valley-free WCMP blackholes $(s, t)$, whereas `ShortestPathDag` promotes shortest surviving 4- or 6-hop valley paths to $\Delta = 0$ with capacity-proportional weights, and admits $\gamma^{-\Delta}$-decayed single-bounce valleys at finite $\gamma \in [2, 16]$.

> [!NOTE]
> **Sharpness of both hypotheses:**
> 1. *Non-striped full-mesh 3-tier Clos:* If every pod Agg connects to every Core and two ToRs in the same pod lose all 2-hop Agg paths, a 4-hop Core path (`0 → 1 → 2 → 1 → 0`, valley-free at $\ell = 2$) ties in hop count with a 4-hop sibling-ToR valley (`0 → 1 → 0 → 1 → 0`), so tier-blind `ShortestPathDag` splits across both.
> 2. *Heterogeneous immediate uplink speeds:* When a ToR uplink itself degrades (e.g., 100G LAG feeding a 400G spine), Zhou et al. (§3.2) cap hop-1 weight by $\min(\text{cap}(u, v), C_t(v))$, whereas `CapacityHopDecay` weights hop-1 by $C_t(v)$ so 3-tier 100G ToR$\to$Agg links feeding Aggs with 300G vs. 200G of surviving Core capacity preserve 3:2 ratios rather than clamping to 1:1. Variational `Chernoff-MM` resolves heterogeneous edge capacities across all tiers jointly in its LP constraints.

### Theorem 2 — Variational Recovery and Three-Regime Subsumption (`Chernoff-MM`)

Over any verified destination-rooted state DAG $\mathcal{D}$ (constrained to per-`(src, dst)` splits at hop-1 `Spray` and shared per-destination splits at hops 2+ `Pointing`) with two-counter sketches $(M_p, V_p)$ and $n_{\text{eff}, p} = M_p^2 / V_p \in [1, \infty)$, `Chernoff-MM` minimizes the two-moment CGF surrogate (an exact Chernoff upper bound on $\mathbb{E}[\max_e L_e]$ when each class consists of $n_{\text{eff}, p}$ items of size $M_p / n_{\text{eff}, p}$)
$$B(x) \;=\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{e \in E} \exp\!\left(\sum_{p} n_{\text{eff}, p} \log\!\Big(1 - q_{p,e}(x) + q_{p,e}(x)\, e^{\theta M_p / (n_{\text{eff}, p} C_e)}\Big)\right)$$
via outer-linearized LP steps over the **reverse-mode DAG Markov perturbation Jacobian** $G_{e', a_k} = \bar{W}_{u, e'}\big(H_{a_k}(e') - P(u \leadsto e')\big)$, spanning three regimes in $n_{\text{eff}}$:

1. **Fluid limit ($n_{\text{eff}, p} \to \infty$ at fixed $M_p$):** Uniformly on $\Delta(\mathcal{D})$, $B(x) = \max_e \mu_e(x) + O(\sqrt{(\log |E|) / \min_p n_{\text{eff}, p}}) \to \max_e \mu_e(x)$, and $\frac{\partial(\Lambda_e / \theta)}{\partial q_{p,e}} \to \frac{M_p}{C_e}$ becomes independent of $q$, telescoping $G_{e', a_k}$ on the flow-conservation polytope to the exact min-max multicommodity-flow LP in one step:
   - *Uniform fluid recovery:* On damaged `Clos(N, K)` where $1 \le M \le N - 1$ leaves lose a spine (cut bound $\frac{N-1}{K-1}$), every healthy leaf’s WCMP load onto a healthy spine satisfies $\frac{M}{K-1} + \frac{N-1-M}{K} \le \frac{N-1}{K-1}$, so Google WCMP is cut-optimal and fluid `Chernoff-MM` recovers WCMP’s capacity ratios ($(2/3, 1/3)$ to $< 10^{-3}$ on a 2- vs. 1-core damaged Fat-Tree pod).
   - *Non-uniform fluid dominance:* On `Clos(4, 4)` with `(Leaf 0, Sp0)` and `(Leaf 1, Sp0)` down under a $3 \to 1$ gather (`0, 1, 2 -> 3` at rate 1 each), myopic WCMP splits healthy `Leaf 2` equally $(1/4, 1/4, 1/4, 1/4)$, overloading `Sp1..3 -> Leaf 3` to $11/12 \approx 0.9167$ while leaving `Sp0 -> Leaf 3` at $1/4$. Fluid `Chernoff-MM` shifts `Leaf 2` to $(3/4, 1/12, 1/12, 1/12)$ (`252:28:28:28`), hitting the $3/4 = 0.7500$ cut optimum (-18.2%) on the same valley-free paths.
2. **Moderate-$n_{\text{eff}}$ saddle-point limit:** Expanding $\Lambda_e/\theta \approx \mu_e + \frac{\theta}{2}\sigma_e^2$ around active bottleneck multiplicity $M_{\text{eff}} \in [1, |E|]$ yields $\theta^* = \sqrt{2 \log M_{\text{eff}}} / \sigma_{e^*}$ and $B(x) \approx \max_e (\mu_e(x) + \sqrt{2 \log M_{\text{eff}}}\,\sigma_e(x))$, matching [Part 5](05-the-flat-optimum-trap.md)’s empirical $k = 1.50$ at $M_{\text{eff}} \approx 3.1$.
3. **Atomic limit ($n_{\text{eff}, p} = 1$):** At $q \in \{0, 1\}$, $\frac{1}{\theta}\log(1 - q + q e^{\theta w}) \equiv w q$ is exact while multi-pair shared edges incur product-MGF collision terms $\prod_p (1 + (e^{\theta w_p} - 1) q_{p,e})$ (strict concave CGF excess $\to w(1 - q) > 0$ per fractional share as $\theta \to \infty$, unlike $Q \ge 2$ where per-pair $M_e(q) = (1 + a_Q q)^Q$ is strictly convex and favors single-pair spreading across parallel links). On the same damaged `Clos(4, 4)` $3 \to 1$ gather with three unit 1-QP elephants (realized strictly via hop-1 `SPRAY_TABLE` weights at Leaves `0, 1, 2` while Spines `0..3` have deterministic single-port `POINTING_TABLE` exits to `Leaf 3`), WCMP averages $\mathbb{E}[\max] = 7/4 = 1.7500$ across its 36 hash outcomes, whereas `Chernoff-MM` ($n_{\text{eff}} = 1$) backpropagates the downlink collision Jacobian and assigns disjoint spines with peak 1.0000 (-42.9%).

| Regime / Property | Google WCMP (Zhou et al. 2014) | `SprayDag(SPF, CapacityHopDecay)` | `Chernoff-MM` (`ChernoffReweight`) |
| :--- | :--- | :--- | :--- |
| **Inputs** | Tier labels + link capacities | Topology + capacities (zero tiers) | Base verified DAG + `(sum_d, sum_d2)` |
| **Uniform fluid Clos/Fat-Tree ($n_{\text{eff}} \to \infty$)** | Cut-optimal capacity ratios | Exact recovery ($\gamma > \sqrt{2 W |P_0|}$, pruned) | Exact recovery (`(2/3, 1/3)` in 1 LP step) |
| **Severed valley-free paths** | Blackholes (needs separate fallback) | Automatic loop-free valley promotion | Optimizes weights over surviving valley DAG |
| **Asymmetric non-uniform fluid gather** | Myopic ($11/12 = 0.9167$ on `Clos(4,4)`) | Myopic at $\gamma \to \infty$; valley offload at finite $\gamma$ | Cut optimum ($3/4 = 0.7500$, -18.2%) |
| **Atomic 1-QP elephants ($n_{\text{eff}} = 1$)** | Hash collisions ($7/4 = 1.7500$) | Hash collisions ($7/4 = 1.7500$) | Disjoint 0/1 spines (1.0000, -42.9%) |

---

## 3. Hitless `POINTING_TABLE` Transitions via Reverse-Kahn Waves (`oFIB`)

In [Part 2](02-same-fib-real-packets.md), updating 128 routers one switch at a time (`ReconcilePlan::for_router`) looped packets in 40/96 SprayPoint schedules (up to 12,288 / 524,288 = 2.34% of demand in [`transient-loop.json`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/sweeps/transient-loop.json)) and 31/108 `SPF-ECMP` schedules: because router $a$ can sit downstream of router $b$ for destination $t_1$ and upstream of $b$ for destination $t_2$, no switch-level permutation orders every destination simultaneously.

Generalizing `oFIB` (François & Bonaventure, IEEE/ACM ToN 2007) from single-table shortest-path trees to arbitrary multipath `Spray -> Pointing` sink DAGs requires zero packet-header version bits—using the exact reverse-Kahn rank $\text{rank}_{\text{new}}(u, t)$ that `verifyPointingDAG` already computes:

### Theorem 3 — Lexicographic Lyapunov Safety for Reverse-Kahn `POINTING_TABLE` Waves

Fix a destination $t$, an old verified pointing DAG $D_{\text{old}}$ with reverse-Kahn rank $\text{rank}_{\text{old}}$ (restricted to surviving physical edges $E \setminus F$), and a new verified pointing DAG $D_{\text{new}}$ with reverse-Kahn rank $\text{rank}_{\text{new}}$. Let $U \subseteq V$ be the subset of switches that have installed $D_{\text{new}}$ for $t$, forming the mixed transit relation $D_{\text{mix}}(u) = D_{\text{new}}(u)$ if $u \in U$, else $D_{\text{old}}(u) \setminus F$.

Whenever $U$ is **downward-closed** in $D_{\text{new}}$ ($\forall u \in U,\; \forall v \in D_{\text{new}}(u),\; v \in U$) and bounded by $\max_{u \in U} \text{rank}_{\text{new}}(u) \le B$—which holds at every reverse-Kahn rank wave $U_k = \{u : \text{rank}_{\text{new}}(u) \le k\}$ ($k = 0, 1, \dots, R_{\max}$) and at every single-operation prefix within each wave—the combined potential
$$\phi_U(u) \;=\; \begin{cases} \text{rank}_{\text{new}}(u) & \text{if } u \in U, \\ (B + 1) + \text{rank}_{\text{old}}(u) & \text{if } u \notin U \end{cases}$$
strictly decreases across **every** branch $(u \to v) \in D_{\text{mix}}$:
- $u \in U \implies v \in U$ (by downward closure) and $\phi_U(v) = \text{rank}_{\text{new}}(v) < \text{rank}_{\text{new}}(u) = \phi_U(u)$;
- $u \notin U, v \in U \implies \phi_U(v) = \text{rank}_{\text{new}}(v) \le B < (B + 1) + \text{rank}_{\text{old}}(u) = \phi_U(u)$;
- $u \notin U, v \notin U \implies (u \to v) \in D_{\text{old}}$ and $\phi_U(v) = (B + 1) + \text{rank}_{\text{old}}(v) < (B + 1) + \text{rank}_{\text{old}}(u) = \phi_U(u)$.

Therefore `HasSinkRank D_mix φ_U` holds at every intermediate state: no forwarding walk can form a transient cycle under **any** hop-1 `SPRAY_TABLE` state (old, new, or mixed), and when $F = \emptyset$ (graceful `DrainRankDag` maintenance drains, link restorations, or live DAG swaps) every non-destination router retains a live, strictly rank-decreasing transit exit with **zero transient loops and zero transient blackholes**.

We implemented this three-phase wave planner as `ReconcilePlan::staged_between` (and `EventAction::ReconcileStaged`) in [`crates/spraypoint-core/src/reconcile.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/reconcile.rs)—pre-shrinking `Context::Spray` onto surviving/non-draining `old ∩ new` neighbors in Wave 0, isolating shared `GroupId` mutations via temporary scratch IDs across Waves $1 \dots R_{\max}$, and opening newly restored links + garbage-collecting old groups in the final wave—and swept it across all 204 retained 128-router fault-recovery schedules from [Part 2](02-same-fib-real-packets.md) ([`analysis/verify_hitless_ofib.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/verify_hitless_ofib.py)):

| Strategy (`N` 128-router schedules) | Update Schedule | Schedules w/ Loops | Peak Looped Demand | Median Steps / Waves | Median Lost Demand-Steps |
| :--- | :--- | ---: | ---: | ---: | ---: |
| `SprayPoint` (`96`) | Router-by-router (`asc`/`desc`/`seed`) | 40 / 96 (41.7%) | 12,288 (2.34%) | 128 routers | 470,016 |
| `SprayPoint` (`96`) | **Reverse-Kahn Waves (`staged_between`)** | **0 / 96 (0.0%)** | **0 (0.00%)** | **6 waves** (4–10) | **16,384** (-96.5%) |
| `SpfEcmp` (`108`) | Router-by-router (`asc`/`desc`/`seed`) | 31 / 108 (28.7%) | 7,168 (1.37%) | 128 routers | 249,344 |
| `SpfEcmp` (`108`) | **Reverse-Kahn Waves (`staged_between`)** | **0 / 108 (0.0%)** | **0 (0.00%)** | **5 waves** (4–7) | **0** (-100.0%) |

Stepping single-operation by single-operation in [`crates/spraypoint-sim/tests/hitless_ofib.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-sim/tests/hitless_ofib.rs) across live `WaypointRings → DrainRankDag → Slack1Dag → HarmonicDag → ChernoffReweight → SpfEcmp` migrations and link restorations also verified 0 looped flows and 0 dropped flows at 100% of individual `ForwardingOperation` prefixes.

---

## 4. Lean 4 Mechanization and Reproducibility

Every theorem across Sections 2 and 3 is mechanized in **Lean 4.35.0 + Mathlib4** ([`lean/`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/lean), `nix build .#checks.x86_64-linux.lean-proofs`) with zero `sorry` axioms, audited at compile time via `Lean.collectAxioms` (`#assert_standard_axioms` in [`lean/SpraypointProofs.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs.lean)):
- [`ContextSafety.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ContextSafety.lean): 1-bit `Spray -> Pointing` loop-freedom (`no_forwarding_cycle`, `spray_only_at_head`, `spray_trace_hops_le_succ_rank`) and Theorem 3 reverse-Kahn `oFIB` wave safety (`mixedPoint_hasSinkRank`, `no_transient_cycle_during_reverse_kahn_wave`, `transient_wave_spray_hops_bounded`, `hitless_drain_or_swap_zero_blackhole_and_loop_free`; mirrored in `-XSafe` Haskell via `planHitlessWaves` in [`haskell/SprayPoint/Kernel.hs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Kernel.hs)).
- [`WcmpTopology.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/WcmpTopology.lean): Theorem 1 bipartite parity (`Walk.length_eq_two_maxTier_iff_isValleyFree`), striped Clos/Fat-Tree valley isolation (`Walk.striped_tor_valley_isolation`), non-striped 4-hop sharpness counterexample (`non_striped_four_hop_tie_counterexample`), and exact `Nat.div` floor-division WCMP collapse (`valley_port_quantizes_to_zero`, `delta_zero_exact_nat_wcmp_recovery`).
- [`ChernoffMm.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ChernoffMm.lean): Theorem 2 CGF strict concavity (`cgfSurrogate_strictConcaveOn`, `cgfSurrogate_gt_linear_on_interior`), stabilized gradient & global affine majorizer (`cgfGradStabilized_eq_cgfGrad`, `cgfSurrogate_le_affine_majorizer`), two-counter fluid sandwich & LogSumExp envelope (`sketchCgf_fluid_sandwich`, `logSumExp_envelope`), reverse-mode DAG Jacobian telescoping (`reverse_mode_jacobian_telescopes`), and damaged-Clos WCMP cut optimality & `Chernoff-MM` dominance (`uniform_damaged_clos_wcmp_cut_optimal`, `damaged_clos44_fluid_and_atomic_dominance`).

```sh
# 1. Lean 4 + Mathlib4 proofs, Safe-Haskell kernel + wave planner, and Rust tests:
nix build .#checks.x86_64-linux.lean-proofs .#checks.x86_64-linux.haskell-alacarte
nix develop -c cargo test -p chernoff-mm -p spraypoint-core -p spraypoint-sim --test hitless_ofib

# 2. WCMP subsumption sweep, damaged-Clos elastic 4-QP sim, and 204-schedule oFIB audit:
nix develop -c python3 analysis/verify_wcmp_subsumption.py
nix develop -c python3 analysis/chernoff_damaged_clos_sim.py
nix develop -c cargo build -p spraypoint-sim --release --bin spraypoint-sim --example sweep
nix develop -c python3 analysis/verify_hitless_ofib.py

# 3. Campaign 17 (756 cells) & Campaign 17b elastic multi-QP validation (72 cells):
./scripts/run-sokk02-chernoff-wcmp.sh
nix build .#campaign-17b-elastic-clos-16-4-dmg .#campaign-17b-elastic-fattree-k4-dmg .#campaign-17b-elastic-fattree-k6-dmg
```

What began in [Part 1](01-spraypoint-from-scratch.md) as a prototype of one hyperscale expander paper reduced to two small primitives: a **1-bit ingress-to-transit context boundary** certifying loop-free steady-state and wave-transitioned multipath forwarding over any sink DAG, and a **two-counter CGF majorizer** pricing mean load, Bernoulli collision variance, and heavy-tailed skewness on one continuous scale.

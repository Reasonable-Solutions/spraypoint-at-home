# Part 17: Closing the Clos Loop — Campaign 17 RoCEv2, Elastic Multi-QP Bounds, and Lean-Verified WCMP Subsumption

*Part 17 of [SprayPoint at Home](./). Previous: [Part 16: Escaping Networking — Hyperparameter-Free `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch](16-chernoff-mm-oblivious-dispatch.md).*

[Part 15](15-dag-zoo-and-wcmp-valleys.md) left damaged 3-tier Fat-Trees at the myopic-WCMP boundary: tier-free `CapacityHopDecay` recovered Google WCMP’s surviving downstream capacity ratios and added loop-free valley detours, yet static downstream ratios still overloaded ToR–Agg uplinks whenever the active bottleneck sat lower in the tree. [Part 16](16-chernoff-mm-oblivious-dispatch.md) derived zero-hyperparameter **`Chernoff-MM`** from two-counter `(sum_d, sum_d2)` sketches outside networking.

This final post closes both loops:
1. We package `Chernoff-MM` as a zero-dependency Rust crate ([`crates/chernoff-mm`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/crates/chernoff-mm)), wire it into `spraypoint-core` behind local base-DAG verification, and run **Campaign 17** (`756` Linux 7.3.7 `rdma_rxe` RoCEv2 cells across damaged `clos(16, 4)`, `fat-tree k=4`, and `fat-tree k=6`)—exposing both +29.6% 1-QP gains and an instructive open-loop vs. closed-loop elastic 4-QP failure mode.
2. We prove **two formal Google WCMP recovery and subsumption theorems**—topological (`CapacityHopDecay`) and variational (`Chernoff-MM`)—and mechanize the entire chain in **Lean 4.35.0 + Mathlib4** ([`lean/`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/lean)) with zero `sorry` axioms.

---

## 1. Campaign 17: Damaged Clos & Fat-Tree RoCEv2 (`756` Cells)

In [`analysis/chernoff_damaged_clos_sim.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/analysis/chernoff_damaged_clos_sim.py), quantizing multi-hop `Chernoff-Sketch` weights into `1..=252` `NHA_GROUP` buckets on [Part 15](15-dag-zoo-and-wcmp-valleys.md)’s three damaged fabrics cut simulated fixed-demand peak link load relative to Google WCMP by 31–45% on 1-QP `skewed-permutation` and `MoE-8` (e.g., 231.8 down to 150.0 on 8-cut `clos(16,4)` `moe-8-1qp`, and 180.3 down to 100.0 on 6-cut `fat-tree k=6` `skewed-perm-1qp`, holding under ±25% telemetry noise).

We then wired `Strategy::ChernoffReweight { base, sketches, max_weight, prune_subquantum, resolved }` into [`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs)—solving LP steps once at the controller while each switch validates resolved nexthops locally against its reverse-Kahn-verified base DAG in 0.1 ms—and ran **Campaign 17** on `sokk-02` (252 cells $\times$ 3 damaged fabrics = 756 cells, $n = 2$ interleaved reps, 0 QP errors, `0.0000` OOO; full 12-row highlight and 12-row topology tables in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)):

| Damaged Topology & Static RoCEv2 Cell ($n = 2$ mean) | Google `wcmp` | `CapacityHopDecay` | `wcmp_chernoff` | **`spray_chernoff`** | `spray_ch` (±25% noise) | Best Ch vs. WCMP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Fat-Tree `k=4`** `skewed-perm / 1qp` (Mbps) | 98.2 | 96.4 | 125.5 | **127.2** | 114.2 (+16.3%) | **+29.6%** |
| **Fat-Tree `k=4`** `ring / 1qp` step p50 (ms) | 233.5 | 211.7 | **183.8** | 250.0 | 210.0 (-10.1%) | **-21.3%** |
| **Fat-Tree `k=4`** `mixed-fct / 1qp` mice p99 (ms) | 362.0 | 378.5 | 304.7 | 303.6 | **270.1** (-25.4%) | **-16.1%** *(4qp: -15.5%)* |
| **Clos(16, 4)** `elephant-4 / 4qp` (Mbps) | 127.7 | 132.7 | 129.3 | **149.0** | 133.1 | **+16.7%** |
| **Clos(16, 4)** `ring / 4qp` step p50 (ms) | 313.9 | 269.2 | 353.9 | **254.0** | 279.4 | **-19.1%** *(1qp mice: -24.8%)* |
| **Fat-Tree `k=6`** `moe-8 / 1qp` step p50 (ms) | 503.1 | 507.4 | **460.6** | 519.6 | 511.4 | **-8.4%** *(1qp ring: -5.2%)* |
| **Clos(16, 4)** `skewed-perm / 4qp` (Mbps) | **413.7** | 383.2 | 325.4 | 286.8 | 232.8 | -21.4% *(elastic cap)* |
| **Fat-Tree `k=6`** `skewed-perm / 4qp` (Mbps) | 355.4 | **371.8** | 244.5 | 252.1 | 238.5 | -29.1% *(elastic cap)* |

Averaged across all 252 cells per topology (combining `1/4/8 QP` static and `FlowCut` escape modes):
- On **damaged `fat-tree k=4`**, `spray_spf_chernoff` beat Google `wcmp` overall (+6.9% write goodput at 113.0 vs. 105.7 Mbps, and -13.8% mixed mouse p99 at 262.3 vs. 304.3 ms; `wcmp_chernoff` cut Ring p50 by -5.2%).
- On **damaged `clos(16, 4)` and 45-switch `fat-tree k=6`**, `CapacityHopDecay` led Ring p50 (303.4 vs. 326.8 ms and 349.8 vs. 366.0 ms) and `k = 6` writes (191.7 vs. 190.0 Mbps), while `Chernoff`’s gains on `1-QP` cells were offset in the 252-cell mean by `4-QP` / `8-QP` elastic write capping (`197.2` / `181.7` vs. `224.5 Mbps` on `clos(16,4)` and `162.6` / `163.9` vs. `190.0 Mbps` on `k = 6`).

### Open-Loop Pinning vs. Closed-Loop Elastic Multi-QP Capping

1. **Where `Chernoff-Sketch` shines (1-QP static RoCEv2 and `fat-tree k=4`):** Whenever each stream occupies at most one link at a time, eliminating hash collisions delivers +29.6% write goodput (-77% to -80% ECN marks), -19% to -21% Ring latency, and -16% to -25% mixed 64 KB RPC mouse p99.
2. **Why `4-QP` elastic bulk writes regressed (-21.4% and -29.1%):** Two effects compounded. First, Campaign 17’s harness (`build_chernoff_sketches` in [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py)) passed `flows_per_pair = 1` rather than `flows_per_pair * qps_per_flow`, feeding **pair-aggregated $n_{\text{eff}} = 1$ sketches** even on 4-QP and 8-QP cells so the solver modeled 4 elastic QPs as one indivisible elephant. Second, an open-loop fixed-demand objective treats each pair’s rate as fixed and pins onto a single 25 Mbps uplink to eliminate hash variance, whereas closed-loop elastic QPs expand to fill parallel uplinks ($4 \times 25 = 100\text{ Mbps}$) when left spread. Likewise, `prune_subquantum = true` prunes backup ports that host `FlowCut` escape (`4qp/8qp-escape`) needs to re-hash onto.
3. **Untested follow-up for elastic multi-QP classes:** A tight box cap $x_{ij} \le 1 / \min(Q, K)$ is too restrictive whenever $Q \ge K$ (e.g., $Q = 4$ QPs across $K = 4$ spines collapses $\sum_{j=1}^4 x_{ij} = 1$ to uniform $(1/4, 1/4, 1/4, 1/4)$, ruling out asymmetric WCMP ratios). The natural (untested) extension combines per-QP sketches ($n_{\text{eff}} = Q$, $d_{\text{eff}} = M_p / Q$), a *slack* box bound $x_{ij} \le \min(1, \beta / \min(Q, K))$ with $\beta \in (1, 2]$ (preventing 4-into-1 single-link collapse while keeping asymmetric capacity ratios feasible), and `prune_subquantum = false` whenever host `FlowCut` escape is active.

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

Over any verified multi-hop DAG $\mathcal{D}$ with two-counter sketches $(M_p, V_p)$ and $n_{\text{eff}, p} = M_p^2 / V_p \in [1, \infty)$, `Chernoff-MM` minimizes
$$B(x) \;=\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{e \in E} \exp\!\left(\sum_{p} n_{\text{eff}, p} \log\!\Big(1 - q_{p,e}(x) + q_{p,e}(x)\, e^{\theta M_p / (n_{\text{eff}, p} C_e)}\Big)\right)$$
via the **reverse-mode DAG Markov perturbation Jacobian** $G_{e', a_k} = \bar{W}_{u, e'}\big(H_{a_k}(e') - P(u \leadsto e')\big)$, spanning three regimes in $n_{\text{eff}}$:

1. **Fluid limit ($n_{\text{eff}, p} \to \infty$ at fixed $M_p$):** Uniformly on $\Delta(\mathcal{D})$, $B(x) = \max_e \mu_e(x) + O(\sqrt{(\log |E|) / \min_p n_{\text{eff}, p}}) \to \max_e \mu_e(x)$, and $\frac{\partial(\Lambda_e / \theta)}{\partial q_{p,e}} \to \frac{M_p}{C_e}$ becomes independent of $q$, telescoping $G_{e', a_k}$ on the flow-conservation polytope to the exact min-max multicommodity-flow LP in one step:
   - *Uniform fluid recovery:* On damaged `Clos(N, K)` where $1 \le M \le N - 1$ leaves lose a spine (cut bound $\frac{N-1}{K-1}$), every healthy leaf’s WCMP load onto a healthy spine satisfies $\frac{M}{K-1} + \frac{N-1-M}{K} \le \frac{N-1}{K-1}$, so Google WCMP is cut-optimal and fluid `Chernoff-MM` recovers WCMP’s capacity ratios ($(2/3, 1/3)$ to $< 10^{-3}$ on a 2- vs. 1-core damaged Fat-Tree pod).
   - *Non-uniform fluid dominance:* On `Clos(4, 4)` with `(Leaf 0, Sp0)` and `(Leaf 1, Sp0)` down under a $3 \to 1$ gather (`0, 1, 2 -> 3` at rate 1 each), myopic WCMP splits healthy `Leaf 2` equally $(1/4, 1/4, 1/4, 1/4)$, overloading `Sp1..3 -> Leaf 3` to $11/12 \approx 0.9167$ while leaving `Sp0 -> Leaf 3` at $1/4$. Fluid `Chernoff-MM` shifts `Leaf 2` to $(3/4, 1/12, 1/12, 1/12)$ (`252:28:28:28`), hitting the $3/4 = 0.7500$ cut optimum (-18.2%) on the same valley-free paths.
2. **Moderate-$n_{\text{eff}}$ saddle-point limit:** Expanding $\Lambda_e/\theta \approx \mu_e + \frac{\theta}{2}\sigma_e^2$ around active bottleneck multiplicity $M_{\text{eff}} \in [1, |E|]$ yields $\theta^* = \sqrt{2 \log M_{\text{eff}}} / \sigma_{e^*}$ and $B(x) \approx \max_e (\mu_e(x) + \sqrt{2 \log M_{\text{eff}}}\,\sigma_e(x))$, matching [Part 5](05-the-flat-optimum-trap.md)’s empirical $k = 1.50$ at $M_{\text{eff}} \approx 3.1$.
3. **Atomic limit ($n_{\text{eff}, p} = 1$):** At $q \in \{0, 1\}$, $\frac{1}{\theta}\log(1 - q + q e^{\theta w}) \equiv w q$ has zero variance penalty while interior splits incur strict concave excess $\to w(1 - q) > 0$ as $\theta \to \infty$. On the same damaged `Clos(4, 4)` $3 \to 1$ gather with three unit 1-QP elephants, WCMP averages $\mathbb{E}[\max] = 7/4 = 1.7500$ across its 36 hash outcomes, whereas `Chernoff-MM` ($n_{\text{eff}} = 1$) backpropagates the downlink collision Jacobian and assigns disjoint spines with peak 1.0000 (-42.9%).

| Regime / Property | Google WCMP (Zhou et al. 2014) | `SprayDag(SPF, CapacityHopDecay)` | `Chernoff-MM` (`ChernoffReweight`) |
| :--- | :--- | :--- | :--- |
| **Inputs** | Tier labels + link capacities | Topology + capacities (zero tiers) | Base verified DAG + `(sum_d, sum_d2)` |
| **Uniform fluid Clos/Fat-Tree ($n_{\text{eff}} \to \infty$)** | Cut-optimal capacity ratios | Exact recovery ($\gamma > \sqrt{2 W |P_0|}$, pruned) | Exact recovery (`(2/3, 1/3)` in 1 LP step) |
| **Severed valley-free paths** | Blackholes (needs separate fallback) | Automatic loop-free valley promotion | Optimizes weights over surviving valley DAG |
| **Asymmetric non-uniform fluid gather** | Myopic ($11/12 = 0.9167$ on `Clos(4,4)`) | Myopic at $\gamma \to \infty$; valley offload at finite $\gamma$ | Cut optimum ($3/4 = 0.7500$, -18.2%) |
| **Atomic 1-QP elephants ($n_{\text{eff}} = 1$)** | Hash collisions ($7/4 = 1.7500$) | Hash collisions ($7/4 = 1.7500$) | Disjoint 0/1 spines (1.0000, -42.9%) |

---

## 3. Lean 4 Mechanization and Reproducibility

Every theorem above is mechanized in **Lean 4.35.0 + Mathlib4** ([`lean/`](https://github.com/Reasonable-Solutions/spraypoint-at-home/tree/main/lean), `nix build .#lean-proofs`) with zero `sorry` axioms, audited at compile time via `Lean.collectAxioms` (`#assert_standard_axioms` in [`lean/SpraypointProofs.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs.lean)):
- [`ContextSafety.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ContextSafety.lean): 1-bit `Spray -> Pointing` loop-freedom (`no_forwarding_cycle`) and single-bounce hop bound (`spray_only_at_head`, `spray_trace_hops_le_succ_rank`).
- [`WcmpTopology.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/WcmpTopology.lean): Theorem 1 bipartite parity (`Walk.length_eq_two_maxTier_iff_isValleyFree`), striped Clos/Fat-Tree valley isolation (`Walk.striped_tor_valley_isolation`), non-striped 4-hop sharpness counterexample (`non_striped_four_hop_tie_counterexample`), and exact `Nat.div` floor-division WCMP collapse (`valley_port_quantizes_to_zero`, `delta_zero_exact_nat_wcmp_recovery`).
- [`ChernoffMm.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ChernoffMm.lean): Theorem 2 CGF strict concavity (`cgfSurrogate_strictConcaveOn`, `cgfSurrogate_gt_linear_on_interior`), stabilized gradient & global affine majorizer (`cgfGradStabilized_eq_cgfGrad`, `cgfSurrogate_le_affine_majorizer`), two-counter fluid sandwich & LogSumExp envelope (`sketchCgf_fluid_sandwich`, `logSumExp_envelope`), reverse-mode DAG Jacobian telescoping (`reverse_mode_jacobian_telescopes`), and damaged-Clos WCMP cut optimality & `Chernoff-MM` dominance (`uniform_damaged_clos_wcmp_cut_optimal`, `damaged_clos44_fluid_and_atomic_dominance`).

```sh
# 1. Lean 4 + Mathlib4 proofs, Safe-Haskell kernel, and Rust unit tests:
nix build .#checks.x86_64-linux.lean-proofs
nix develop -c ghc -O2 -Wall -Werror -ihaskell haskell/SprayPoint/Kernel.hs haskell/SprayPoint/Alacarte.hs
nix develop -c cargo test -p chernoff-mm -p spraypoint-core

# 2. Exhaustive WCMP recovery & three-regime subsumption sweep (~2 s) + damaged-Clos sim:
nix develop -c python3 analysis/verify_wcmp_subsumption.py
nix develop -c python3 analysis/chernoff_damaged_clos_sim.py

# 3. Campaign 17 Linux 7.3.7 KVM RoCEv2 (756 cells on sokk-02):
./scripts/run-sokk02-chernoff-wcmp.sh
```

What began in [Part 1](01-spraypoint-from-scratch.md) as a prototype of one hyperscale expander paper reduced to two small primitives: a **1-bit ingress-to-transit context boundary** certifying loop-free multipath forwarding over any sink DAG, and a **two-counter CGF majorizer** pricing mean load, Bernoulli collision variance, and heavy-tailed skewness on one continuous scale.

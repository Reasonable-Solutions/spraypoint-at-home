# Part 13: Loop-Free Multipath à la Carte — Factoring Datacenter Fabrics Around a 1-Bit Context Boundary

*Part 13 of [SprayPoint at Home](./). Previous: [Part 12: Same Cables, Zero Spines](12-same-budget-zero-spines.md). Next: [Part 14: Swapping the DAG Underneath](14-swapping-the-dag-underneath.md).*

Twelve posts, 12,112 small graphs, millions of flow-hash draws, two router dataplanes, and 85 KVM VMs (across Campaigns 1–13) into this project, it helps to step back and ask what we actually built.

It began as a literal implementation of Section 5 of AWS’s [*RNG: Flat Datacenter Networks at Scale*](https://arxiv.org/html/2604.15261v3) (`arXiv:2604.15261v3`). Between [Part 8](08-ordered-chaos-at-home.md) and [Part 12](12-same-budget-zero-spines.md), the codebase stopped looking like a single-purpose expander protocol and started looking like Swierstra’s *Data Types à la Carte* (2008) or Mokhov, Mitchell, and Peyton Jones’s *Build Systems à la Carte* (2018)—where Make, Shake, Bazel, and Excel factor into orthogonal choices (**scheduler** $\times$ **rebuilder**) over a fixed task graph.

Calling this *"Datacenter Fabrics à la Carte"* would overstate the claim: no routing knob turns a flat expander into a Leaf-Spine Clos. Physical wiring $G$ is an input, like the dependency graph in a build system. What factors cleanly around the 1-bit `Spray -> Pointing` transition is **loop-free multipath routing and transport over a fixed graph $G$**.

This post lays out that factoring: the 1-bit safety kernel (mechanized in Safe Haskell and Lean 4), the five orthogonal policy axes (`DagBuilder` $\times$ `SprayPolicy` $\times$ `HostScheduler` $\times$ `Transport` $\times$ `Backend`) that compose over it, the four interface contracts where naive composition failed in Parts 1–12, the physical limits that do not factor away, and the three open questions in this synthesis that drive Parts 14–16.

---

## 1. Monolithic Fabric Bundles and the VLB Bridge

Datacenter networks are usually deployed as tightly coupled stacks:
- **Cloud TCP:** Folded Clos / Fat-Tree + shortest-path ECMP + TCP.
- **Lossless RDMA:** Fat-Tree + PFC pause frames + DCQCN + Go-Back-N RoCEv2.
- **AWS RNG (2026):** Quasi-random expander + optical ShuffleBox + unweighted SprayPoint + OOO-tolerant transport.

Each layer compensates for the others: Clos tiers give loop-free equal-cost paths without packet state; removing spines leaves `SPF-ECMP` stranded on single direct links; opening non-minimal paths naively creates loops; and per-packet spraying collapses in-order RoCEv2 receivers.

The literature already links Clos and SprayPoint through **Valiant Load Balancing (VLB)**:
- **VL2 (Greenberg et al., SIGCOMM 2009)** treated a folded Clos as a physical instantiation of VLB: every ToR sprays flows *up* to a spine, and that spine points them *down* to the destination ToR. Because the graph is physically bipartite, the two phases (`Spray` up, `Point` down) are encoded in the switch tiers without an explicit context bit.
- **RNG / SprayPoint (`arXiv:2604.15261`, 2026)** drops the spines and replaces global VLB intermediaries with a 1-hop neighbor spray followed by a destination-rooted waypoint DAG (`WP0 .. WPℓ`, `IR`, `OR`). To prevent a packet from spraying twice on a flat graph—even when hop 2 bounces back through the source router—it splits each router’s FIB into two ingress contexts: `SPRAY_TABLE` (`10000`, host ingress) and `POINTING_TABLE` (`10001`, fabric ingress).

The RNG paper frames Clos as the baseline to replace rather than a special case, and running strict $\ell \ge 1$ `WaypointRings` on a 2-tier Clos returns `Unsupported` ([Part 3](03-every-eight-node-graph.md)). Lifting `Spray -> Pointing` out of physical switch tiers and into a 1-bit forwarding context, however, turns loop-freedom into a small, reusable proof boundary.

---

## 2. The 1-Bit Safety Kernel (in Safe Haskell + GADTs)

Why did [Part 10](10-adaptive-wcmp.md)’s router-local adaptive WCMP run asynchronously across 32 switches with zero inter-router coordination and zero micro-loops, and why did [Part 11](11-rocev2-on-expanders.md) run TCP, MPTCP, and Go-Back-N RoCEv2 concurrently on the same router daemon?

Because the forwarding invariant is decoupled from both hop-1 weights and host path selection. Following *Build Systems à la Carte*—where the code in the paper compiles, is total, and enforces its invariants via types—we split the model into a small `-XSafe` trusted kernel ([`haskell/SprayPoint/Kernel.hs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Kernel.hs)) and untrusted `-XSafe` policy combinators ([`haskell/SprayPoint/Alacarte.hs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Alacarte.hs)), checked under `ghc -O2 -Wall -Werror`:

```haskell
{-# LANGUAGE DataKinds, GADTs, Haskell2010, KindSignatures, RankNTypes, Safe #-}
module SprayPoint.Kernel
  ( PosWeight, mkPosWeight, Group, pickWeighted
  , Phase (..), Packet (..), StepOutcome (..), Action (..)
  , PointingDAG, dagDest, dagRank, dagAction      -- constructors NOT exported!
  , verifyPointingDAG, refinePointingWeights
  , RouterFIB (..), stepPacket, tracePacket
  ) where

-- 1. Opaque positive WCMP weight (1..=252): zero weights cannot exist, so `pickWeighted` is total.
newtype PosWeight = UnsafePosWeight { unPosWeight :: Word8 } deriving (Eq, Ord, Show)
type Group = NonEmpty (Nexthop, PosWeight)

-- 2. Type-level 1-bit context GADT (`'Ingress` = Spray, `'Transit` = Pointing).
--    Notice `Routed` ONLY carries `Packet 'Transit`: re-entering `'Ingress` is a GHC type error!
data Phase = Ingress | Transit

data Packet (p :: Phase) where
  AtIngress :: !Router -> !FlowHash -> Packet 'Ingress
  InTransit :: !Router -> !FlowHash -> Packet 'Transit

data StepOutcome
  = Delivered !Router
  | Dropped   !Router
  | Routed    !Port !(Packet 'Transit)

-- 3. Opaque destination-rooted sink DAG: constructible ONLY via reverse-Kahn `verifyPointingDAG`
--    (or support-shrinking `refinePointingWeights`), certifying `dagRank v < dagRank u` on ALL branches.
data PointingDAG = VerifiedDAG
  { dagDest   :: !Router
  , dagGroups :: !(Map Router Group)
  , dagRanks  :: !(Map Router Word)
  }

verifyPointingDAG :: Graph -> Router -> Map Router Group -> Maybe PointingDAG
verifyPointingDAG g dst candGroups
  | not (Set.member dst (graphRouters g)) || Map.member dst candGroups || not allEdgesValid = Nothing
  | otherwise =
      let ranks = peel (Map.singleton dst 0)
      in if Map.size ranks == 1 + Map.size candGroups
           then Just (VerifiedDAG dst candGroups ranks)
           else Nothing
  where
    validSet u    = Set.fromList (map fst (activeNeighbors g u))
    allEdgesValid = all (\(u, grp) -> Set.member u (graphRouters g)
                      && all (\(nh, _) -> Set.member nh (validSet u)) (NE.toList grp))
                        (Map.toList candGroups)
    peel settled  =
      let ready = Map.foldlWithKey' (\acc u grp ->
            if Map.member u settled then acc
            else case traverse (\(nh, _) -> Map.lookup (nhNeighbor nh) settled) (NE.toList grp) of
                   Just rs -> Map.insert u (1 + foldl max 0 rs) acc
                   Nothing -> acc) Map.empty candGroups
      in if Map.null ready then settled else peel (Map.union settled ready)

-- 4. Total single-hop transition: total at `dst` (`Delivered`), no partial `Map.!`,
--    and `dagRanks` gives finite structural fuel for `tracePacket`.
data RouterFIB = RouterFIB
  { sprayGroup  :: !(Maybe Group) -- Table 10000: mutable locally per router without coordination
  , pointingDAG :: !PointingDAG   -- Table 10001: immutable between topology changes
  }

stepPacket :: forall (p :: Phase). RouterFIB -> Packet p -> StepOutcome
stepPacket fib (AtIngress r h)
  | r == dagDest (pointingDAG fib) = Delivered r
  | otherwise = maybe (Dropped r)
      (\grp -> let nh = pickWeighted grp (mixHash h r) in Routed (nhPort nh) (InTransit (nhNeighbor nh) h))
      (sprayGroup fib)
stepPacket fib (InTransit r h) = case dagAction (pointingDAG fib) r of
  Deliver     -> Delivered r
  Unreachable -> Dropped r
  Forward grp -> let nh = pickWeighted grp (mixHash h r) in Routed (nhPort nh) (InTransit (nhNeighbor nh) h)
```

In [`SprayPoint.Alacarte`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Alacarte.hs) (also `{-# LANGUAGE Safe #-}`, banning `unsafeCoerce` and hidden constructors), all five policy axes sit outside that boundary:

```haskell
{-# LANGUAGE Haskell2010, Safe #-}
module SprayPoint.Alacarte where
import SprayPoint.Kernel

type DagBuilder      = Graph -> Router -> Maybe PointingDAG               -- must pass `verifyPointingDAG`
type SprayPolicy     = Graph -> Router -> PortStats -> PointingDAG -> Maybe Group -- reads `PointingDAG` read-only!
type HostScheduler s = s -> Feedback -> (s, FlowHash)

data Fabric s = Fabric
  { fabricTopology      :: !Graph               -- Input physics (NOT synthesized by routing!)
  , fabricDagBuilder    :: !DagBuilder          -- Axis 0: frozen to AWS WaypointRings in Parts 1–12!
  , fabricSprayPolicy   :: !SprayPolicy         -- Axis 1: γ = 1 | NormalizedHopDecay | AdaptiveHopDecay | γ -> ∞
  , fabricHostScheduler :: !(HostScheduler s)   -- Axis 2: Static | Multi-QP/MPTCP | FlowCut/Escape | PerPacket
  , fabricTransport     :: !Transport           -- Axis 3: CUBIC | DCTCP | BBR | MPTCP | RoCEv2GoBackN
  , fabricBackend       :: !Backend             -- Axis 4: Sim | LinuxNetlink | VppDpdk
  }
```

Four properties of the GHC module boundary map directly to the Rust, Lean 4, Linux, VPP, and eBPF codebase:

1. **Type-level 1-bit transition and sealed `PointingDAG`:** `Routed !Port !(Packet 'Transit)` can only wrap `'Transit`, so transit packets cannot re-enter `'Ingress`. Because `VerifiedDAG` is unexported under `-XSafe`, every `PointingDAG` must pass `verifyPointingDAG` (reverse-Kahn sink peeling, mirrored in [`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) and mechanized in Lean 4 in [`lean/SpraypointProofs/ContextSafety.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ContextSafety.lean): `no_forwarding_cycle`, `spray_only_at_head`, `spray_trace_hops_le_succ_rank`) or reweight/prune a verified `PointingDAG` via `refinePointingWeights`. Every transit hop strictly decreases `dagRank`, bounding packet lifetime by `1 + rank`.
2. **`SprayPolicy` cannot invalidate `PointingDAG`:** `SprayPolicy` receives `PointingDAG` read-only (`dagRank`, `dagAction`), so routers can hold arbitrary heterogeneous $(\gamma_0, \dots, \gamma_{n-1})$ concurrently (`buildRouterFIBs` in [`Alacarte.hs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Alacarte.hs)) without loops. Keying `spray_dedup` on `(interface, hop_excess)` keeps `SPRAY_TABLE` `NHA_GROUP` IDs invariant across $\gamma \in [2, 16]$, reducing live adaptation to atomic RCU `PutGroup` (`NLM_F_REPLACE`) swaps.
3. **Narrow host-to-switch interface:** Endpoints vary a 16-bit outer UDP source port (`dport = 4799` in [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c)) or RoCEv2 `grh.flow_label` and read 2 RFC 6040 ECN bits (`CE` / `AccECN` / `BTH.BECN`); switches inspect zero L4 headers.
4. **Pure `ForwardingState` backends:** `spraypoint-sim`, `spraypoint-linux`, and `spraypoint-vpp` interpret the same canonical `ForwardingState` IR with live read-back reconciliation ([Part 2](02-same-fib-real-packets.md)).

```text
  INPUT PHYSICS           AXIS 0 (DAG BUILDER*)        1-BIT PROOF KERNEL             À LA CARTE AXES 1–4
  =============           =====================      ======================           ===================
                                                   ┌────────────────────────┐
  Physical Graph G ──▶ [DagBuilder + Weights] ───▶ │   POINTING_TABLE DAG   │  (certified by verifyPointingDAG;
  (Expander, Mesh,     (*frozen to AWS rings       └───────────▲────────────┘   immutable between link changes)
   Cube, Clos*)         & 1:1 weights in 1–12)                 │ 1-bit GADT transition ('Ingress -> 'Transit)
                                                   ┌───────────┴────────────┐
                                                   │    SPRAY_TABLE WCMP    │◀── Axis 1: SprayPolicy (γ, norm, adaptive ρ_r)
                                                   └───────────▲────────────┘
                                                               │ 5-tuple / outer UDP sport hash + RFC 6040 ECN
                                                   ┌───────────┴────────────┐
                                                   │   Host eBPF / Verbs    │◀── Axis 2: HostScheduler (static, multi-QP, FlowCut)
                                                   └───────────▲────────────┘
                                                               │ socket / ibv_qp
                                                   ┌───────────┴────────────┐
                                                   │   L4 Transport & CC    │◀── Axis 3: CUBIC | DCTCP | BBR | MPTCP | RoCEv2
                                                   └────────────────────────┘
                                                         (interpreted by Axis 4: Sim | Linux netlink | VPP/DPDK | Holo IS-IS)
```

*(On a **healthy** 2-tier Clos, physical leaf-to-spine tiers realize the same `Spray -> Point` split with every spine tied at $\Delta = 0$, making a second table redundant. On a **damaged** Clos or Fat-Tree, however, no 0-bit single-table destination FIB—ECMP, Google WCMP, or OSPF/COYOTE—can bounce a valley detour `Leaf A -> Spine S -> Leaf B` while `Leaf B` still forwards up through `Spine S` without creating a `B <-> S` cycle. The 1-bit `'Ingress -> 'Transit` boundary makes damaged-Clos valley bounces loop-free, tested in [Part 15](15-dag-zoo-and-wcmp-valleys.md).)*

---

## 3. Five Orthogonal Axes Over a Fixed Graph $G$

Across Parts 1–12, we held **Axis 0 (`DagBuilder`)** fixed to AWS’s `(p, h, l)` `WaypointRings` (using `SPF-ECMP` on Clos where `WaypointRings` rejects `0/1`) and varied Axes 1–4. Along **Axis 1 (`SprayPolicy`)**, hop-excess decay $\gamma$ (`NormalizedHopDecay` class mass $M_\Delta = B \cdot \gamma^{-\Delta} / c_\Delta$) spans a continuous spectrum:
- **$\gamma = 1$ (unweighted):** Uniform spray across all $d$ ports (AWS RNG’s paper regime), paying ~50–70% extra hop work on diffuse matrices.
- **Static $\gamma \in (1, \infty)$ (`nd2..nd16`):** Traces the static hop-tax vs. elephant-breakout Pareto curve.
- **Router-local $\gamma_r(t) \in [2, 16]$ (`spraypoint_ad`):** Adapts per router from ingress flow conservation $\rho_r = U_{\text{rx,other}} / \max(I_{\text{host}}, 0.55)$.
- **$\gamma \to \infty$ (pruned):** Concentrates hop-1 weight on $\Delta = 0$ shortest-path neighbors, recovering `SPF-ECMP` at the boundary.

| Input Graph $G$ | Axis 1: `SprayPolicy` | Axis 2: `HostScheduler` | Axis 3: `Transport` | Resulting Regime |
| :--- | :--- | :--- | :--- | :--- |
| **Healthy Leaf-Spine (Clos)** | Degenerate ($\Delta = 0$ ECMP) | `static-1` / multi-QP | TCP / RoCEv2 | **Clos ECMP:** uniform 2-hop symmetry; leads `Ring-AllReduce` (`2,198` vs. `2,728 ms` on 64 cables, [Part 12](12-same-budget-zero-spines.md)), spends half its cable ends on zero-host spines. |
| **Large Expander** ($n \sim 1000, d \sim 64$) | Unweighted ($\gamma = 1$) | High flow count / per-packet | OOO-tolerant NIC / UEC | **AWS RNG Regime:** high path diversity ([Part 1](01-spraypoint-from-scratch.md)), relying on NIC hardware to absorb hop-delay spread. |
| **Flat Expander** (`16–128` switches) | `NormalizedHopDecay` (`nd4–nd8`) | `flowcut-ecn-only` (`gap = 0`) | TCP (`CUBIC` / `DCTCP` / `BBR`) | **Weighted FlowCut TCP:** erases `61%–86%` of hop tax, beats `SPF-ECMP` on `regular/32/8` permutations (`357.4` vs. `354.0 Mbps`), mouse `p99` within `1.1–1.9 ms` of SPF ([Parts 8–10](10-adaptive-wcmp.md)). |
| **Flat Expander** (`16–32` switches) | `AdaptiveHopDecay` (`spraypoint_ad`) | `mptcp-8-ecn-25ms` (elephants) + `flowcut-ecn-only` (mice/perm) | Mixed TCP + MPTCP | **Adaptive TCP Fabric:** `+22%–41%` over `SPF-ECMP` on 3-phase shifts, separating hotspot routers from mouse routers ([Part 10](10-adaptive-wcmp.md)). |
| **Flat Expander** (`8–32` switches) | `AdaptiveHopDecay` (`spraypoint_ad`) | `roce-4qp-static` (bulk) / `roce-{4,8}qp-escape` (collectives & mixed) | In-order RoCEv2 (`rdma_rxe`) | **Spine-Free Software RoCEv2:** `2.3×–4.0×` elephant breakouts over Mesh `SPF-ECMP`, `356.3` vs. `346.9 Mbps` 16r permutation, `166.5 ms` mixed mouse `p99` ([Parts 11–12](11-rocev2-on-expanders.md)). |
| **Flat Expander** | **Same `spraypoint_ad` daemon** | Per-application choice | **TCP + MPTCP + RoCEv2** | **Shared Lossy-ECN Fabric:** one router FIB and one `1 ms` `fq_codel` ECN queue serve all three transports without PFC silos ([Part 11](11-rocev2-on-expanders.md)). |

---

## 4. Four Composition Contracts

Nearly every failure mode across Parts 2–11 came from violating an interface contract at one of four boundaries:

### 4.1 `DagBuilder` Admissibility and the $q(1 - q)$ Variance Trap (Parts 3–6)
- **`WaypointRings` rejects connected graphs ([Part 3](03-every-eight-node-graph.md)):** Across all `12,112` connected graphs ($n \le 8$), `WaypointRings` rejected `297,134` constructions even under `bounded-small-v1` (and `0/1` on 2-tier Clos), with non-monotonic behavior in $p$ and `256/256` vs. `60/256` splits on co-expansion witnesses. Note the boundary in `SprayPoint.Kernel`: those rejections came from `WaypointRings` failing to produce a candidate DAG, not from `verifyPointingDAG` requiring rings.
- **Permitted paths vs. flat LP variance ([Parts 4–5](05-the-flat-optimum-trap.md)):** Factoring $R/P = (A/P) \times (E/A) \times (R/E)$ showed `Pointing` matched the physical optimum ($A/P = 1.000$) in `7/8` panel cases while uniform weights doubled expected load ($E/A = 2.022$); installing flat LP/QP splits parked probabilities near $q = 1/2$, maximizing $q(1 - q)$ Bernoulli collision variance until iterated coarsening pushed splits toward $\{0, 1\}$.
- **Surrogate-loss mismatch ([Part 6](06-when-lower-error-lies.md)):** Lowering held-out log error by `14%` dropped `bridge32` win/loss accuracy from `100%` to `33.3%`, and lowering Wasserstein-1 error by `41%` gave `0%` `p95` pinball gain—motivating online router-local feedback over offline traffic-matrix predictors.

### 4.2 Radix Drift, Static Pareto Limits, and Egress Self-Feedback (Parts 9–10)
- Unnormalized `16 : 4 : 1` drifts to `79.2%` detours at $d = 32$; dividing by hop-class multiplicity $c_\Delta$ (`NormalizedHopDecay`, $B = 252$) restored approximate radix invariance (`+4%` to `+10.7%` at $d = 8$).
- Static `nd16` starves elephants (`-45%` to `-55%`) while static `nd2` taxes permutations and mice (`+22–31 ms` `p99`).
- Egress-only utilization sensors oscillate on their own detour spillover; ingress flow conservation $\rho_r = U_{\text{rx,other}} / \max(I_{\text{host}}, 0.55)$ removes that feedback loop.

### 4.3 Host Reordering Contracts and Shallow ECN (Parts 8, 11)
- Standing `960 ms` `netem` bufferbloat collapsed CUBIC flowlets (`240 → 87 Mbps`) until bounded by `1 ms` `fq_codel` ECN.
- Disabling idle-gap timers (`gap_ns = 0`) eliminated thousands of gratuitous switches per run, lifting `1 QP` RoCEv2 goodput `+43%–53%` and tightening seed SD 7×.
- Against in-order `rdma_rxe`, `MODE_PER_PACKET` collapsed goodput by `91%–99%`; multi-subflow MPTCP bloated 64 KB mouse `p99` by `2.5×–4.5×`; and `roce-4qp-static` beat `roce-4qp-escape` by `14%–17%` on continuous bulk writes by avoiding `2–4 ms` drain pauses.

### 4.4 Kernel and Pipeline Substrates (Parts 2, 7, 9, 11)
- Asynchronous router-by-router `POINTING_TABLE` updates still produce transient micro-loops ([Part 2](02-same-fib-real-packets.md)); Linux `NHA_GROUP` `nexthop_is_good_nh()` requires `nud permanent` `/31` neighbors at 128 routers ([Part 9](09-killing-the-hop-tax.md)); Linux `7.3.7` required modulo-8 RFC 9768 `AccECN` tracking, `netem -> tbf` ordering, and `rdma dev set ... netns` ([Part 11](11-rocev2-on-expanders.md)); and `regime-v1` hit `"10" < "2"` JSON key ordering at `diameter >= 10` ([Part 7](07-changing-engines-in-mid-air.md)).

---

## 5. What Does Not Factor Away: Physical Wiring and 1-Bit Ceilings

[Part 12](12-same-budget-zero-spines.md)’s 64-cable comparison (`regular(16,8)` vs. `clos(16,4)`) separated what software routing can and cannot change:
1. **Routing gain (inside the combinator):** SprayPoint lifted `4`-QP elephants `+79%` over `Mesh SPF-ECMP` (`113.1` vs. `63.3 Mbps`) into parity with `clos(16,4)` (`108.2 Mbps`).
2. **Mesh-topology gain (outside the combinator):** On `MoE-8` bursts, the flat mesh beat `clos(16,4)` under *either* routing policy (`1,224` and `1,249 ms` vs. `1,312 ms`) by terminating all 128 cable ends on server racks (`8` links/rack, `53%` 1-hop adjacency).
3. **Clos symmetry edge (outside the combinator):** `clos(16,4)` still led `4`-QP `Ring-AllReduce` (`2,198` vs. `2,728 ms`), and on 32 cables (`regular(16,4)` vs. `clos(16,2)`), walking a 1-hop physical cable cycle (`0→3→4→…→10→0`) halved fabric hop work and closed `76%–89%` of the gap while `clos(16,2)` retained a `7%–27%` lead because expander racks double as transit switches.

The 1-bit combinator itself has two structural limits:
- **At most one non-DAG bounce:** Irreversible `'Ingress -> 'Transit` transition after hop 1 allows at most one valley/detour bounce before monotone descent down `PointingDAG` (and Parts 1–12 left `POINTING_TABLE` weights uniform `1 : 1`, leaving `refinePointingWeights` unused).
- **1-byte weight quantization (`1..=252`):** Retaining unpruned detours at $w_v \ge 1$ introduces an $O(c_\Delta)$ floor once $\gamma^\Delta c_\Delta > 252$, requiring `prune_subquantum = true` or hierarchical groups at $d \ge 32$.

---

## 6. Playbook Summary and Three Open Cracks Launching Parts 14–16

For a fixed wiring budget $G$:
1. **Pick $G$ for workload symmetry vs. rack fan-in:** Leaf-Spine favors wiring-blind `Ring-AllReduce`; flat expanders favor cable/switch efficiency, 1-hop adjacency, and skewed/MoE traffic once paired with non-minimal routing.
2. **Factor the software stack around `Spray -> Pointing`:** Verify `POINTING_TABLE` once per topology event (`verifyPointingDAG`), run `100 ms` `PutGroup`-only adaptive decay on `SPRAY_TABLE`, share one `1 ms` `fq_codel` ECN queue across protocols, and match host entropy to flow type (`flowcut-ecn-only` for TCP mice/permutations, `mptcp-4/8` for TCP elephants, `roce-4qp/8qp-static` for bulk RDMA writes, `roce-{1,4,8}qp-escape` for RDMA RPCs and collectives).

Writing `SprayPoint.Kernel` and `SprayPoint.Alacarte` down explicitly also exposes **three places where Parts 1–12 stopped short of what the 1-bit boundary permits**:

1. **Swapping `DagBuilder` ([Part 14](14-swapping-the-dag-underneath.md)):** `verifyPointingDAG` accepts *any* destination-rooted sink DAG, never mentioning `(p, h, l)` waypoint rings. If we replace `WaypointRings` with 100%-admissible sink DAGs (`ShortestPathDag`, `Slack1Dag`), do the `297,134` small-graph rejections and the `0/1` Clos failure disappear—and where do AWS’s waypoint rings still win up to $n = 1{,}000$?
2. **Damaged Clos/Fat-Trees vs. Google WCMP ([Part 15](15-dag-zoo-and-wcmp-valleys.md)):** On a damaged 3-tier Fat-Tree where surviving pod Aggs tie at $\Delta = 0$ with unequal surviving Core links, hop-only decay and `1 : 1` `POINTING_TABLE` weights ignore downstream capacity, whereas Google WCMP (Zhou et al., EuroSys 2014) reweights capacity but bans valley paths. Can tier-free `CapacityHopDecay` + `refinePointingWeights` unify Google WCMP with loop-free valley routing?
3. **Hyperparameter-free variational dispatch ([Part 16](16-chernoff-mm-oblivious-dispatch.md)):** Can Part 5’s $k = 1.5$ threshold-coarsening grid be replaced by an exact cumulant-generating-function Majorization-Minimization solver (`Chernoff-MM`) driven by two counters `(sum_d, sum_d2)`—and what happens when `0/1` corner pinning meets closed-loop elastic multi-QP RoCEv2?

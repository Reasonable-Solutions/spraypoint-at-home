# Part 13: Loop-Free Multipath à la Carte — Factoring Datacenter Fabrics Around a 1-Bit Context Boundary

*Part 13 of [SprayPoint at Home](./). Previous: [Part 12: Same Cables, Zero Spines](12-same-budget-zero-spines.md). Next: [Part 14: Swapping the DAG Underneath](14-swapping-the-dag-underneath.md).*

Twelve posts, 12,112 exhaustive small graphs, millions of flow-hash realizations, two real router dataplanes, and 68 NixOS KVM campaigns later, it is worth stepping back and asking what this repository actually turned into.

It started as a literal reproduction of Section 5 of AWS’s [*RNG: Flat Datacenter Networks at Scale*](https://arxiv.org/html/2604.15261v3) (`arXiv:2604.15261v3`). Somewhere between [Part 8](08-ordered-chaos-at-home.md) and [Part 12](12-same-budget-zero-spines.md), however, the architecture started looking less like a single-purpose expander protocol and more like one of those classic functional-programming synthesis papers—Swierstra’s *Data Types à la Carte* (2008) or Mokhov, Mitchell, and Peyton Jones’s *Build Systems à la Carte* (2018).

In *Build Systems à la Carte*, the trick is noticing that Make, Shake, Bazel, and Excel are not unrelated monolithic species; they are points in a product space of two orthogonal choices (**scheduler** $\times$ **rebuilder**) operating over a fixed algebraic interface (a task dependency graph).

At first glance, it is tempting to call what we built *"Datacenter Fabrics à la Carte."* **That title goes one step too far—and seeing exactly why it fails is the key to getting the abstraction right.**

You **cannot** recover a Leaf-Spine (Clos) fabric from a flat expander by turning a routing knob. Physical topology is an *input* (like the task graph in a build system), not a policy you can synthesize in software. What *does* factor cleanly—once you stare at the 1-bit `Spray -> Pointing` transition long enough—is **loop-free multipath routing and transport over a given physical graph**.

Here is that synthesis: the 1-bit safety kernel at the heart of SprayPoint (mechanized in both Safe Haskell and Lean 4), the five orthogonal axes (`DagBuilder` $\times$ `SprayPolicy` $\times$ `HostScheduler` $\times$ `Transport` $\times$ `Backend`) that compose on top of it, the four interface contracts where naive composition broke across Parts 1–12, the hard physical line where wiring still refuses to disappear, and the three open cracks in this synthesis that launch Parts 14–16.

---

## 1. The Monolith Trap — and the VLB Bridge Between Clos and SprayPoint

Datacenter networking is usually presented as monolithic bundles:

- **Classic cloud:** Folded Clos / Fat-Tree + shortest-path ECMP + TCP.
- **Classic RDMA:** Fat-Tree + lossless PFC pause frames + DCQCN + IBTA Go-Back-N RoCEv2.
- **AWS RNG (2026):** Quasi-random expander + optical ShuffleBox + unweighted SprayPoint + high-multiplicity / OOO-tolerant transport.

Those bundles feel inseparable because every layer compensates for the invariants of the others. On a Clos, symmetric tiers guarantee loop-free equal-cost paths without extra forwarding state. Drop the spines to build a flat expander, and plain `SPF-ECMP` strands flows on single shortest links; open up non-shortest paths naively, and asynchronous switch updates create forwarding loops; spray individual packets to hide hash collisions, and strict in-order RoCEv2 receivers collapse into Go-Back-N storms.

Notice, though, that the original literature already contains a quiet bridge between Clos and SprayPoint—and it runs through **Valiant Load Balancing (VLB)**:

- **VL2 (Greenberg et al., SIGCOMM 2009)** explicitly framed a folded Clos as a **physical realization of VLB**: every ToR randomly sprays flows *up* to an intermediate spine switch, and that spine points them *down* to the destination ToR. Because the graph is physically layered and bipartite, the two phases (`Spray` up, `Point` down) are hard-coded into the hardware tiers; you do not need a context bit in the forwarding table.
- **RNG / SprayPoint (`arXiv:2604.15261`, 2026)** removes the spine switches and replaces global VLB intermediaries with a **1-hop local neighbor spray**, followed by a **destination-rooted waypoint DAG** (`WP0 .. WPℓ`, `IR`, `OR`). To keep a packet from spraying twice on a flat graph—even when hop 2 legitimately bounces back through the source router—it splits every router’s FIB into two ingress contexts: `SPRAY_TABLE` (`10000`, host ingress) and `POINTING_TABLE` (`10001`, fabric ingress).

The original RNG paper does **not** pitch SprayPoint as a unifying "à la carte" combinator over general fabrics; it treats Clos as the hierarchical baseline to replace and assumes expander-like growth ($2 d^2 p^\ell \ge n$). Indeed, in our strict calculator ([Part 6](06-when-lower-error-lies.md)), running strict $\ell \ge 1$ SprayPoint on a 2-tier Clos returns `Unsupported`, because a bipartite leaf-spine graph does not expand past two tiers the way a random regular graph does.

Yet what emerged empirically across Parts 1–12 is that **lifting `Spray -> Pointing` out of physical tiers and into a 1-bit forwarding context turns loop-freedom into a reusable proof boundary**. Once that boundary is in place, the rest of the fabric stack stops being a monolith.

---

## 2. The 1-Bit Safety Kernel (in Safe Haskell + GADTs)

Why did [Part 10](10-adaptive-wcmp.md)’s router-local adaptive WCMP work asynchronously across 32 switches with zero inter-router signaling and zero micro-loops, and why did [Part 11](11-rocev2-on-expanders.md) run TCP, MPTCP, and Go-Back-N RoCEv2 simultaneously on the exact same router daemon?

Because the **forwarding invariant** is completely decoupled from both **hop-1 weights** and **host path selection**. In the spirit of *Build Systems à la Carte*—where the code in the paper should actually compile, be total, and enforce its invariants rather than merely asserting them in comments—we split the architecture into a tiny `-XSafe` trusted kernel ([`haskell/SprayPoint/Kernel.hs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Kernel.hs)) and untrusted `-XSafe` combinators ([`haskell/SprayPoint/Alacarte.hs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Alacarte.hs)), compiled and tested under `ghc -O2 -Wall -Werror`:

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

Then in [`SprayPoint.Alacarte`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Alacarte.hs) (also compiled under `{-# LANGUAGE Safe #-}`, so `unsafeCoerce` and hidden constructors are banned), every policy axis composes over that sealed boundary:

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

Look closely at what the GHC module boundary and GADT actually enforce—and how literally they map to our Rust, Lean 4, Linux, VPP, and eBPF codebase:

1. **The 1-bit transition is enforced at the type level, and loop-freedom is sealed in `SprayPoint.Kernel`:**
   Because `Routed !Port !(Packet 'Transit)` can *only* wrap `'Transit`, no edit to `stepPacket` or downstream code can transition a fabric-transit packet back into `'Ingress` (`Spray`). And because `VerifiedDAG` is unexported under `-XSafe`, the *only* way to obtain a `PointingDAG` is to pass `verifyPointingDAG` (our reverse-Kahn all-choices sink peeler from [Part 1](01-spraypoint-from-scratch.md), mirrored in [`crates/spraypoint-core/src/routing.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/crates/spraypoint-core/src/routing.rs) and machine-checked in Lean 4 in [`lean/SpraypointProofs/ContextSafety.lean`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/lean/SpraypointProofs/ContextSafety.lean): `no_forwarding_cycle`, `spray_only_at_head`, `spray_trace_hops_le_succ_rank`)—or to reweight/prune an existing `PointingDAG` to a non-empty subset of its already-verified nexthops via `refinePointingWeights`. Once verified, `dagRank` strictly decreases on every transit hop, bounding total packet lifetime by `1 + rank` with zero partial `Map.!` lookups.
2. **`SprayPolicy` is statically incapable of breaking `PointingDAG`:**
   Because `SprayPolicy` lives in an `-XSafe` client module and only receives `PointingDAG` read-only (`dagRank`, `dagAction`), router `r0` can run $\gamma_0 = 2$, router `r5` can run $\gamma_5 = 7$, and router `r11` can run $\gamma_{11} = 16$ at the exact same nanosecond (`buildRouterFIBs` in [`Alacarte.hs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/haskell/SprayPoint/Alacarte.hs)) with **zero coordination and zero transient micro-loops** ([Part 10](10-adaptive-wcmp.md)). Better yet, keying `spray_dedup` on each destination’s structural `(interface, hop_excess)` signature makes every `SPRAY_TABLE` `NHA_GROUP` ID invariant across $\gamma \in [2, 16]$, so live adaptation compiles down to **pure atomic RCU `PutGroup` (`NLM_F_REPLACE`) writes**—`0` route edits and `0` group deletes.
3. **`HostScheduler` and `Transport` communicate with routers through one 16-bit integer + 2 ECN bits:**
   Hosts attach [`nix/flowlet/flowlet.bpf.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/flowlet.bpf.c) at `tc clsact`, varying outer UDP source port (`dport = 4799`) or RoCEv2 `grh.flow_label` while propagating RFC 6040 ECN bits (`CE` / `AccECN` / `BTH.BECN`). Switches never inspect TCP, MPTCP, or IBTA BTH headers.
4. **`Backend` is a pure interpreter of `ForwardingState`:**
   The simulator (`spraypoint-sim`), Linux netlink (`spraypoint-linux`), and patched FD.io VPP/DPDK (`spraypoint-vpp`) execute the exact same canonical `ForwardingState` IR with live read-back reconciliation and zero shadow FIBs ([Part 2](02-same-fib-real-packets.md)).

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

*(Note: On a **healthy** 2-tier Clos, physical leaf-to-spine tiers instantiate the same 2-phase `Spray -> Point` split with every spine tied at $\Delta = 0$, so a second routing table looks redundant. Once a Clos or Fat-Tree is **damaged**, however, no single 0-bit destination FIB—neither ECMP, Google WCMP, nor OSPF/COYOTE—can bounce a valley detour `Leaf A -> Spine S -> Leaf B` while `Leaf B` still routes up through `Spine S` without creating a `B <-> S` loop. The 1-bit `'Ingress -> 'Transit` boundary makes even damaged-Clos valley bounces loop-free, as we will test in [Part 15](15-dag-zoo-and-wcmp-valleys.md).)*

---

## 3. The "À la Carte" Menu: Five Orthogonal Axes Over a Fixed Graph $G$

Throughout Parts 1–12, we quietly held **Axis 0 (`DagBuilder`)** fixed to AWS’s `(p, h, l)` `WaypointRings` (falling back to plain `SPF-ECMP` on Clos where `WaypointRings` rejects `0/1`) and explored Axes 1–4. Even with Axis 0 frozen, the messy zoo of datacenter routing/transport stacks we tested collapses into coordinates in a single product table.

First, notice that **Axis 1 (`SprayPolicy`) forms a continuous spectrum** parameterized by hop-excess decay $\gamma$ (using `NormalizedHopDecay` class mass $M_\Delta = B \cdot \gamma^{-\Delta} / c_\Delta$, [Part 10](10-adaptive-wcmp.md)):

- **$\gamma = 1$ (unweighted):** Maximum path diversity, uniform spray across all $d$ fabric ports (the original AWS RNG paper’s regime), paying a ~50–70% hop-work tax on diffuse workloads.
- **Static $\gamma \in (1, \infty)$ (`nd2..nd16`):** Traces the static hop-tax vs. elephant-breakout Pareto frontier.
- **Router-local $\gamma_r(t) \in [2, 16]$ (`spraypoint_ad`):** Uses each router’s own ingress flow-conservation transit ratio $\rho_r = U_{\text{rx,other}} / \max(I_{\text{host}}, 0.55)$ to tighten toward shortest paths under diffuse load and open $+1$-hop detours under localized hotspots.
- **$\gamma \to \infty$ (with sub-quantum pruning):** Collapses hop-1 weight entirely onto $\Delta = 0$ shortest-path neighbors, **recovering `SPF-ECMP` as a boundary point of the same policy axis**.

Put all four axes together—keeping **Input Topology $G$** honestly in its own column on the left—and every major regime we studied falls out as a row:

| Input Graph $G$ | Axis 1: `SprayPolicy` | Axis 2: `HostScheduler` | Axis 3: `Transport` | Resulting Fabric Regime & Empirical Behavior |
| :--- | :--- | :--- | :--- | :--- |
| **Healthy Leaf-Spine (Clos)** | Degenerate ($\Delta = 0$ valley-free ECMP) | `static-1` / multi-QP | TCP / RoCEv2 | **Classic Clos ECMP:** uniform 2-hop symmetry; beats expanders on `Ring-AllReduce` (`2,198` vs. `2,728 ms` on 64 cables, [Part 12](12-same-budget-zero-spines.md)), but spends half its cable ends on zero-host spines. |
| **Large Expander** ($n \sim 1000, d \sim 64$) | Unweighted ($\gamma = 1$) | High flow count / per-packet | OOO-tolerant NIC / UEC | **AWS RNG Hyperscale Regime:** asymptotic edge-disjoint path diversity ([Part 1](01-spraypoint-from-scratch.md)), relying on NIC hardware to absorb differential hop delay. |
| **Flat Expander** (`16–128` switches) | `NormalizedHopDecay` (`nd4–nd8`) | `flowcut-ecn-only` (`gap = 0`) | TCP (`CUBIC` / `DCTCP` / `BBR`) | **"Ordered Chaos" on Linux FIBs:** erases `61%–86%` of hop tax, beats `SPF-ECMP` outright on `regular/32/8` permutations (`357.4` vs. `354.0 Mbps` DCTCP), keeps 64 KB mouse `p99` within `1.1–1.9 ms` of SPF ([Parts 8–10](10-adaptive-wcmp.md)). |
| **Flat Expander** (`16–32` switches) | `AdaptiveHopDecay` (`spraypoint_ad`) | `mptcp-8-ecn-25ms` (elephants) + `flowcut-ecn-only` (mice/perm) | Mixed TCP + MPTCP | **Pareto-Breaking Adaptive TCP Fabric:** beats *every* static $\gamma$ and `SPF-ECMP` (`+22%–41%`) across live 3-phase `Hotspot -> Diffuse -> Hotspot` shifts, while spatially separating hotspot routers from mouse routers ([Part 10](10-adaptive-wcmp.md)). |
| **Flat Expander** (`8–32` switches) | `AdaptiveHopDecay` (`spraypoint_ad`) | `roce-4qp-static` (bulk) / `roce-{4,8}qp-escape` (collectives & mixed) | Strict Go-Back-N RoCEv2 (`rdma_rxe`) | **Spine-Free Software RoCEv2 (Zero Reassembly):** `2.3×–4.0×` elephant breakouts over Mesh `SPF-ECMP`, `#1` 16-switch permutation goodput (`356.3` vs. `346.9 Mbps` SPF), `#1` mixed goodput + `166.5 ms` mouse `p99` ([Parts 11–12](11-rocev2-on-expanders.md)). |
| **Flat Expander** (unmodified!) | **Same `spraypoint_ad` daemon** | Per-application choice | **TCP + MPTCP + RoCEv2 simultaneously** | **Unified Lossy-ECN Fabric:** one router FIB and one shallow `1 ms` `fq_codel` ECN AQM govern all three transports simultaneously with zero PFC silos and zero L4 switch inspection ([Part 11](11-rocev2-on-expanders.md)). |

That last row is the real payoff of the factoring. You do not deploy one switch firmware for TCP storage, another for MPTCP, and a lossless PFC silo for RDMA. The switches speak one tiny, loop-free WCMP contract; each workload picks its own row on the host side.

---

## 4. Four Interface Contracts We Learned the Hard Way

In *Build Systems à la Carte*, combining an arbitrary scheduler with an arbitrary rebuilder only works when each component respects its contract. The same turned out to be true here. Looking back across Parts 2–11, almost every surprise and negative result we hit was a **composition contract violation** at one of the four boundaries.

### Contract 1: `DagBuilder` admissibility & the flat-optimum variance trap (Parts 3–6)
The 1-bit kernel only requires *some* `PointingDAG` passing `verifyPointingDAG`, and well-chosen group weights inside it—neither of which comes for free when `DagBuilder` is AWS’s `WaypointRings` or weights come from a flat expected-load LP:

- **Connectedness is not enough for AWS’s `WaypointRings` ([Part 3](03-every-eight-node-graph.md)):** Running `nauty` over all **12,112** non-isomorphic connected graphs ($n = 2 \dots 8$) rejected **297,134** `WaypointRings` constructions even under the relaxed `bounded-small-v1` policy (and `0/1` on 2-tier Clos). Raising $p$ wasn't even pointwise monotonic (rescuing 125 panel cases while breaking 5 that worked at $p=1$ because `WP1` swallowed the Inner Ring). Two 8-node witnesses with identical exact edge expansion (`0.5`) and conductance (`0.25`) went `256/256` vs. `60/256` across seeds, leading to a 91.8%-precise local obstruction filter with zero false negatives across 21,852 rejections. *(Notice the crucial separation in `SprayPoint.Kernel`: those rejections came from `WaypointRings` failing to construct a candidate DAG, not from `verifyPointingDAG` requiring waypoint rings!)*
- **Good path sets still lose to bad weights and finite-flow variance ([Parts 4–5](05-the-flat-optimum-trap.md)):** Factoring realized peak load via dual-certified LPs as

  $$\frac{R}{P} = \underbrace{\left(\frac{A}{P}\right)}_{\text{path set}} \times \underbrace{\left(\frac{E}{A}\right)}_{\text{weights}} \times \underbrace{\left(\frac{R}{E}\right)}_{\text{realization}}$$

  showed SprayPoint’s `Pointing` DAG matched the unrestricted physical graph optimum ($A/P = 1.000$) in 7/8 cases, yet uniform weights doubled expected load ($E/A = 2.022$). Even installing exact LP/QP weights ran into the **$q(1-q)$ Bernoulli variance wall**: flat split probabilities near $1/2$ maximize discrete elephant collision variance, leaving $(R-E)/P$ stuck near `0.5` across four convex optimizers until iterated risk-set coarsening pushed probabilities back toward $\{0, 1\}$.
- **Regression accuracy $\neq$ decision quality ([Part 6](06-when-lower-error-lies.md)):** Cutting out-of-sample log-ratio error by `14%` collapsed win/loss routing accuracy on bridged bottlenecks (`bridge32`) from `100%` to `33.3%`, and cutting full-CDF Wasserstein distance by `41%` bought zero p95 pinball-loss improvement across 245,760 crossed draws. That failure is a big reason we gave up on global traffic-matrix predictors and moved to router-local online feedback in Part 10.

### Contract 2: Radix invariance, the static Pareto wall, & observability blindness (Parts 9–10)
Treating `SPRAY_TABLE` weights as an independent axis only worked once we fixed three subtle coupling traps:

- **Per-port weights drift silently with switch radix $d$:** Unnormalized `16 : 4 : 1` hop decay looks gentle at $d = 4$ (`64%` shortest-path share), but by $d = 32$ ten $+1$-hop and twenty-one $+2$-hop detours swamp the single shortest link (`79.2%` detour share!). Dividing class mass by hop-class multiplicity $c_\Delta$ (`NormalizedHopDecay`, $B = 252$) restored approximate radix invariance and lifted 32-switch $d = 8$ goodput by up to `+10.7%` ([Part 10](10-adaptive-wcmp.md)).
- **Static $\gamma$ hits a hard Pareto wall:** High static decay (`nd16`) kills diffuse hop tax (`341–361 Mbps`) but starves single-socket MPTCP elephant breakouts by `45%–55%`; low static decay (`nd2`) unlocks elephants but gives back `35–45 Mbps` on permutations and `+22–31 ms` on 64 KB mouse `p99`.
- **Egress sensors blind themselves and oscillate:** A router inspecting only its own egress utilization cannot tell `skewed-permutation` at $\gamma = 16$ from an isolated elephant hotspot—and the instant it drops $\gamma \to 2$, its own detour spillover lights up its other egress ports and snaps $\gamma$ right back to `16`. Switching to the **ingress flow-conservation ratio** $\rho_r = U_{\text{rx,other}} / \max(I_{\text{host}}, 0.55) \approx f \cdot \bar{L}$ canceled link speed $C$, flow rate $g$, and radix $d$, eliminating self-feedback oscillation completely.

### Contract 3: Host reordering contracts & shallow-queue ECN (Parts 8, 11)
Decoupling the host scheduler from the router FIB does **not** mean any host mode pairs cleanly with any transport:

- **Queue depth vs. hop skew (*Rondo* in action):** A standing `960 ms` `netem` bufferbloat collapsed CUBIC flowlets from `240 -> 87 Mbps` because transient queueing variance swamped SprayPoint’s persistent `2–3 ms` hop skew. Bounding queues and switching `fq_codel` to instantaneous `1 ms` ECN marking (`ce_threshold = 1000 us`) cut DCTCP retransmits `3×–16×` and turned `flowcut-ecn-only` into the clean winner on permutations ([Part 8](08-ordered-chaos-at-home.md)).
- **Blind idle-gap timers are churn factories:** Disabling the `5 ms` idle-gap timer (`gap_ns = 0`) eliminated `4,400–5,800` unnecessary TCP switches and `5,000–12,000` unnecessary RoCEv2 switches per run, jumping single-QP RoCEv2 goodput `+43%–53%` on elephants and cutting between-seed SD `7×` ([Parts 8, 11](11-rocev2-on-expanders.md)).
- **Never confuse *SprayPoint* with *per-packet spraying*:** Against strict in-order IBTA `rdma_rxe`, mutating `udp.sport` per packet (`MODE_PER_PACKET`) collapsed throughput by **`91%–99%`** (`1.0–7.5 Mbps`) and stalled `Ring-AllReduce` to `0.0–0.6 Mbps`. And even within safe host modes, **matching concurrency to flow size matters**: `4–8` MPTCP subflows deliver `1.6×–3.0×` on elephants but bloat 64 KB RPC mouse `p99` by `2.5×–4.5×` ([Part 9](09-killing-the-hop-tax.md)), while `roce-4qp-static` beats `roce-4qp-escape` by `14%–17%` on continuous bulk writes because `2–4 ms` PSN drain pauses briefly idle QPs that already have sufficient static path diversity ([Part 11](11-rocev2-on-expanders.md)).

### Contract 4: Leaky operational substrates (Parts 2, 7, 9, 11)
Clean abstractions still run on real kernels, real NICs, and multi-day data pipelines. Across the series, the abstraction leaked in painfully memorable ways:

- **Control-plane transition micro-loops ([Part 2](02-same-fib-real-packets.md)):** While `SPRAY_TABLE` weight updates are loop-free asynchronously, **topology reconvergence** that edits `POINTING_TABLE` router-by-router across distributed IS-IS still exhibits transient micro-loops.
- **Linux `nexthop_is_good_nh()` ARP GC trap at 128 routers ([Part 9](09-killing-the-hop-tax.md)):** On a 128-router (`levels = 2`, 384-link) VM fabric, kernel neighbor GC pushed quiet `/31` peers into `NUD_INCOMPLETE`, causing Linux’s nexthop selector to silently skip valid SprayPoint members until we installed `nud permanent` entries.
- **Linux `7.3.7` protocol & qdisc surprises ([Part 11](11-rocev2-on-expanders.md)):** Upgrading to kernel `7.3.7` enabled RFC 9768 `AccECN` (turning `tcph->ece` from a sticky bit into a modulo-8 `ACE` counter that broke naive ECN triggers), exposed an inverted `tbf -> netem` qdisc reordering regression (`154 -> 60 Mbps`), and surfaced `rdma_rxe`’s split namespace registration (`rdma dev set ... netns`).
- **Provenance & execution bugs ([Part 7](07-changing-engines-in-mid-air.md)):** Even outside the kernel, hot-swapping an OpenCL iGPU / flat-CPU campaign mid-flight caught a lexicographic `"10" < "2"` JSON-digest ordering bug across 3,083 digests.

---

## 5. What Doesn't Factor Away: The Irreducible Physics of Wiring

This is the section that keeps the *"à la carte"* framing honest.

A clean routing combinator can unify `SPF-ECMP`, weighted SprayPoint, adaptive WCMP, TCP, MPTCP, and software RoCEv2—**but it cannot erase the physical graph $G$ underneath**. [Part 12](12-same-budget-zero-spines.md)’s 16-campaign (`832`-cell) same-cable Leaf-Spine vs. SprayPoint showdown isolated three distinct effects on `16` racks and `64` cables (`regular(16,8)` vs. `clos(16,4)`):

1. **Pure routing gain (inside the combinator):** On the exact same 64-cable flat mesh, `spraypoint_ad` lifted `4`-QP elephants **`+79%`** over `Mesh SPF-ECMP` (`113.1` vs. `63.3 Mbps`), bringing the flat mesh into parity with `clos(16,4)` (`108.2 Mbps`) and lifting mixed `64 KB` RPC goodput `+17%`.
2. **Pure topology gain (outside the combinator):** On synthetic `MoE-8` All-to-All bursts, **the flat mesh beat `clos(16,4)` under *either* routing policy** (`1,224 ms` Mesh ECMP and `1,249 ms` SprayPoint vs. `1,312 ms` Clos; and across all five same-cable tiers). Removing 4 zero-host spine switches and wiring those same 64 cables directly rack-to-rack doubles every rack’s fabric-facing links (`8` vs. `4`) and puts `53%` of rack pairs `1` hop apart—a physical advantage no routing algorithm on Clos can synthesize.
3. **Clos’s irreducible structural edge (also outside the combinator):** On `4`-QP `Ring-AllReduce`, `spraypoint_ad` cut `Mesh SPF-ECMP`’s barrier by `31%` (`3,942 -> 2,728 ms`), **yet `clos(16,4)` still finished first (`2,198 ms`)**. Even more tellingly, on the sparsest `16`-rack, `32`-cable tier (`regular(16,4)` vs. `clos(16,2)`), changing *only* the collective rank order to walk a verified `1`-hop physical cable cycle (`0→3→4→…→10→0`) cut fabric hop work in half and **closed `76%–89%` of the barrier gap**—yet `clos(16,2)` still held a **`7%–27%` lead** (`2,225–2,673 ms` vs. `2,464–2,954 ms`).

Why? Because on a flat expander, **racks are also transit switches**, and hop distances are inherently heterogeneous. No setting of $\gamma_r(t)$ can turn shared rack-transit ports into dedicated, zero-host, symmetric 2-hop spines.

Alongside topology physics, the 1-bit combinator itself has two sharp architectural ceilings:

- **At most one non-DAG hop (`Spray` only):** Because a packet transitions irreversibly from `'Ingress` (`Spray`) into `'Transit` (`Pointing`) after hop 1, it can take **at most one unconstrained valley/detour bounce** before monotonically descending `PointingDAG` (no arbitrary multi-bounce source routing without MPLS/SRv6 packet labels). Moreover, throughout Parts 1–12 we left `POINTING_TABLE` group weights uniform (`1 : 1`), leaving `refinePointingWeights` completely unused on multi-hop bottlenecks.
- **1-byte hardware weight quantization (`1..=252`):** Within Linux `NHA_GROUP`, clamping every retained detour member to $w_v \ge 1$ creates an $O(c_\Delta)$ detour floor once $\gamma^\Delta c_\Delta > B = 252$ ([Part 10](10-adaptive-wcmp.md)). That stays negligible across our tested $d \in \{4, 6, 8\}$ fabrics, but extending exact radix invariance to $d \ge 32$ at high $\gamma$ requires pruning sub-quantum detour classes (`prune_subquantum = true`) or hierarchical nexthop groups.

---

## 6. The Takeaway — and Three Open Cracks in the Parts 1–12 Synthesis

If you strip away twelve parts of plots, netlink dumps, and KVM logs, you are left with a remarkably compact engineering recipe:

1. **Choose your wiring $G$ for your hardware budget and traffic physics first.**
   - If you need uniform, wiring-blind symmetry for tightly synchronized `Ring-AllReduce` and can afford spine switches and $2\times$ cable ends per uplink, **Leaf-Spine** still earns its keep.
   - If you want zero-spine cable/box efficiency, `1`-hop rack adjacency, and higher rack-facing fabric fan-in for skewed shuffles, elephants, and `MoE`-like All-to-All bursts, **flat expanders** win decisively per cable and per switch—provided you don't run plain `SPF-ECMP` on them.
2. **Once $G$ is fixed, factor the fabric around the 1-bit `Spray -> Pointing` boundary:**
   - Certify `POINTING_TABLE` once per topology change (`verifyPointingDAG`), keep its structure immutable between link events, and drive `SPRAY_TABLE` with router-local adaptive decay (ingress flow-conservation $\rho_r$, atomic RCU `PutGroup` updates).
   - Run **one** shallow-queue RFC 6040 ECN fabric (`fq_codel`, no PFC silos) underneath every transport.
   - Let each host workload pick its reordering contract independently:
     - **Short RPC mice / single-socket TCP:** single-flow `flowcut-ecn-only` (`gap = 0`)—never multi-subflow MPTCP.
     - **Bulk single-socket TCP elephants:** `mptcp-8-ecn-25ms` (or `mptcp-4`).
     - **In-order RoCEv2 bulk transfers:** `roce-4qp-static` (permutations) or `roce-8qp-static` (elephants)—never host per-packet spraying.
     - **In-order RoCEv2 collectives & mixed mice/elephants:** `roce-{4,8}qp-escape` (`gap = 0`, `BTH.BECN` + `PSN`-drained cuts), plus physical-cycle rank ordering on sparse meshes.

### Three Open Cracks That Launch Parts 14–16

Writing down `SprayPoint.Kernel` and `SprayPoint.Alacarte` cleanly exposes **three places where Parts 1–12 stopped short of what the 1-bit abstraction actually permits**:

1. **Why is `DagBuilder` still welded to AWS’s `WaypointRings`?**
   `verifyPointingDAG` never mentions `(p, h, l)` waypoint rings—it accepts *any* destination-rooted sink DAG. If we swap `WaypointRings` for simpler, 100%-admissible sink DAGs (`ShortestPathDag`, `Slack1Dag`) behind the exact same 1-bit boundary, do the `297,134` small-graph rejections and the `0/1` Clos blind spot vanish—and where, if anywhere, do AWS’s waypoint rings actually earn their keep up to $n = 1{,}000$? ($\to$ **[Part 14: Swapping the DAG Underneath](14-swapping-the-dag-underneath.md)**)
2. **What happens on a *damaged* Clos or 3-tier Fat-Tree against Google WCMP?**
   Recovering ECMP on a *healthy* Clos is trivial because every uplink ties at $\Delta = 0$. On a damaged 3-tier Fat-Tree where surviving pod Aggs tie at $\Delta = 0$ with unequal surviving Core links, hop-only `NormalizedHopDecay` and uniform `1 : 1` `POINTING_TABLE` weights are completely blind to downstream capacity—while Google WCMP (Zhou et al., EuroSys 2014) reweights capacity but forbids valley paths. Can one tier-free policy (`CapacityHopDecay` + `refinePointingWeights`) unify Google WCMP with safe, single-bounce valley routing? ($\to$ **[Part 15: The Pointing-DAG Zoo, Loop-Free Valley Routing, and Generalizing Google WCMP](15-dag-zoo-and-wcmp-valleys.md)**)
3. **Can Part 5’s ad-hoc variance coarsening become a zero-hyperparameter variational optimizer?**
   Part 5 rescued elephants from the $q(1 - q)$ flat-optimum trap using an empirical Gaussian constant $k = 1.5$ and a 48-point threshold grid. Can we replace that heuristic with an exact, hyperparameter-free cumulant-generating-function Majorization-Minimization solver (`Chernoff-MM`) driven by two `O(1)` counters `(sum_d, sum_d2)`—and what new host/fabric contract appears when `0/1` corner pinning meets closed-loop elastic multi-QP RoCEv2? ($\to$ **[Part 16: Escaping Networking — `Chernoff-MM`, Two-Counter Sketches, and Oblivious Dispatch](16-chernoff-mm-oblivious-dispatch.md)**)

*(And beyond our Linux `6.18`/`7.3.7` NixOS KVM testbed itself—where links are `10–250 Mbit/s` software `netem` hops with `rdma_rxe`—remains the physical-hardware frontier: verifying `100 ms` `PutGroup`-only `switchdev`/SAI ASIC offload at 100G–400G line rates, and testing hardware DCQCN + ConnectX-7 / Ultra Ethernet out-of-order placement silicon.)*

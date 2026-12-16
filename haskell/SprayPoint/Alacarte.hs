{-# LANGUAGE Haskell2010 #-}
{-# LANGUAGE Safe #-}

-- | Untrusted "à la carte" routing & transport combinators (`-XSafe`).
--
-- Because `SprayPoint.Kernel` hides the `VerifiedDAG` and `UnsafePosWeight` constructors
-- and indexes packets by `Phase`, NO combinator in this module can forge an cyclic
-- `PointingDAG`, construct a zero `PosWeight`, or transition a `'Transit` packet back
-- into `'Ingress` (`Spray`).
module SprayPoint.Alacarte
  ( -- * Axis 0: Pluggable Pointing-DAG Constructors (Parts 14–15)
    DagBuilder
  , shortestPathDag
  , slack1Dag
  , capacityWeightPointing
    -- * Axis 1: Router-Local Asynchronous Hop-1 Spray Policies (Parts 9, 10, 15)
  , PortStats (..)
  , SprayPolicy
  , uniformSpray
  , capacityHopDecaySpray
  , adaptiveCapacitySpray
  , computeDagCapacities
    -- * Axis 2–4: Host Scheduler, Transport, Backend, and Composed Fabric
  , Feedback (..)
  , HostScheduler
  , Transport (..)
  , Backend (..)
  , Fabric (..)
  , buildRouterFIBs
  ) where

import Data.Bits (shiftR, xor, (.&.))
import Data.List (sortBy)
import Data.List.NonEmpty (NonEmpty ((:|)))
import qualified Data.List.NonEmpty as NE
import Data.Map.Strict (Map)
import qualified Data.Map.Strict as Map
import Data.Ord (comparing)
import qualified Data.Set as Set
import Data.Word (Word64, Word8)

import SprayPoint.Kernel

-- | Axis 0: Any destination-rooted DAG constructor must pass `verifyPointingDAG`.
type DagBuilder = Graph -> Router -> Maybe PointingDAG

bfsDistances :: Graph -> Router -> Map Router Word
bfsDistances g dst
  | not (Set.member dst (graphRouters g)) = Map.empty
  | otherwise = bfs (Map.singleton dst 0) [dst]
  where
    bfs dist [] = dist
    bfs dist (u : q) =
      let du   = Map.findWithDefault 0 u dist
          nbrs = [ nhNeighbor nh
                 | (nh, _) <- activeNeighbors g u
                 , not (Map.member (nhNeighbor nh) dist)
                 ]
          dist' = foldl (\m v -> Map.insert v (du + 1) m) dist nbrs
      in bfs dist' (q ++ nbrs)

-- | Exact BFS `ShortestPathDag` (`dist(v, dst) + 1 == dist(u, dst)`): 100% admissible on
-- every connected graph, including 2-tier Clos and 3-tier Fat-Trees.
shortestPathDag :: DagBuilder
shortestPathDag g dst =
  let dist = bfsDistances g dst
      one  = clampWeight 1
      mkGroup u du =
        let parents = [ (nh, one)
                      | (nh, _) <- sortBy (comparing fst) (activeNeighbors g u)
                      , Map.lookup (nhNeighbor nh) dist == Just (du - 1)
                      ]
        in NE.nonEmpty parents
      cands = Map.mapMaybeWithKey
                (\u du -> if u == dst then Nothing else mkGroup u du)
                dist
  in verifyPointingDAG g dst cands

splitMix64 :: Word64 -> Word64
splitMix64 x0 =
  let x1 = (x0 + 0x9e3779b97f4a7c15)
      x2 = (x1 `xor` (x1 `shiftR` 30)) * 0xbf58476d1ce4e5b9
      x3 = (x2 `xor` (x2 `shiftR` 27)) * 0x94d049bb133111eb
  in x3 `xor` (x3 `shiftR` 31)

-- | Shell-anchor `Slack1Dag` (Part 14): anchors in `D_k` (`k >= 2`) point strictly to
-- `D_{k-1}`; non-anchors point to `D_{k-1}` plus neighboring anchors in `D_k`.
slack1Dag :: Word64 -> DagBuilder
slack1Dag seed g dst =
  let dist = bfsDistances g dst
      one  = clampWeight 1
      isAnchor u =
        (splitMix64 (seed + fromIntegral dst * 1315423911 + fromIntegral u) .&. 1) == 0
      mkGroup u du =
        let parents =
              [ (nh, one)
              | (nh, _) <- sortBy (comparing fst) (activeNeighbors g u)
              , let v = nhNeighbor nh
              , Map.lookup v dist == Just (du - 1)
                  || (du >= 2 && not (isAnchor u) && Map.lookup v dist == Just du && isAnchor v)
              ]
        in NE.nonEmpty parents
      cands = Map.mapMaybeWithKey
                (\u du -> if u == dst then Nothing else mkGroup u du)
                dist
  in verifyPointingDAG g dst cands

-- | Bottom-up effective pointing-DAG capacity `C_t(u)` (Part 15 §4):
-- `C_t(dst) = inf`, `C_t(u) = sum_{(u->v) in DAG} min(cap(u,v), C_t(v))`.
computeDagCapacities :: Graph -> PointingDAG -> Map Router Word64
computeDagCapacities g dag =
  let dst     = dagDest dag
      routers = Set.toList (graphRouters g)
      ordered = sortBy (comparing (\u -> Map.findWithDefault maxBound u rankMap)) routers
      rankMap = Map.fromList
                  [ (u, r)
                  | u <- routers
                  , Just r <- [dagRank dag u]
                  ]
      capLookup u nh =
        case [cap | (nh', cap) <- activeNeighbors g u, nh' == nh] of
          (c : _) -> c
          []      -> 1
      step caps u
        | u == dst = Map.insert dst (maxBound `div` 4) caps
        | otherwise = case dagAction dag u of
            Forward grp ->
              let s = sum [ min (capLookup u nh) (Map.findWithDefault 0 (nhNeighbor nh) caps)
                          | (nh, _) <- NE.toList grp
                          ]
              in Map.insert u (max 1 s) caps
            _ -> caps
  in foldl step Map.empty ordered

-- | Capacity-weight `PointingDAG` groups via `refinePointingWeights` (preserves `PointingDAG`
-- acyclicity certificate without re-running reverse-Kahn!).
capacityWeightPointing :: Graph -> PointingDAG -> Maybe PointingDAG
capacityWeightPointing g dag =
  let dagCap = computeDagCapacities g dag
      reweight _ grp =
        let raw  = [Map.findWithDefault 1 (nhNeighbor nh) dagCap | (nh, _) <- NE.toList grp]
            minC = minimum raw
            maxC = max 1 (maximum raw)
        in if minC == maxC
             then NE.map (\(nh, _) -> (nh, clampWeight 1)) grp
             else NE.fromList
                    [ (nh, clampWeight ((c * 252 + (maxC `div` 2)) `div` maxC))
                    | ((nh, _), c) <- zip (NE.toList grp) raw
                    ]
  in refinePointingWeights reweight dag

-- | Router-local telemetry (`AF_NETLINK` `IFLA_STATS64` dimensionless utilizations).
data PortStats = PortStats
  { hostRxUtil  :: !Double
  , otherRxLoad :: !Double
  , peakTxUtil  :: !Double
  } deriving (Eq, Show)

-- | Axis 1: Router-local hop-1 `Spray` policy. Receives `PointingDAG` READ-ONLY, so
-- asynchronous per-router `SprayPolicy` updates can never violate loop-freedom.
type SprayPolicy = Graph -> Router -> PortStats -> PointingDAG -> Maybe Group

uniformSpray :: SprayPolicy
uniformSpray g u _ dag
  | u == dagDest dag = Nothing
  | otherwise =
      let one  = clampWeight 1
          hops = [ (nh, one)
                 | (nh, _) <- sortBy (comparing fst) (activeNeighbors g u)
                 , dagRank dag (nhNeighbor nh) /= Nothing
                 ]
      in NE.nonEmpty hops

-- | Tier-free `CapacityHopDecay` (Part 15 §4 & Part 16 Theorem 1):
-- recovers exact Google WCMP integer weights when `decay^2 > 2 * 252 * |P_0|` and `prune = True`,
-- and opens loop-free single-bounce valley paths at finite `decay`.
capacityHopDecaySpray :: Word8 -> Bool -> SprayPolicy
capacityHopDecaySpray decay prune g u _ dag
  | u == dagDest dag = Nothing
  | otherwise =
      let dagCap = computeDagCapacities g dag
          cands  = [ (nh, r + 1, Map.findWithDefault 1 (nhNeighbor nh) dagCap)
                   | (nh, _) <- sortBy (comparing fst) (activeNeighbors g u)
                   , Just r <- [dagRank dag (nhNeighbor nh)]
                   ]
      in case cands of
           [] -> Nothing
           ((nh0, _, _) : _) ->
             let minH = minimum [h | (_, h, _) <- cands]
                 withEx = [ (nh, min 8 (fromIntegral (h - minH) :: Int), toInteger cap)
                          | (nh, h, cap) <- cands
                          ]
                 classSum = foldl
                   (\m (_, c, cap) -> Map.insertWith (+) c cap m)
                   Map.empty
                   withEx
                 dInt = toInteger (max 1 decay)
                 denOf c = (dInt ^ c) * max 1 (Map.findWithDefault 1 c classSum)
                 (bestNum, bestDen) = foldl
                   (\(bn, bd) (_, c, cap) ->
                     let den = denOf c
                     in if bn == 0 || cap * bd > bn * den then (cap, den) else (bn, bd))
                   (0 :: Integer, 1 :: Integer)
                   withEx
                 quantize (nh, c, cap) =
                   let den  = denOf c
                       qDen = max 1 (bestNum * den)
                       raw  = (252 * cap * bestDen + (qDen `div` 2)) `div` qDen
                   in if prune && c > 0 && raw == 0
                        then Nothing
                        else Just (nh, clampWeight (fromIntegral (max 1 (min 252 raw))))
                 kept = [entry | item <- withEx, Just entry <- [quantize item]]
             in case NE.nonEmpty kept of
                  Just grp -> Just grp
                  Nothing  -> Just ((nh0, clampWeight 1) :| [])

-- | Ingress flow-conservation adaptive decay (Part 10): chooses local `gamma_r` from `[2..16]`
-- with zero inter-router coordination.
adaptiveCapacitySpray :: SprayPolicy
adaptiveCapacitySpray g u stats dag =
  let rho    = otherRxLoad stats / max 0.55 (hostRxUtil stats)
      gammaR :: Word8
      gammaR
        | peakTxUtil stats > 0.80 && rho < 0.60 = 2
        | rho > 1.35                            = 16
        | otherwise                             = 8
  in capacityHopDecaySpray gammaR False g u stats dag

-- | Assemble per-router FIBs for destination `dst`, allowing each router `r` to run its own
-- local `PortStats` and `SprayPolicy` asynchronously over one verified `PointingDAG`.
buildRouterFIBs
  :: Graph
  -> PointingDAG
  -> Map Router (SprayPolicy, PortStats)
  -> Map Router RouterFIB
buildRouterFIBs g dag perRouter =
  Map.fromList
    [ (u, RouterFIB mSpray dag)
    | u <- Set.toList (graphRouters g)
    , let mSpray = case Map.lookup u perRouter of
            Just (pol, st) -> pol g u st dag
            Nothing        -> uniformSpray g u (PortStats 0 0 0) dag
    ]

-- | Axis 2–4: Host entropy scheduler, L4 transport, and FIB interpreter backend.
data Feedback = EcnCe | AccEcnDelta !Word8 | BthBecn | DrainedAck
  deriving (Eq, Show)

type HostScheduler s = s -> Feedback -> (s, FlowHash)

data Transport = TcpCubic | TcpDctcp | TcpBbr | Mptcp !Word8 | RoceV2GoBackN
  deriving (Eq, Show)

data Backend = Sim | LinuxNetlink | VppDpdk
  deriving (Eq, Show)

data Fabric s = Fabric
  { fabricTopology      :: !Graph
  , fabricDagBuilder    :: !DagBuilder
  , fabricSprayPolicy   :: !SprayPolicy
  , fabricHostScheduler :: !(HostScheduler s)
  , fabricTransport     :: !Transport
  , fabricBackend       :: !Backend
  }

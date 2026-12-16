{-# LANGUAGE DataKinds #-}
{-# LANGUAGE GADTs #-}
{-# LANGUAGE Haskell2010 #-}
{-# LANGUAGE KindSignatures #-}
{-# LANGUAGE RankNTypes #-}
{-# LANGUAGE Safe #-}

-- | Trusted 1-bit `Spray -> Pointing` safety kernel (`{-# LANGUAGE Safe #-}`).
--
-- Enforces three invariants at compile time via GHC's module export boundary and GADTs:
--   1. `PosWeight` is opaque in `[1..252]`, making `pickWeighted` 100% total.
--   2. `Phase` (`'Ingress` vs. `'Transit`) is a GADT index on `Packet`: `stepPacket`
--      only ever emits `Packet 'Transit`, so `Pointing -> Spray` (or `Spray -> Spray`)
--      is a compile-time type error.
--   3. `PointingDAG` is opaque and constructible ONLY via the reverse-Kahn verifier
--      `verifyPointingDAG` (or support-shrinking `refinePointingWeights`), guaranteeing
--      strictly decreasing `dagRank` across all multipath choices and total termination.
module SprayPoint.Kernel
  ( Router
  , Port
  , FlowHash
  , Nexthop (..)
  , Link (..)
  , Graph (..)
  , activeNeighbors
  , PosWeight
  , unPosWeight
  , mkPosWeight
  , clampWeight
  , Group
  , pickWeighted
  , Phase (..)
  , Packet (..)
  , Action (..)
  , PointingDAG
  , dagDest
  , dagRank
  , dagAction
  , verifyPointingDAG
  , refinePointingWeights
  , planHitlessWaves
  , RouterFIB (..)
  , StepOutcome (..)
  , stepPacket
  , TraceResult (..)
  , tracePacket
  ) where

import Data.List.NonEmpty (NonEmpty ((:|)))
import qualified Data.List.NonEmpty as NE
import Data.Map.Strict (Map)
import qualified Data.Map.Strict as Map
import Data.Set (Set)
import qualified Data.Set as Set
import Data.Word (Word32, Word64, Word8)

type Router   = Word32
type Port     = Word32
type FlowHash = Word64

data Nexthop = Nexthop
  { nhPort     :: !Port
  , nhNeighbor :: !Router
  } deriving (Eq, Ord, Show)

data Link = Link
  { linkA        :: !(Router, Port)
  , linkB        :: !(Router, Port)
  , linkCapacity :: !Word64
  , linkUp       :: !Bool
  } deriving (Eq, Show)

data Graph = Graph
  { graphRouters :: !(Set Router)
  , graphLinks   :: ![Link]
  } deriving (Eq, Show)

-- | All active `(Nexthop, capacity)` incidences out of router `u` in `g`.
activeNeighbors :: Graph -> Router -> [(Nexthop, Word64)]
activeNeighbors g u
  | not (Set.member u (graphRouters g)) = []
  | otherwise = foldr collect [] (graphLinks g)
  where
    collect lnk acc
      | not (linkUp lnk) = acc
      | fst (linkA lnk) == u && Set.member (fst (linkB lnk)) (graphRouters g) =
          (Nexthop (snd (linkA lnk)) (fst (linkB lnk)), max 1 (linkCapacity lnk)) : acc
      | fst (linkB lnk) == u && Set.member (fst (linkA lnk)) (graphRouters g) =
          (Nexthop (snd (linkB lnk)) (fst (linkA lnk)), max 1 (linkCapacity lnk)) : acc
      | otherwise = acc

-- | Opaque positive hardware WCMP weight (`1..=252`), matching Linux `NHA_GROUP`.
newtype PosWeight = UnsafePosWeight { unPosWeight :: Word8 }
  deriving (Eq, Ord, Show)

mkPosWeight :: Word8 -> Maybe PosWeight
mkPosWeight w
  | w >= 1 && w <= 252 = Just (UnsafePosWeight w)
  | otherwise          = Nothing

clampWeight :: Word64 -> PosWeight
clampWeight w = UnsafePosWeight (fromIntegral (max 1 (min 252 w)))

type Group = NonEmpty (Nexthop, PosWeight)

-- | Total weighted multipath selection (`sum weights >= 1` holds by `NonEmpty` + `PosWeight`).
pickWeighted :: Group -> FlowHash -> Nexthop
pickWeighted grp@((firstHop, _) :| _) h =
  let entries = NE.toList grp
      totalW  = sum [fromIntegral (unPosWeight w) :: Word64 | (_, w) <- entries]
      target  = h `mod` totalW
  in walk target entries
  where
    walk _   []             = firstHop
    walk remW ((nh, w) : rest) =
      let w64 = fromIntegral (unPosWeight w)
      in if remW < w64 then nh else walk (remW - w64) rest

-- | Type-level 1-bit forwarding context (`'Ingress` = Spray, `'Transit` = Pointing).
data Phase = Ingress | Transit

data Packet (p :: Phase) where
  AtIngress :: !Router -> !FlowHash -> Packet 'Ingress
  InTransit :: !Router -> !FlowHash -> Packet 'Transit

data Action
  = Deliver
  | Forward !Group
  | Unreachable
  deriving (Eq, Show)

-- | Opaque destination-rooted sink DAG certified by reverse-Kahn sink elimination.
-- Every branch `(Nexthop _ v, _)` at `u` satisfies `dagRank v < dagRank u`.
data PointingDAG = VerifiedDAG
  { dagDest   :: !Router
  , dagGroups :: !(Map Router Group)
  , dagRanks  :: !(Map Router Word)
  } deriving (Eq, Show)

dagRank :: PointingDAG -> Router -> Maybe Word
dagRank dag r = Map.lookup r (dagRanks dag)

dagAction :: PointingDAG -> Router -> Action
dagAction dag r
  | r == dagDest dag = Deliver
  | otherwise        = maybe Unreachable Forward (Map.lookup r (dagGroups dag))

-- | Reverse-Kahn verifier: checks physical link validity in `g` and peels sinks from `dst`
-- across ALL multipath branches simultaneously (zero flow sampling).
verifyPointingDAG :: Graph -> Router -> Map Router Group -> Maybe PointingDAG
verifyPointingDAG g dst candGroups
  | not (Set.member dst (graphRouters g)) = Nothing
  | Map.member dst candGroups             = Nothing
  | not allEdgesValid                     = Nothing
  | otherwise =
      let ranks = peel (Map.singleton dst 0)
      in if Map.size ranks == 1 + Map.size candGroups
           then Just (VerifiedDAG dst candGroups ranks)
           else Nothing
  where
    validSet u = Set.fromList (map fst (activeNeighbors g u))
    allEdgesValid = all
      (\(u, grp) ->
          Set.member u (graphRouters g)
            && all (\(nh, _) -> Set.member nh (validSet u)) (NE.toList grp))
      (Map.toList candGroups)

    peel settled =
      let ready = Map.foldlWithKey'
            (\acc u grp ->
              if Map.member u settled
                then acc
                else case traverse (\(nh, _) -> Map.lookup (nhNeighbor nh) settled) (NE.toList grp) of
                  Just childRanks -> Map.insert u (1 + foldl max 0 childRanks) acc
                  Nothing         -> acc)
            Map.empty
            candGroups
      in if Map.null ready
           then settled
           else peel (Map.union settled ready)

-- | Support-shrinking weight refinement (`ChernoffReweight` contract):
-- reweights/prunes any pointing group to a non-empty subset of its ALREADY-VERIFIED
-- nexthops, preserving `dagRanks` (`rank v < rank u`) and loop-freedom by construction.
refinePointingWeights
  :: (Router -> Group -> Group)
  -> PointingDAG
  -> Maybe PointingDAG
refinePointingWeights f dag = do
  newGroups <- Map.traverseWithKey refineOne (dagGroups dag)
  pure dag { dagGroups = newGroups }
  where
    refineOne u oldGrp =
      let allowed = Set.fromList (map fst (NE.toList oldGrp))
          newGrp  = f u oldGrp
      in if all (\(nh, _) -> Set.member nh allowed) (NE.toList newGrp)
           then Just newGrp
           else Nothing

-- | Hitless `oFIB` reverse-Kahn wave scheduler between two verified `PointingDAG`s
-- for the same destination on active graph `g`:
-- peels `newDag` in ascending `dagRank newDag` waves `k = 1 .. maxRank` and certifies
-- EVERY intermediate mixed `PointingDAG` through `verifyPointingDAG`.
planHitlessWaves :: Graph -> PointingDAG -> PointingDAG -> Maybe [PointingDAG]
planHitlessWaves g oldDag newDag
  | dagDest oldDag /= dagDest newDag = Nothing
  | otherwise =
      let dst = dagDest newDag
          maxR = Map.foldl' max 0 (dagRanks newDag)
          waveSet k = Map.keysSet (Map.filter (<= k) (dagRanks newDag))
          mixAt k =
            let uSet    = waveSet k
                fromNew = Map.restrictKeys (dagGroups newDag) uSet
                fromOld = Map.withoutKeys (dagGroups oldDag) uSet
            in Map.union fromNew fromOld
      in if maxR == 0
           then Just [newDag]
           else traverse (verifyPointingDAG g dst . mixAt) [1 .. maxR]

-- | Per-router FIB for one destination: local hop-1 `sprayGroup` + shared verified `PointingDAG`.
data RouterFIB = RouterFIB
  { sprayGroup  :: !(Maybe Group) -- Table 10000: mutable locally per router without coordination
  , pointingDAG :: !PointingDAG   -- Table 10001: immutable between topology events
  } deriving (Eq, Show)

-- | Notice `Routed` ONLY carries `Packet 'Transit`: re-entering `'Ingress` (`Spray`) is unrepresentable.
data StepOutcome
  = Delivered !Router
  | Dropped   !Router
  | Routed    !Port !(Packet 'Transit)

mixHash :: FlowHash -> Router -> FlowHash
mixHash h r = (h * 0x9e3779b97f4a7c15) + fromIntegral r + 0xbf58476d1ce4e5b9

-- | Total single-hop transition over the 1-bit boundary.
stepPacket :: forall (p :: Phase). RouterFIB -> Packet p -> StepOutcome
stepPacket fib (AtIngress r h)
  | r == dagDest (pointingDAG fib) = Delivered r
  | otherwise = case sprayGroup fib of
      Nothing  -> Dropped r
      Just grp ->
        let nh = pickWeighted grp (mixHash h r)
        in Routed (nhPort nh) (InTransit (nhNeighbor nh) h)
stepPacket fib (InTransit r h) =
  case dagAction (pointingDAG fib) r of
    Deliver     -> Delivered r
    Unreachable -> Dropped r
    Forward grp ->
      let nh = pickWeighted grp (mixHash h r)
      in Routed (nhPort nh) (InTransit (nhNeighbor nh) h)

data TraceResult
  = TraceDelivered ![Router]
  | TraceDropped   ![Router]
  deriving (Eq, Show)

-- | Total end-to-end packet evaluator across a potentially heterogeneous per-router FIB map
-- (where each router may run its own asynchronous `sprayGroup` over a shared `PointingDAG`).
-- Fuel is bounded structurally by `dagRank` (zero unbounded recursion).
tracePacket :: Map Router RouterFIB -> PointingDAG -> Packet 'Ingress -> TraceResult
tracePacket fibs sharedDag pkt0@(AtIngress r0 _) =
  case Map.lookup r0 fibs of
    Nothing   -> TraceDropped [r0]
    Just fib0 -> case stepPacket fib0 pkt0 of
      Delivered dst           -> TraceDelivered [dst]
      Dropped   u             -> TraceDropped [u]
      Routed _ next@(InTransit r1 _) ->
        case dagRank sharedDag r1 of
          Nothing   -> TraceDropped [r0, r1]
          Just fuel -> go fuel [r0] next
  where
    go :: Word -> [Router] -> Packet 'Transit -> TraceResult
    go fuel acc pkt@(InTransit r _) =
      let path = acc ++ [r]
          fib  = RouterFIB Nothing sharedDag
      in case stepPacket fib pkt of
           Delivered _ -> TraceDelivered path
           Dropped   _ -> TraceDropped path
           Routed _ next ->
             if fuel == 0
               then TraceDropped path
               else go (fuel - 1) path next

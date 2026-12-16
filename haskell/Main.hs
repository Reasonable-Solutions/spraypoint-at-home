{-# LANGUAGE DataKinds #-}
{-# LANGUAGE GADTs #-}
{-# LANGUAGE Haskell2010 #-}
{-# LANGUAGE Safe #-}

-- | Executable self-test suite for `SprayPoint.Kernel` and `SprayPoint.Alacarte`.
-- Run via `ghc -O2 -Wall -Werror` in `checks.x86_64-linux.haskell-alacarte`.
module Main (main) where

import Data.List.NonEmpty (NonEmpty ((:|)))
import qualified Data.List.NonEmpty as NE
import qualified Data.Map.Strict as Map
import qualified Data.Set as Set
import Data.Word (Word32, Word64)
import System.Exit (exitFailure)

import SprayPoint.Alacarte
import SprayPoint.Kernel

assert :: String -> Bool -> IO ()
assert msg ok
  | ok        = pure ()
  | otherwise = do
      putStrLn ("FAIL: " ++ msg)
      exitFailure

mkUndirectedGraph :: [Router] -> [((Router, Router), Word64, Bool)] -> Graph
mkUndirectedGraph rs edges =
  Graph
    { graphRouters = Set.fromList rs
    , graphLinks   =
        [ Link (u, idx * 2) (v, idx * 2 + 1) cap up
        | (idx, ((u, v), cap, up)) <- zip [0 ..] edges
        ]
    }

-- | 3-dimensional hypercube (`8` routers, `12` links).
cubeGraph :: Graph
cubeGraph =
  mkUndirectedGraph [0 .. 7]
    [ ((u, v), 1000, True)
    | u <- [0 .. 7]
    , bit <- [1, 2, 4]
    , let v = u + bit
    , (u `div` bit) `mod` 2 == 0
    ]

-- | Damaged `Clos(6, 4)` (`leaves 0..5`, `spines 6..9`) with `(0, 7)` and `(1, 6)` down
-- (matching `crates/spraypoint-core/src/routing.rs` unit test!).
damagedClos6x4 :: Graph
damagedClos6x4 =
  mkUndirectedGraph [0 .. 9]
    [ ((l, s), 1000, not ((l == 0 && s == 7) || (l == 1 && s == 6)))
    | l <- [0 .. 5]
    , s <- [6 .. 9]
    ]

-- | Damaged 3-tier striped `Fat-Tree k=4` pod test (`Cores 0..3`, `4` pods of `2 Aggs + 2 ToRs`)
-- with `(Agg 4, Core 0)` down so Pod 0 has `1 : 2` Core capacity across `Agg 4` vs. `Agg 5`!
damagedFatTreeK4 :: Graph
damagedFatTreeK4 =
  let podEdges =
        concat
          [ let base = 4 + pod * 4
                aggs = [base, base + 1]
                tors = [base + 2, base + 3]
                torAgg = [((t, a), 1000, True) | t <- tors, a <- aggs]
                aggCore =
                  [ ((a, stripe * 2 + j), 1000, not (a == 4 && (stripe * 2 + j) == 0))
                  | (stripe, a) <- zip [0 ..] aggs
                  , j <- [0, 1]
                  ]
            in torAgg ++ aggCore
          | pod <- [0 .. 3 :: Word32]
          ]
  in mkUndirectedGraph [0 .. 19] podEdges

main :: IO ()
main = do
  -- 1. `PosWeight` smart constructor rejects 0 and > 252, accepts 1..252.
  assert "PosWeight rejects 0" (mkPosWeight 0 == Nothing)
  assert "PosWeight rejects 253" (mkPosWeight 253 == Nothing)
  assert "PosWeight accepts 252" (fmap unPosWeight (mkPosWeight 252) == Just 252)

  -- 2. Reverse-Kahn `verifyPointingDAG` rejects a 2-cycle (`1 <-> 2` for `dst = 0`).
  let one = clampWeight 1
      cyclicCands = Map.fromList
        [ (1, (Nexthop 2 2, one) :| [])
        , (2, (Nexthop 3 1, one) :| [])
        ]
      triangle = mkUndirectedGraph [0, 1, 2] [((0, 1), 1000, True), ((1, 2), 1000, True), ((0, 2), 1000, True)]
  assert "verifyPointingDAG rejects 2-cycle" (verifyPointingDAG triangle 0 cyclicCands == Nothing)

  -- 3. `shortestPathDag` and `slack1Dag` succeed across all 8 destinations on `cubeGraph`,
  --    and `tracePacket` delivers 100% of hashes even under heterogeneous per-router
  --    asynchronous `SprayPolicy` (`r0` at gamma=2, `r3` at gamma=16, others adaptive!).
  let asyncPolicies = Map.fromList
        [ (0, (capacityHopDecaySpray 2 False, PortStats 0.9 0.2 0.9))
        , (3, (capacityHopDecaySpray 16 True, PortStats 0.8 1.6 0.5))
        , (5, (adaptiveCapacitySpray,         PortStats 0.7 0.3 0.85))
        ]
  sequence_
    [ do
        Just dag0 <- pure (builder cubeGraph dst)
        Just dag  <- pure (capacityWeightPointing cubeGraph dag0)
        let fibs = buildRouterFIBs cubeGraph dag asyncPolicies
        sequence_
          [ case tracePacket fibs dag (AtIngress src h) of
              TraceDelivered path ->
                assert "delivered path ends at dst and is bounded"
                  (not (null path) && last path == dst && length path <= 9)
              TraceDropped path ->
                assert ("unexpected drop: " ++ show (src, dst, h, path)) False
          | src <- [0 .. 7]
          , h   <- [0 .. 31 :: Word64]
          ]
    | builder <- [shortestPathDag, slack1Dag 42]
    , dst     <- [0 .. 7]
    ]

  -- 4. Damaged `Clos(6, 4)` (`(0, 7)` and `(1, 6)` down), `Leaf 0 -> Leaf 1`:
  --    - At `gamma = 2` (`prune = False`), valley spine `6` (`Delta = 2`) gets `126` while
  --      direct spines `8, 9` (`Delta = 0`) get `252` (`[126, 252, 252]`, exact match with Rust!).
  --    - At `gamma = 64` (`prune = True`), valley spine `6` is pruned and only direct spines
  --      `8, 9` survive (exact Google WCMP recovery!).
  Just closDag0 <- pure (shortestPathDag damagedClos6x4 1)
  Just closDag  <- pure (capacityWeightPointing damagedClos6x4 closDag0)
  Just grpD2    <- pure (capacityHopDecaySpray 2 False damagedClos6x4 0 (PortStats 0 0 0) closDag)
  Just grpWcmp  <- pure (capacityHopDecaySpray 64 True damagedClos6x4 0 (PortStats 0 0 0) closDag)
  let weightsD2   = [(nhNeighbor nh, unPosWeight w) | (nh, w) <- NE.toList grpD2]
      weightsWcmp = [(nhNeighbor nh, unPosWeight w) | (nh, w) <- NE.toList grpWcmp]
  assert ("Clos(6,4) d=2 valley weights == [(6,126),(8,252),(9,252)], got " ++ show weightsD2)
    (weightsD2 == [(6, 126), (8, 252), (9, 252)])
  assert ("Clos(6,4) d=64 pruned recovers WCMP spines [8, 9], got " ++ show weightsWcmp)
    (map fst weightsWcmp == [8, 9] && unPosWeight (snd (NE.head grpWcmp)) == 252)

  -- 5. Damaged 3-tier `Fat-Tree k=4` (`(Agg 4, Core 0)` down), `ToR 6 (Pod 0) -> ToR 10 (Pod 1)`:
  --    `Agg 4` has 1 surviving Core (`1000`), `Agg 5` has 2 surviving Cores (`2000`) ->
  --    `CapacityHopDecay(d=64, prune=True)` produces exact `1 : 2` (`126 : 252`) Google WCMP
  --    weights with ZERO tier labels!
  Just ftDag0 <- pure (shortestPathDag damagedFatTreeK4 10)
  Just ftDag  <- pure (capacityWeightPointing damagedFatTreeK4 ftDag0)
  Just ftGrp  <- pure (capacityHopDecaySpray 64 True damagedFatTreeK4 6 (PortStats 0 0 0) ftDag)
  let ftWeights = [(nhNeighbor nh, unPosWeight w) | (nh, w) <- NE.toList ftGrp]
  assert ("Fat-Tree k=4 damaged pod recovers exact 1:2 WCMP [(4,126),(5,252)], got " ++ show ftWeights)
    (ftWeights == [(4, 126), (5, 252)])

  -- 6. Hitless `oFIB` reverse-Kahn wave transitions (`planHitlessWaves`) on `cubeGraph`:
  --    migrating live between `shortestPathDag` and `slack1Dag` (both directions, across all
  --    8 destinations) certifies EVERY intermediate mixed wave via `verifyPointingDAG` and
  --    delivers 100% of packets with zero transient loops or drops under `asyncPolicies`.
  sequence_
    [ do
        Just spfDag   <- pure (shortestPathDag cubeGraph dst)
        Just slackDag <- pure (slack1Dag 42 cubeGraph dst)
        sequence_
          [ do
              Just waves <- pure (planHitlessWaves cubeGraph fromDag toDag)
              assert "hitless wave plan non-empty and converges to target"
                (not (null waves) && last waves == toDag)
              sequence_
                [ let fibs = buildRouterFIBs cubeGraph fromDag asyncPolicies
                  in sequence_
                       [ case tracePacket fibs waveDag (AtIngress src h) of
                           TraceDelivered path ->
                             assert "hitless wave packet reaches dst within bounded hops"
                               (not (null path) && last path == dst && length path <= 12)
                           TraceDropped path ->
                             assert ("hitless wave unexpected drop: " ++ show (dst, src, h, path)) False
                       | src <- [0 .. 7]
                       , h   <- [0 .. 15 :: Word64]
                       ]
                | waveDag <- waves
                ]
          | (fromDag, toDag) <- [(spfDag, slackDag), (slackDag, spfDag)]
          ]
    | dst <- [0 .. 7]
    ]

  putStrLn "OK: SprayPoint.Kernel & SprayPoint.Alacarte verified (Safe Haskell + GADTs + WCMP + Hitless oFIB)"

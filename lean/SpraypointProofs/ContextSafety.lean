module

public import Mathlib.Tactic

public section

/-!
# 1-Bit `Spray -> Pointing` Context Safety Boundary

Mechanization of the 1-bit forwarding proof boundary from Part 13
(*Loop-Free Multipath à la Carte*):

* Packets enter on host ports in `Context.spray` and may traverse **any** active physical link
  `adj u v` on hop 1—including uphill or valley detours (`rank v > rank u`)—transitioning
  unconditionally to `Context.pointing`.
* Packets arriving on fabric ports in `Context.pointing` follow a destination-rooted subgraph
  `point u v` certified by a reverse-Kahn topological rank `HasSinkRank point rank`
  (`point u v → rank v < rank u`).
* **Theorems:**
  1. `no_forwarding_cycle`: No non-empty forwarding walk can ever revisit its start state,
     across all nondeterministic `Spray` and `Pointing` multipath choices simultaneously.
  2. `spray_only_at_head`: `Context.spray` never reappears after hop 0 (at most one valley bounce).
  3. `pointing_chain_length_le_rank`: Every trace from `(v, .pointing)` terminates in at most
     `rank v` steps, bounding total packet lifetime by `rank v + 1` hops after any hop-1 spray.
-/

namespace SpraypointProofs

/-- The 1-bit forwarding context (`spray` on host ingress, `pointing` on fabric transit). -/
inductive Context where
  | spray
  | pointing
  deriving DecidableEq, Repr

/-- Single-hop forwarding relation over `(router, context)` states. -/
inductive ValidStep {V : Type*} (adj point : V → V → Prop) :
    V × Context → V × Context → Prop where
  | spray_hop {u v : V} : adj u v → ValidStep adj point (u, .spray) (v, .pointing)
  | point_hop {u v : V} : point u v → ValidStep adj point (u, .pointing) (v, .pointing)

/-- Non-empty transitive closure (1 or more forwarding hops). -/
inductive PlusWalk {S : Type*} (R : S → S → Prop) : S → S → Prop where
  | single {a b : S} : R a b → PlusWalk R a b
  | step {a b c : S} : R a b → PlusWalk R b c → PlusWalk R a c

/-- Reverse-Kahn topological rank witness for a destination-rooted pointing DAG. -/
def HasSinkRank {V : Type*} (point : V → V → Prop) (rank : V → ℕ) : Prop :=
  ∀ u v, point u v → rank v < rank u

theorem validStep_targets_pointing {V : Type*} {adj point : V → V → Prop}
    {s₁ s₂ : V × Context} (h : ValidStep adj point s₁ s₂) :
    s₂.2 = .pointing := by
  cases h <;> rfl

theorem plusWalk_targets_pointing {V : Type*} {adj point : V → V → Prop}
    {s₁ s₂ : V × Context} (hw : PlusWalk (ValidStep adj point) s₁ s₂) :
    s₂.2 = .pointing := by
  induction hw with
  | single h => exact validStep_targets_pointing h
  | step _ _ ih => exact ih

theorem pointing_plusWalk_rank_lt {V : Type*} {adj point : V → V → Prop} {rank : V → ℕ}
    (hrank : HasSinkRank point rank) {s₁ s₂ : V × Context}
    (hw : PlusWalk (ValidStep adj point) s₁ s₂) (hctx : s₁.2 = .pointing) :
    rank s₂.1 < rank s₁.1 := by
  induction hw with
  | single h =>
      cases h with
      | spray_hop _ => cases hctx
      | point_hop hp => exact hrank _ _ hp
  | step h _ ih =>
      cases h with
      | spray_hop _ => cases hctx
      | point_hop hp =>
          have hstep : rank _ < rank _ := hrank _ _ hp
          have hrest := ih rfl
          exact Nat.lt_trans hrest hstep

/-- **1-Bit Loop-Freedom Theorem:** If `point` admits a reverse-Kahn rank `rank`, no non-empty
forwarding walk can ever form a cycle—regardless of cycles or uphill detours in `adj`. -/
theorem no_forwarding_cycle {V : Type*} {adj point : V → V → Prop} {rank : V → ℕ}
    (hrank : HasSinkRank point rank) (s : V × Context) :
    ¬ PlusWalk (ValidStep adj point) s s := by
  intro hw
  have hctx : s.2 = .pointing := plusWalk_targets_pointing hw
  have hlt : rank s.1 < rank s.1 := pointing_plusWalk_rank_lt hrank hw hctx
  exact Nat.lt_irrefl (rank s.1) hlt

/-- Explicit state-sequence forwarding trace (`[s₀, s₁, ..., sₖ]`). -/
inductive ValidTrace {V : Type*} (adj point : V → V → Prop) :
    List (V × Context) → Prop where
  | nil : ValidTrace adj point []
  | singleton (s : V × Context) : ValidTrace adj point [s]
  | cons {s₁ s₂ : V × Context} {rest : List (V × Context)} :
      ValidStep adj point s₁ s₂ →
      ValidTrace adj point (s₂ :: rest) →
      ValidTrace adj point (s₁ :: s₂ :: rest)

/-- **At-Most-One-Bounce Theorem:** Along any valid forwarding trace `s₀ :: tail`,
every state in `tail` is locked in `Context.pointing` (`Context.spray` never re-enters). -/
theorem spray_only_at_head {V : Type*} {adj point : V → V → Prop}
    {s₀ : V × Context} {tail : List (V × Context)}
    (ht : ValidTrace adj point (s₀ :: tail)) :
    ∀ s ∈ tail, s.2 = .pointing := by
  induction tail generalizing s₀ with
  | nil =>
      intro s hs
      cases hs
  | cons s₁ rest ih =>
      cases ht with
      | cons hstep hrest =>
          intro s hs
          simp only [List.mem_cons] at hs
          rcases hs with rfl | hmem
          · exact validStep_targets_pointing hstep
          · exact ih hrest s hmem

/-- Hop-count upper bound in `Context.pointing`: a trace starting at `(u, .pointing)`
can take at most `rank u` transitions. -/
theorem pointing_trace_hops_le_rank {V : Type*} {adj point : V → V → Prop} {rank : V → ℕ}
    (hrank : HasSinkRank point rank) :
    ∀ (u : V) (tail : List (V × Context)),
      ValidTrace adj point ((u, .pointing) :: tail) → tail.length ≤ rank u
  | _, [], _ => Nat.zero_le _
  | u, _ :: rest, ht => by
      cases ht with
      | cons hstep hrest =>
          cases hstep with
          | @point_hop _ v hp =>
              have hlt : rank v < rank u := hrank u v hp
              have hrec : rest.length ≤ rank v :=
                pointing_trace_hops_le_rank hrank v rest hrest
              simp only [List.length_cons]
              omega

/-- Total hop bound from `Context.spray`: hop 1 transitions `(s, .spray) -> (v, .pointing)`
and at most `rank v` pointing hops follow (`total hops ≤ rank v + 1`). -/
theorem spray_trace_hops_le_succ_rank {V : Type*} {adj point : V → V → Prop} {rank : V → ℕ}
    (hrank : HasSinkRank point rank) {s : V} {s₁ : V × Context} {rest : List (V × Context)}
    (ht : ValidTrace adj point ((s, .spray) :: s₁ :: rest)) :
    (s₁ :: rest).length ≤ rank s₁.1 + 1 := by
  cases ht with
  | cons hstep hrest =>
      cases hstep with
      | @spray_hop _ v _ =>
          have hbound := pointing_trace_hops_le_rank hrank v rest hrest
          simp only [List.length_cons]
          omega

/-!
## Reverse-Kahn Staged `POINTING_TABLE` Transitions (`oFIB` Wave Safety)

During an asynchronous FIB transition from `pointOld` (possibly after physical link/router
failures `alive : V → V → Prop`) to a newly verified `pointNew` with reverse-Kahn rank
`rankNew : V → ℕ`:

* Routers `u` satisfying `U u` have installed `pointNew`; routers `¬ U u` still run
  `DamagedRel alive pointOld`.
* Whenever `U` is **downward-closed** in `pointNew` (`∀ u v, U u → pointNew u v → U v`)
  and bounded in new rank (`∀ u, U u → rankNew u ≤ B`)—which holds at every reverse-Kahn
  rank wave `RankWave rankNew k u := rankNew u ≤ k` and at every router-by-router prefix
  ordered by non-decreasing `rankNew`—the combined natural-number Lyapunov potential
  `mixedRank U B rankOld rankNew u := if U u then rankNew u else (B + 1) + rankOld u`
  is a strict `HasSinkRank` witness on `MixedPoint U (DamagedRel alive pointOld) pointNew`.
* Consequently, **every** intermediate wave state is loop-free across **all** multipath
  choices and under **arbitrary** hop-1 `SPRAY_TABLE` state `adj` (old, new, or mixed), with
  zero packet-header version bits.
-/

/-- Surviving pointing edges after physical link/router failures `alive`. -/
def DamagedRel {V : Type*} (alive point : V → V → Prop) (u v : V) : Prop :=
  point u v ∧ alive u v

/-- Deleting failed physical links from any ranked pointing DAG preserves `HasSinkRank`. -/
theorem damagedRel_hasSinkRank {V : Type*} {alive point : V → V → Prop} {rank : V → ℕ}
    (hrank : HasSinkRank point rank) :
    HasSinkRank (DamagedRel alive point) rank := by
  intro u v h
  exact hrank u v h.1

/-- Mixed transit forwarding table when subset `U` has updated to `pointNew` and `¬ U`
still runs `pointOld`. -/
def MixedPoint {V : Type*} (U : V → Prop) [DecidablePred U]
    (pointOld pointNew : V → V → Prop) (u v : V) : Prop :=
  if U u then pointNew u v else pointOld u v

/-- A set of updated routers `U` is downward-closed in `pointNew` if every `pointNew`
nexthop of an updated router is already updated. -/
def DownwardClosed {V : Type*} (U : V → Prop) (pointNew : V → V → Prop) : Prop :=
  ∀ u v, U u → pointNew u v → U v

/-- Reverse-Kahn wave `k`: all routers whose new reverse-Kahn rank is at most `k`. -/
def RankWave {V : Type*} (rankNew : V → ℕ) (k : ℕ) (u : V) : Prop :=
  rankNew u ≤ k

instance {V : Type*} (rankNew : V → ℕ) (k : ℕ) : DecidablePred (RankWave rankNew k) :=
  fun u => inferInstanceAs (Decidable (rankNew u ≤ k))

/-- Every reverse-Kahn rank wave `RankWave rankNew k` is downward-closed in `pointNew`. -/
theorem rankWave_downwardClosed {V : Type*} {pointNew : V → V → Prop} {rankNew : V → ℕ}
    (hrankNew : HasSinkRank pointNew rankNew) (k : ℕ) :
    DownwardClosed (RankWave rankNew k) pointNew := by
  intro u v hu hp
  have hlt : rankNew v < rankNew u := hrankNew u v hp
  exact Nat.le_of_lt (Nat.lt_of_lt_of_le hlt hu)

/-- Lexicographic Lyapunov potential encoded in `ℕ`: updated routers `u ∈ U` take
`0 .. B` via `rankNew u`; un-updated routers `u ∉ U` sit strictly above `B` at
`(B + 1) + rankOld u`. -/
def mixedRank {V : Type*} (U : V → Prop) [DecidablePred U] (B : ℕ)
    (rankOld rankNew : V → ℕ) (u : V) : ℕ :=
  if U u then rankNew u else (B + 1) + rankOld u

/-- **Lexicographic Lyapunov Theorem for Staged `POINTING_TABLE` Updates:**
Any downward-closed updated router set `U` bounded by `rankNew u ≤ B` preserves a global
strictly decreasing sink rank `HasSinkRank` across the mixed old/new pointing relation. -/
theorem mixedPoint_hasSinkRank {V : Type*} {U : V → Prop} [DecidablePred U]
    {pointOld pointNew : V → V → Prop} {rankOld rankNew : V → ℕ} {B : ℕ}
    (hrankOld : HasSinkRank pointOld rankOld)
    (hrankNew : HasSinkRank pointNew rankNew)
    (hclosed : DownwardClosed U pointNew)
    (hbound : ∀ u, U u → rankNew u ≤ B) :
    HasSinkRank (MixedPoint U pointOld pointNew) (mixedRank U B rankOld rankNew) := by
  intro u v hstep
  dsimp only [MixedPoint, mixedRank] at hstep ⊢
  by_cases hu : U u
  · rw [if_pos hu] at hstep ⊢
    have hv : U v := hclosed u v hu hstep
    rw [if_pos hv]
    exact hrankNew u v hstep
  · rw [if_neg hu] at hstep ⊢
    by_cases hv : U v
    · rw [if_pos hv]
      have hle : rankNew v ≤ B := hbound v hv
      omega
    · rw [if_neg hv]
      have hlt : rankOld v < rankOld u := hrankOld u v hstep
      omega

/-- **Zero-Transient-Loop Wave Theorem:** At every reverse-Kahn wave `k : ℕ`, under arbitrary
link failures `alive` and arbitrary hop-1 `SPRAY_TABLE` relation `adj` (old, new, or mixed),
no forwarding walk can ever form a transient cycle. -/
theorem no_transient_cycle_during_reverse_kahn_wave {V : Type*}
    {adj alive pointOld pointNew : V → V → Prop} {rankOld rankNew : V → ℕ}
    (hrankOld : HasSinkRank pointOld rankOld)
    (hrankNew : HasSinkRank pointNew rankNew)
    (k : ℕ) (s : V × Context) :
    ¬ PlusWalk
        (ValidStep adj (MixedPoint (RankWave rankNew k) (DamagedRel alive pointOld) pointNew))
        s s := by
  have hMix :
      HasSinkRank
        (MixedPoint (RankWave rankNew k) (DamagedRel alive pointOld) pointNew)
        (mixedRank (RankWave rankNew k) k rankOld rankNew) :=
    mixedPoint_hasSinkRank
      (damagedRel_hasSinkRank hrankOld)
      hrankNew
      (rankWave_downwardClosed hrankNew k)
      (fun _ hu => hu)
  exact no_forwarding_cycle hMix s

/-- **Transient Wave Hop Bound:** During reverse-Kahn wave `k`, every trace from `(s, .spray)`
terminates in at most `mixedRank ... s₁.1 + 1 ≤ (k + 1) + rankOld s₁.1 + 1` hops. -/
theorem transient_wave_spray_hops_bounded {V : Type*}
    {adj alive pointOld pointNew : V → V → Prop} {rankOld rankNew : V → ℕ}
    (hrankOld : HasSinkRank pointOld rankOld)
    (hrankNew : HasSinkRank pointNew rankNew)
    (k : ℕ) {s : V} {s₁ : V × Context} {rest : List (V × Context)}
    (ht : ValidTrace adj
      (MixedPoint (RankWave rankNew k) (DamagedRel alive pointOld) pointNew)
      ((s, .spray) :: s₁ :: rest)) :
    (s₁ :: rest).length ≤
      mixedRank (RankWave rankNew k) k rankOld rankNew s₁.1 + 1 := by
  have hMix :
      HasSinkRank
        (MixedPoint (RankWave rankNew k) (DamagedRel alive pointOld) pointNew)
        (mixedRank (RankWave rankNew k) k rankOld rankNew) :=
    mixedPoint_hasSinkRank
      (damagedRel_hasSinkRank hrankOld)
      hrankNew
      (rankWave_downwardClosed hrankNew k)
      (fun _ hu => hu)
  exact spray_trace_hops_le_succ_rank hMix ht

/-- **Hitless Planned Drain & Live DAG Swap Theorem:** When all edges of `pointOld` and
`pointNew` remain physically live (e.g., `DrainRankDag` maintenance drains, link restorations,
or live `WaypointRings → Slack1Dag` migrations), every downward-closed intermediate state `U`
is simultaneously cycle-free and blackhole-free (every non-destination router has a valid
strictly rank-decreasing transit step to `dst`). -/
theorem hitless_drain_or_swap_zero_blackhole_and_loop_free {V : Type*}
    {U : V → Prop} [DecidablePred U]
    {adj pointOld pointNew : V → V → Prop} {rankOld rankNew : V → ℕ}
    {dst : V} {B : ℕ}
    (hrankOld : HasSinkRank pointOld rankOld)
    (hrankNew : HasSinkRank pointNew rankNew)
    (hclosed : DownwardClosed U pointNew)
    (hbound : ∀ u, U u → rankNew u ≤ B)
    (hOldLive : ∀ u, u ≠ dst → ∃ v, pointOld u v)
    (hNewLive : ∀ u, u ≠ dst → ∃ v, pointNew u v) :
    (∀ s : V × Context, ¬ PlusWalk (ValidStep adj (MixedPoint U pointOld pointNew)) s s) ∧
    (∀ u : V, u ≠ dst →
      ∃ v : V, ValidStep adj (MixedPoint U pointOld pointNew) (u, .pointing) (v, .pointing)) := by
  have hMix := mixedPoint_hasSinkRank hrankOld hrankNew hclosed hbound
  refine ⟨fun s => no_forwarding_cycle hMix s, ?_⟩
  intro u hne
  by_cases hu : U u
  · rcases hNewLive u hne with ⟨v, hp⟩
    refine ⟨v, ValidStep.point_hop ?_⟩
    dsimp only [MixedPoint]
    rw [if_pos hu]
    exact hp
  · rcases hOldLive u hne with ⟨v, hp⟩
    refine ⟨v, ValidStep.point_hop ?_⟩
    dsimp only [MixedPoint]
    rw [if_neg hu]
    exact hp

end SpraypointProofs

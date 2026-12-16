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

end SpraypointProofs

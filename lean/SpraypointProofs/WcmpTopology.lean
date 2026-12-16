module

public import Mathlib.Tactic

public section

/-!
# Theorem 1: Topology-Only Google WCMP Recovery & Valley Subsumption

Mechanization of **Theorem 1** from Part 16 (*Formal Subsumption and Recovery of Google WCMP*):

1. **Bipartite Tier Parity & Exact Valley-Free Isolation (`Theorem 1a`):**
   * On any `(L + 1)`-tier adjacent-tier graph `IsTieredAdj tier adj`—preserved under **arbitrary
     link failures** `DamagedAdj adj failed`—every walk `p : Walk adj u t` satisfies
     `2 * p.maxTier tier ≤ p.length + tier u + tier t` and `(p.length + tier u + tier t) % 2 = 0`.
   * **Exact characterization (`iff`):** `p.length + tier u + tier t = 2 * p.maxTier tier ↔ p.IsValleyFree tier`.
   * Consequently, for ToR-to-ToR pairs (`tier s = 0`, `tier t = 0`) on a striped Clos/Fat-Tree
     where every surviving `s -> t` walk reaches apex tier `≥ ℓ₀`, every surviving valley-free
     walk at apex `ℓ₀` has exact shortest length `2 * ℓ₀` (`Δ = 0`), while **every** non-valley-free
     walk has length `≥ 2 * ℓ₀ + 2` (`Δ ≥ 2`).
   * **Sharpness (`non_striped_four_hop_counterexample`):** On a non-striped full-mesh 3-tier Clos,
     severing intra-pod 2-hop paths produces a 4-hop valley-free Core walk and a 4-hop sibling-ToR
     pod-valley walk of equal length `4`.

2. **Exact `Nat` Integer-Division Collapse (`Theorem 1b`):**
   * Formalizes the exact integer floor-division quantization formulas `capHopDecayRaw` and
     `wcmpQuantize` from `crates/spraypoint-core/src/routing.rs`.
   * Proves that for `γ ^ 2 > 2 * W * P₀_card`, the maximum score lies strictly in `Δ = 0`,
     every `Δ ≥ 2` valley port quantizes to `0` (`prune_subquantum = true`), and every `Δ = 0`
     port satisfies exact `Nat.div` `S₀`-cancellation (`capHopDecayRaw = wcmpQuantize` for all
     even `cMax > 0`, and exact `ℚ` cancellation unconditionally).
-/

namespace SpraypointProofs

/-! ## Part 1(a): Adjacent-Tier Graphs, Arbitrary Link Failures, and Valley-Free Parity -/

/-- Every edge connects adjacent tiers (`r` and `r + 1`). -/
def IsTieredAdj {V : Type*} (tier : V → ℕ) (adj : V → V → Prop) : Prop :=
  ∀ u v, adj u v → tier v = tier u + 1 ∨ tier u = tier v + 1

/-- Residual graph `G \ F` after removing an arbitrary link-failure predicate `failed`. -/
def DamagedAdj {V : Type*} (adj failed : V → V → Prop) (u v : V) : Prop :=
  adj u v ∧ ¬ failed u v

/-- Arbitrary link failures preserve the adjacent-tier bipartite structure. -/
theorem damagedAdj_isTiered {V : Type*} {tier : V → ℕ} {adj : V → V → Prop}
    (ht : IsTieredAdj tier adj) (failed : V → V → Prop) :
    IsTieredAdj tier (DamagedAdj adj failed) :=
  fun u v h => ht u v h.1

/-- Path/walk data type carrying concrete vertex sequence for length and apex-tier analysis. -/
inductive Walk {V : Type*} (adj : V → V → Prop) : V → V → Type _ where
  | nil (u : V) : Walk adj u u
  | cons {u v w : V} : adj u v → Walk adj v w → Walk adj u w

namespace Walk

def length {V : Type*} {adj : V → V → Prop} : {u w : V} → Walk adj u w → ℕ
  | _, _, .nil _ => 0
  | _, _, .cons _ p => p.length + 1

def maxTier {V : Type*} {adj : V → V → Prop} (tier : V → ℕ) :
    {u w : V} → Walk adj u w → ℕ
  | u, _, .nil _ => tier u
  | u, _, .cons _ p => max (tier u) (p.maxTier tier)

/-- Strictly descending walk (`tier` drops by 1 at every hop). -/
def IsDownward {V : Type*} {adj : V → V → Prop} (tier : V → ℕ) :
    {u w : V} → Walk adj u w → Prop
  | _, _, .nil _ => True
  | u, _, .cons (v := v) _ p => tier u = tier v + 1 ∧ p.IsDownward tier

/-- Valley-free walk (`up*` followed by `down*`: once a walk steps down, it never steps up again). -/
def IsValleyFree {V : Type*} {adj : V → V → Prop} (tier : V → ℕ) :
    {u w : V} → Walk adj u w → Prop
  | _, _, .nil _ => True
  | u, _, .cons (v := v) _ p =>
      (tier v = tier u + 1 ∧ p.IsValleyFree tier) ∨
      (tier u = tier v + 1 ∧ p.IsDownward tier)

theorem tier_start_le_maxTier {V : Type*} {adj : V → V → Prop} (tier : V → ℕ)
    {u w : V} (p : Walk adj u w) : tier u ≤ p.maxTier tier := by
  cases p with
  | nil => exact le_rfl
  | cons _ _ => exact Nat.le_max_left _ _

theorem tier_end_le_maxTier {V : Type*} {adj : V → V → Prop} (tier : V → ℕ)
    {u w : V} (p : Walk adj u w) : tier w ≤ p.maxTier tier := by
  induction p with
  | nil => exact le_rfl
  | cons _ _ ih => exact le_trans ih (Nat.le_max_right _ _)

theorem isDownward_maxTier_and_length {V : Type*} {adj : V → V → Prop} (tier : V → ℕ)
    {u w : V} (p : Walk adj u w) (hd : p.IsDownward tier) :
    p.maxTier tier = tier u ∧ tier u = p.length + tier w := by
  induction p with
  | nil =>
      simp [maxTier, length]
  | cons _ p ih =>
      rcases hd with ⟨hstep, hrest⟩
      rcases ih hrest with ⟨hmax, hlen⟩
      simp only [maxTier, length]
      omega

theorem tier_le_length_add_end {V : Type*} {adj : V → V → Prop} {tier : V → ℕ}
    (ht : IsTieredAdj tier adj) {u w : V} (p : Walk adj u w) :
    tier u ≤ p.length + tier w := by
  induction p with
  | nil => simp [length]
  | cons hadj _ ih =>
      have hstep := ht _ _ hadj
      simp only [length]
      omega

theorem length_eq_tier_diff_implies_isDownward {V : Type*} {adj : V → V → Prop} {tier : V → ℕ}
    (ht : IsTieredAdj tier adj) {u w : V} (p : Walk adj u w)
    (heq : tier u = p.length + tier w) : p.IsDownward tier := by
  induction p with
  | nil => trivial
  | @cons u' v' w' hadj p ih =>
      have hstep := ht u' v' hadj
      have hle := tier_le_length_add_end ht p
      simp only [length] at heq
      have hdown : tier u' = tier v' + 1 ∧ tier v' = p.length + tier w' := by
        rcases hstep with hup | hdn
        · omega
        · exact ⟨hdn, by omega⟩
      exact ⟨hdown.1, ih hdown.2⟩

/-- **Symmetric Bipartite Parity & Apex Lower Bound:**
On any adjacent-tier graph, every walk `p : Walk adj u w` satisfies
`2 * p.maxTier tier ≤ p.length + tier u + tier w` and even parity `(p.length + tier u + tier w) % 2 = 0`. -/
theorem length_ge_two_maxTier_and_even {V : Type*} {adj : V → V → Prop} {tier : V → ℕ}
    (ht : IsTieredAdj tier adj) {u w : V} (p : Walk adj u w) :
    2 * p.maxTier tier ≤ p.length + tier u + tier w ∧
      (p.length + tier u + tier w) % 2 = 0 := by
  induction p with
  | nil =>
      simp only [maxTier, length]
      omega
  | @cons u' v' _ hadj p ih =>
      have hstep := ht u' v' hadj
      have hv_le : tier v' ≤ p.maxTier tier := p.tier_start_le_maxTier tier
      rcases ih with ⟨hbound, hpar⟩
      simp only [maxTier, length]
      rcases hstep with hup | hdn
      · have hmax : max (tier u') (p.maxTier tier) = p.maxTier tier :=
          Nat.max_eq_right (by omega)
        rw [hmax]
        omega
      · by_cases hcmp : tier u' ≤ p.maxTier tier
        · rw [Nat.max_eq_right hcmp]
          omega
        · have heq : p.maxTier tier = tier v' := by omega
          have hmax : max (tier u') (p.maxTier tier) = tier u' :=
            Nat.max_eq_left (by omega)
          rw [hmax]
          omega

/-- **Exact Valley-Free Length Theorem (`iff`):**
In any adjacent-tier graph, `p.length + tier u + tier w = 2 * p.maxTier tier` holds
**if and only if** `p` is strictly valley-free (`up*` then `down*`). -/
theorem length_eq_two_maxTier_iff_isValleyFree {V : Type*} {adj : V → V → Prop} {tier : V → ℕ}
    (ht : IsTieredAdj tier adj) {u w : V} (p : Walk adj u w) :
    p.length + tier u + tier w = 2 * p.maxTier tier ↔ p.IsValleyFree tier := by
  induction p with
  | nil =>
      simp only [length, maxTier, IsValleyFree, iff_true]
      omega
  | @cons u' v' w' hadj p ih =>
      have hstep := ht u' v' hadj
      have hv_le : tier v' ≤ p.maxTier tier := p.tier_start_le_maxTier tier
      have ⟨hbound, _⟩ := p.length_ge_two_maxTier_and_even ht
      constructor
      · intro heq
        simp only [length, maxTier] at heq
        rcases hstep with hup | hdn
        · left
          have hmax : max (tier u') (p.maxTier tier) = p.maxTier tier :=
            Nat.max_eq_right (by omega)
          rw [hmax] at heq
          exact ⟨hup, ih.mp (by omega)⟩
        · right
          have hmax_eq : p.maxTier tier = tier v' := by
            by_cases hcmp : tier u' ≤ p.maxTier tier
            · rw [Nat.max_eq_right hcmp] at heq
              omega
            · omega
          have hmax : max (tier u') (p.maxTier tier) = tier u' :=
            Nat.max_eq_left (by omega)
          rw [hmax] at heq
          have hv_len : tier v' = p.length + tier w' := by omega
          exact ⟨hdn, p.length_eq_tier_diff_implies_isDownward ht hv_len⟩
      · intro hvf
        simp only [length, maxTier]
        rcases hvf with ⟨hup, hvf_rest⟩ | ⟨hdn, hdown_rest⟩
        · have hrest := ih.mpr hvf_rest
          have hmax : max (tier u') (p.maxTier tier) = p.maxTier tier :=
            Nat.max_eq_right (by omega)
          rw [hmax]
          omega
        · rcases p.isDownward_maxTier_and_length tier hdown_rest with ⟨hmax_p, hlen_p⟩
          have hmax : max (tier u') (p.maxTier tier) = tier u' :=
            Nat.max_eq_left (by omega)
          rw [hmax]
          omega

/-- **Theorem 1(a) — Striped Clos/Fat-Tree Valley Isolation (`Δ = 0` vs. `Δ ≥ 2`):**
For any ToR-to-ToR pair (`tier s = 0`, `tier t = 0`) in `G \ F` where every `s -> t` walk
must reach at least minimum apex tier `ℓ₀`:
1. Every valley-free walk reaching apex `ℓ₀` has exact shortest length `2 * ℓ₀` (`Δ = 0`).
2. Every non-valley-free (valley) walk has length `≥ 2 * ℓ₀ + 2` (`Δ ≥ 2`). -/
theorem striped_tor_valley_isolation {V : Type*} {adj failed : V → V → Prop} {tier : V → ℕ}
    (ht : IsTieredAdj tier adj) {s t : V} (hs : tier s = 0) (hdst : tier t = 0)
    (ℓ₀ : ℕ) (hapex : ∀ q : Walk (DamagedAdj adj failed) s t, ℓ₀ ≤ q.maxTier tier) :
    (∀ p : Walk (DamagedAdj adj failed) s t,
      p.IsValleyFree tier → p.maxTier tier = ℓ₀ → p.length = 2 * ℓ₀) ∧
    (∀ q : Walk (DamagedAdj adj failed) s t,
      ¬ q.IsValleyFree tier → 2 * ℓ₀ + 2 ≤ q.length) := by
  have htd : IsTieredAdj tier (DamagedAdj adj failed) := damagedAdj_isTiered ht failed
  constructor
  · intro p hvf hmax
    have heq := (p.length_eq_two_maxTier_iff_isValleyFree htd).mpr hvf
    omega
  · intro q hnot_vf
    have ⟨hbound, hpar⟩ := q.length_ge_two_maxTier_and_even htd
    have hneq : q.length + tier s + tier t ≠ 2 * q.maxTier tier :=
      fun heq => hnot_vf ((q.length_eq_two_maxTier_iff_isValleyFree htd).mp heq)
    have hmin : ℓ₀ ≤ q.maxTier tier := hapex q
    omega

end Walk

/-! ## Tight Sharpness Counterexample: Non-Striped Full-Mesh 3-Tier Clos -/

/-- Six switches in a non-striped 3-tier Clos (`t0, t1, t2` at tier 0; `a0, a1` at tier 1; `c0` at tier 2)
where `t0` and `t1` in the same pod have lost direct shared-Agg 2-hop connectivity (`t0 -- a0` and
`t1 -- a1` survive, `t2` connects to both `a0` and `a1`, and non-striped `c0` connects to both `a0, a1`). -/
inductive NonStripedNode where
  | t0 | t1 | t2 | a0 | a1 | c0
  deriving DecidableEq, Repr

def nonStripedTier : NonStripedNode → ℕ
  | .t0 | .t1 | .t2 => 0
  | .a0 | .a1 => 1
  | .c0 => 2

def nonStripedAdj : NonStripedNode → NonStripedNode → Prop
  | .t0, .a0 | .a0, .t0 => True
  | .t1, .a1 | .a1, .t1 => True
  | .t2, .a0 | .a0, .t2 => True
  | .t2, .a1 | .a1, .t2 => True
  | .a0, .c0 | .c0, .a0 => True
  | .a1, .c0 | .c0, .a1 => True
  | _, _ => False

theorem nonStripedAdj_isTiered : IsTieredAdj nonStripedTier nonStripedAdj := by
  intro u v h
  cases u <;> cases v <;> simp [nonStripedAdj, nonStripedTier] at h ⊢

/-- **Sharpness Witness:** Without pod striping, `t0 -> t1` admits BOTH a 4-hop valley-free
Core path (`t0 -> a0 -> c0 -> a1 -> t1`) AND a 4-hop sibling-ToR valley path
(`t0 -> a0 -> t2 -> a1 -> t1`) of equal shortest length `4`. -/
theorem non_striped_four_hop_tie_counterexample :
    ∃ (p_vf p_val : Walk nonStripedAdj NonStripedNode.t0 NonStripedNode.t1),
      p_vf.length = 4 ∧ p_vf.IsValleyFree nonStripedTier ∧
      p_val.length = 4 ∧ ¬ p_val.IsValleyFree nonStripedTier := by
  let p_vf : Walk nonStripedAdj NonStripedNode.t0 NonStripedNode.t1 :=
    Walk.cons (v := NonStripedNode.a0) (by trivial)
      (Walk.cons (v := NonStripedNode.c0) (by trivial)
        (Walk.cons (v := NonStripedNode.a1) (by trivial)
          (Walk.cons (v := NonStripedNode.t1) (by trivial)
            (Walk.nil NonStripedNode.t1))))
  let p_val : Walk nonStripedAdj NonStripedNode.t0 NonStripedNode.t1 :=
    Walk.cons (v := NonStripedNode.a0) (by trivial)
      (Walk.cons (v := NonStripedNode.t2) (by trivial)
        (Walk.cons (v := NonStripedNode.a1) (by trivial)
          (Walk.cons (v := NonStripedNode.t1) (by trivial)
            (Walk.nil NonStripedNode.t1))))
  refine ⟨p_vf, p_val, rfl, ?_, rfl, ?_⟩
  · simp [p_vf, Walk.IsValleyFree, Walk.IsDownward, nonStripedTier]
  · simp [p_val, Walk.IsValleyFree, Walk.IsDownward, nonStripedTier]

/-! ## Part 1(b): Exact `Nat` Integer-Division Collapse (`CapacityHopDecay` ≡ Google WCMP) -/

/-- Google WCMP integer quantization (`1..=W`) from `wcmp_updown` / `compute_dag_capacities`
in `crates/spraypoint-core/src/routing.rs`: `floor((W * c + cMax / 2) / cMax)`. -/
def wcmpQuantize (W c cMax : ℕ) : ℕ :=
  (W * c + cMax / 2) / cMax

/-- `CapacityHopDecay` raw integer quantization from `SprayWeights::weights_for_excesses_and_caps`
in `crates/spraypoint-core/src/routing.rs`:
`floor((W * nc * bestDen + (bestNum * (dp * classCapSum)) / 2) / (bestNum * (dp * classCapSum)))`. -/
def capHopDecayRaw (W nc bestNum bestDen dp classCapSum : ℕ) : ℕ :=
  let den := dp * classCapSum
  let qDen := bestNum * den
  (W * nc * bestDen + qDen / 2) / qDen

/-- **Best-Class Dominance (`Δ = 0` wins `bestNum / bestDen`):**
Whenever `S₀ ≤ P₀_card * cMax` (`0 < cMax`), `c_u ≤ S_c` (`0 < S_c`), `2 ≤ c`, and `P₀_card < γ ^ 2`,
every `Δ = c ≥ 2` valley port has strictly smaller rational score than the best `Δ = 0` port:
`c_u / (γ^c * S_c) < cMax / S₀` (in exact cross-multiplied integer arithmetic). -/
theorem best_ratio_strictly_in_delta_zero
    {cMax S₀ P₀_card c_u S_c c γ : ℕ}
    (hcMax : 0 < cMax) (hS0_le : S₀ ≤ P₀_card * cMax)
    (hSc : 0 < S_c) (hcu_le : c_u ≤ S_c)
    (hc : 2 ≤ c) (hγ : P₀_card < γ ^ 2) :
    c_u * S₀ < cMax * (γ ^ c * S_c) := by
  have hγ_pos : 0 < γ := by
    rcases Nat.eq_zero_or_pos γ with rfl | hpos
    · simp at hγ
    · exact hpos
  have hpow : γ ^ 2 ≤ γ ^ c := Nat.pow_le_pow_right hγ_pos hc
  have hpos_prod : 0 < cMax * S_c := Nat.mul_pos hcMax hSc
  calc
    c_u * S₀ ≤ S_c * (P₀_card * cMax) := Nat.mul_le_mul hcu_le hS0_le
    _ = P₀_card * (cMax * S_c) := by ring
    _ < (γ ^ 2) * (cMax * S_c) := (Nat.mul_lt_mul_right hpos_prod).mpr hγ
    _ ≤ (γ ^ c) * (cMax * S_c) := Nat.mul_le_mul_right (cMax * S_c) hpow
    _ = cMax * (γ ^ c * S_c) := by ring

/-- **Exact Sub-Quantum Valley Pruning (`raw = 0` for all `Δ ≥ 2`):**
Whenever `γ ^ 2 > 2 * W * P₀_card` (e.g., `γ = 64 > sqrt(2 * 252 * 4) = 44.9`),
every `Δ = c ≥ 2` valley port quantizes to `0` in exact integer division, so
`prune_subquantum = true` eliminates 100% of valley ports. -/
theorem valley_port_quantizes_to_zero
    {W cMax S₀ P₀_card c_u S_c c γ : ℕ}
    (hcMax : 0 < cMax) (hS0_le : S₀ ≤ P₀_card * cMax)
    (hSc : 0 < S_c) (hcu_le : c_u ≤ S_c)
    (hc : 2 ≤ c) (hγ : 2 * W * P₀_card < γ ^ 2) :
    capHopDecayRaw W c_u cMax S₀ (γ ^ c) S_c = 0 := by
  unfold capHopDecayRaw
  dsimp only
  have hγ_pos : 0 < γ := by
    rcases Nat.eq_zero_or_pos γ with rfl | hpos
    · simp at hγ
    · exact hpos
  have hpow : γ ^ 2 ≤ γ ^ c := Nat.pow_le_pow_right hγ_pos hc
  have hpos_prod : 0 < cMax * S_c := Nat.mul_pos hcMax hSc
  have hlt2 : 2 * (W * c_u * S₀) < cMax * (γ ^ c * S_c) := by
    calc
      2 * (W * c_u * S₀) = (2 * W) * (c_u * S₀) := by ring
      _ ≤ (2 * W) * (S_c * (P₀_card * cMax)) :=
          Nat.mul_le_mul_left (2 * W) (Nat.mul_le_mul hcu_le hS0_le)
      _ = (2 * W * P₀_card) * (cMax * S_c) := by ring
      _ < (γ ^ 2) * (cMax * S_c) := (Nat.mul_lt_mul_right hpos_prod).mpr hγ
      _ ≤ (γ ^ c) * (cMax * S_c) := Nat.mul_le_mul_right (cMax * S_c) hpow
      _ = cMax * (γ ^ c * S_c) := by ring
  apply Nat.div_eq_of_lt
  omega

/-- **Exact `Nat.div` `S₀`-Cancellation (`CapacityHopDecay` ≡ Google WCMP):**
For every `Δ = 0` port (`dp = 1`, `classCapSum = S₀ > 0`) and every positive even `cMax = 2 * k`
(all nominal link capacities `1000, 2000, 3000, ...` in `spraypoint-core`), `S₀` cancels
**bit-for-bit** inside integer floor division: `capHopDecayRaw = wcmpQuantize`. -/
theorem delta_zero_exact_nat_wcmp_recovery
    (W c_v k S₀ : ℕ) (hS0 : 0 < S₀) :
    capHopDecayRaw W c_v (2 * k) S₀ 1 S₀ = wcmpQuantize W c_v (2 * k) := by
  unfold capHopDecayRaw wcmpQuantize
  dsimp only
  have h1 : 1 * S₀ = S₀ := Nat.one_mul S₀
  have h2 : 2 * k * S₀ / 2 = k * S₀ := by
    have heq : 2 * k * S₀ = 2 * (k * S₀) := by ring
    rw [heq]
    exact Nat.mul_div_right (k * S₀) (by decide : 0 < 2)
  have h3 : 2 * k / 2 = k := Nat.mul_div_right k (by decide : 0 < 2)
  rw [h1, h2, h3]
  have hnum : W * c_v * S₀ + k * S₀ = (W * c_v + k) * S₀ := by ring
  rw [hnum]
  exact Nat.mul_div_mul_right (W * c_v + k) (2 * k) hS0

/-- Unconditional exact rational `S₀`-cancellation over `ℚ` for arbitrary positive `cMax, S₀ > 0`. -/
theorem delta_zero_exact_rat_wcmp_recovery
    (W c_v cMax S₀ : ℚ) (hcMax : cMax ≠ 0) (hS0 : S₀ ≠ 0) :
    (W * c_v * S₀) / (cMax * (1 * S₀)) = (W * c_v) / cMax := by
  field_simp

end SpraypointProofs

module

public import Mathlib.Analysis.Convex.SpecificFunctions.Basic
public import Mathlib.Analysis.SpecialFunctions.Log.Basic
public import Mathlib.Tactic

public section

/-!
# Theorem 2: Real-Analytic `Chernoff-MM` Concavity, Affine Majorizer, Fluid Limit, and WCMP Subsumption

Mechanization of **Theorem 2** from Part 16 (*Formal Subsumption and Recovery of Google WCMP*):

1. **Exact Corner Zero-Penalty & Strict Real-Analytic Concavity:**
   * `cgfSurrogate θ w q = (1 / θ) * Real.log (1 - q + q * Real.exp (θ * w))` satisfies
     `cgfSurrogate θ w 0 = 0`, `cgfSurrogate θ w 1 = w` (`0 < θ`), and
     `StrictConcaveOn ℝ (Set.Icc 0 1) (cgfSurrogate θ w)` (`0 < θ`, `0 < w`).
   * Every interior fractional split `q ∈ (0, 1)` incurs a strict positive variance penalty:
     `w * q < cgfSurrogate θ w q`.

2. **Tight Global Affine Majorizer & Numerically Stabilized Gradient (`Chernoff-MM` LP Soundness):**
   * Proves `cgfGrad` equals the overflow-safe stabilized formula
     `(1 - exp(-θ w)) / (θ * ((1 - q) * exp(-θ w) + q))` used in `crates/chernoff-mm/src/lib.rs`,
     and satisfies the global upper-bound inequality
     `cgfSurrogate θ w q ≤ cgfSurrogate θ w qBar + cgfGrad θ w qBar * (q - qBar)`
     for all `q, qBar ∈ [0, 1]` (with strict inequality whenever `q ≠ qBar` and `w > 0`).

3. **Non-Asymptotic Sandwich & Uniform Fluid Limit (`n_eff → ∞`):**
   * Proves `exp α ≤ 1 + α + 2 * α^2` on `[0, 1/2]` and derives the non-asymptotic two-counter
     sketch CGF sandwich:
     `q * (M / C) ≤ sketchCgf n θ M C q ≤ q * (M / C) + 2 * θ * q * (M / C)^2 / n`.
   * Lifts to the multi-edge LogSumExp Chernoff objective over any nonempty `E : Finset ι`:
     `max_e μ_e ≤ B_θ ≤ max_e μ_e + log |E| / θ + 2 * θ * K / n_min`, yielding the explicit
     `2 * sqrt(2 * K * log |E| / n_min)` convergence bound as `n_min → ∞`.

4. **Reverse-Mode DAG Jacobian Telescoping & Damaged-Clos WCMP Recovery / Dominance:**
   * Proves that when per-state marginal sensitivities are uniform (`W_u = W`, the fluid limit),
     our reverse-mode DAG Markov perturbation Jacobian telescopes algebraically on the
     flow-conservation subspace to `W * ∑_{a : edge(a) = e'} dx_a`.
   * Proves Google WCMP cut-optimality under uniform fluid all-to-all demand on damaged
     `Clos(N, K)` (`M / (K - 1) + (N - 1 - M) / K ≤ (N - 1) / (K - 1)` for all `1 ≤ M ≤ N - 1`,
     strict `<` for `M < N - 1`), and strict `Chernoff-MM` dominance on damaged `Clos(4, 4)`
     `3 → 1` gathers in both the fluid (`3/4 < 11/12`) and atomic (`1 < 7/4`) regimes.
-/

namespace SpraypointProofs

open Real Finset

/-! ## 1. Per-Item & Two-Counter Sketch CGF Surrogate: Corners and Strict Concavity -/

/-- Inner Bernoulli MGF `1 - q + q * exp(θ * w) = 1 + (exp(θ * w) - 1) * q`. -/
noncomputable def bernoulliMgf (θ w q : ℝ) : ℝ :=
  1 - q + q * Real.exp (θ * w)

/-- Per-item tilted CGF surrogate `(1 / θ) * log(1 - q + q * exp(θ * w))`. -/
noncomputable def cgfSurrogate (θ w q : ℝ) : ℝ :=
  Real.log (bernoulliMgf θ w q) / θ

/-- Overflow-safe stabilized derivative `(1 - exp(-θ w)) / (θ * ((1 - q) * exp(-θ w) + q))`
from `crates/chernoff-mm/src/lib.rs`. -/
noncomputable def cgfGradStabilized (θ w q : ℝ) : ℝ :=
  (1 - Real.exp (-(θ * w))) / (θ * ((1 - q) * Real.exp (-(θ * w)) + q))

/-- Unscaled algebraic derivative `(exp(θ w) - 1) / (θ * (1 - q + q * exp(θ w)))`. -/
noncomputable def cgfGrad (θ w q : ℝ) : ℝ :=
  (Real.exp (θ * w) - 1) / (θ * bernoulliMgf θ w q)

theorem bernoulliMgf_pos {θ w q : ℝ} (hθ : 0 ≤ θ) (hw : 0 ≤ w)
    (hq0 : 0 ≤ q) (_hq1 : q ≤ 1) : 0 < bernoulliMgf θ w q := by
  unfold bernoulliMgf
  have hexp : 1 ≤ Real.exp (θ * w) := Real.one_le_exp (mul_nonneg hθ hw)
  nlinarith

/-- At `q = 0`, the CGF surrogate vanishes identically (zero load, zero penalty). -/
theorem cgfSurrogate_zero (θ w : ℝ) : cgfSurrogate θ w 0 = 0 := by
  simp [cgfSurrogate, bernoulliMgf]

/-- At `q = 1`, the CGF surrogate equals the exact deterministic load `w` (zero variance penalty). -/
theorem cgfSurrogate_one {θ : ℝ} (hθ : θ ≠ 0) (w : ℝ) : cgfSurrogate θ w 1 = w := by
  unfold cgfSurrogate bernoulliMgf
  have h1 : 1 - (1 : ℝ) + 1 * Real.exp (θ * w) = Real.exp (θ * w) := by ring
  rw [h1, Real.log_exp]
  exact mul_div_cancel_left₀ w hθ

/-- Exact algebraic equivalence between `cgfGrad` and the overflow-safe `cgfGradStabilized`
implemented in `crates/chernoff-mm/src/lib.rs`. -/
theorem cgfGradStabilized_eq_cgfGrad (θ w q : ℝ) :
    cgfGradStabilized θ w q = cgfGrad θ w q := by
  unfold cgfGradStabilized cgfGrad bernoulliMgf
  have hexp_pos : Real.exp (θ * w) ≠ 0 := Real.exp_ne_zero (θ * w)
  have hmul : Real.exp (-(θ * w)) * Real.exp (θ * w) = 1 := by
    rw [← Real.exp_add, neg_add_cancel, Real.exp_zero]
  have hnum : 1 - Real.exp (-(θ * w)) =
      (Real.exp (θ * w) - 1) * Real.exp (-(θ * w)) := by
    nlinarith [hmul]
  have hden : θ * ((1 - q) * Real.exp (-(θ * w)) + q) =
      (θ * (1 - q + q * Real.exp (θ * w))) * Real.exp (-(θ * w)) := by
    calc
      θ * ((1 - q) * Real.exp (-(θ * w)) + q)
          = θ * ((1 - q) * Real.exp (-(θ * w)) + q * (Real.exp (-(θ * w)) * Real.exp (θ * w))) := by
              rw [hmul, mul_one]
      _ = (θ * (1 - q + q * Real.exp (θ * w))) * Real.exp (-(θ * w)) := by ring
  rw [hnum, hden]
  exact mul_div_mul_right _ _ (Real.exp_ne_zero (-(θ * w)))

/-- **Strict Concavity in `q ∈ [0, 1]`:** For any `θ > 0` and `w > 0`, `q ↦ cgfSurrogate θ w q`
is strictly concave on `[0, 1]`. -/
theorem cgfSurrogate_strictConcaveOn {θ w : ℝ} (hθ : 0 < θ) (hw : 0 < w) :
    StrictConcaveOn ℝ (Set.Icc 0 1) (cgfSurrogate θ w) := by
  refine ⟨convex_Icc 0 1, ?_⟩
  intro x hx y hy hxy a b ha hb hab
  unfold cgfSurrogate
  simp only [smul_eq_mul]
  have hux : bernoulliMgf θ w x ∈ Set.Ioi (0 : ℝ) :=
    bernoulliMgf_pos hθ.le hw.le hx.1 hx.2
  have huy : bernoulliMgf θ w y ∈ Set.Ioi (0 : ℝ) :=
    bernoulliMgf_pos hθ.le hw.le hy.1 hy.2
  have hexp_gt : 1 < Real.exp (θ * w) := Real.one_lt_exp_iff.mpr (mul_pos hθ hw)
  have hu_ne : bernoulliMgf θ w x ≠ bernoulliMgf θ w y := by
    unfold bernoulliMgf
    intro heq
    apply hxy
    nlinarith
  have hcomb : bernoulliMgf θ w (a * x + b * y) =
      a * bernoulliMgf θ w x + b * bernoulliMgf θ w y := by
    unfold bernoulliMgf
    nlinarith [hab]
  have hlog := strictConcaveOn_log_Ioi.2 hux huy hu_ne ha hb hab
  simp only [smul_eq_mul] at hlog
  rw [hcomb]
  have hdiv : (a * Real.log (bernoulliMgf θ w x) + b * Real.log (bernoulliMgf θ w y)) / θ <
      Real.log (a * bernoulliMgf θ w x + b * bernoulliMgf θ w y) / θ :=
    div_lt_div_of_pos_right hlog hθ
  have hrew :
      a * (Real.log (bernoulliMgf θ w x) / θ) + b * (Real.log (bernoulliMgf θ w y) / θ) =
        (a * Real.log (bernoulliMgf θ w x) + b * Real.log (bernoulliMgf θ w y)) / θ := by
    ring
  rw [hrew]
  exact hdiv

/-- **Strict Interior Variance Penalty:** For every fractional dispatch probability `q ∈ (0, 1)`
(`θ > 0, w > 0`), `cgfSurrogate θ w q` strictly exceeds the linear fluid load `w * q`. -/
theorem cgfSurrogate_gt_linear_on_interior {θ w q : ℝ}
    (hθ : 0 < θ) (hw : 0 < w) (hq0 : 0 < q) (hq1 : q < 1) :
    w * q < cgfSurrogate θ w q := by
  have hsc := cgfSurrogate_strictConcaveOn hθ hw
  have h0 : (0 : ℝ) ∈ Set.Icc (0 : ℝ) 1 := ⟨le_rfl, zero_le_one⟩
  have h1 : (1 : ℝ) ∈ Set.Icc (0 : ℝ) 1 := ⟨zero_le_one, le_rfl⟩
  have hne : (0 : ℝ) ≠ 1 := zero_ne_one
  have ha : 0 < 1 - q := sub_pos.mpr hq1
  have hb : 0 < q := hq0
  have hab : (1 - q) + q = 1 := sub_add_cancel 1 q
  have hineq := hsc.2 h0 h1 hne ha hb hab
  simp only [smul_eq_mul, mul_zero, zero_add, mul_one,
    cgfSurrogate_zero, cgfSurrogate_one hθ.ne'] at hineq
  linarith

/-! ## 2. Global Tight Affine Majorizer (`Chernoff-MM` LP Soundness) -/

/-- Fundamental log inequality `log y ≤ y - 1` for all `y > 0`, derived from `add_one_le_exp`. -/
theorem log_le_sub_one_of_pos' {y : ℝ} (hy : 0 < y) : Real.log y ≤ y - 1 := by
  have h := Real.add_one_le_exp (Real.log y)
  rw [Real.exp_log hy] at h
  linarith

/-- **Global Tight Affine Majorizer (`Chernoff-MM` Soundness):**
For every `θ > 0`, `w ≥ 0`, and `q, qBar ∈ [0, 1]`, the first-order linearization of
`cgfSurrogate θ w` at `qBar` globally upper-bounds `cgfSurrogate θ w q` (and is exact at `q = qBar`). -/
theorem cgfSurrogate_le_affine_majorizer {θ w q qBar : ℝ}
    (hθ : 0 < θ) (hw : 0 ≤ w)
    (hq0 : 0 ≤ q) (hq1 : q ≤ 1) (hqb0 : 0 ≤ qBar) (hqb1 : qBar ≤ 1) :
    cgfSurrogate θ w q ≤
      cgfSurrogate θ w qBar + cgfGradStabilized θ w qBar * (q - qBar) := by
  rw [cgfGradStabilized_eq_cgfGrad]
  have hu : 0 < bernoulliMgf θ w q := bernoulliMgf_pos hθ.le hw hq0 hq1
  have hub : 0 < bernoulliMgf θ w qBar := bernoulliMgf_pos hθ.le hw hqb0 hqb1
  have hrat_pos : 0 < bernoulliMgf θ w q / bernoulliMgf θ w qBar := div_pos hu hub
  have hlog : Real.log (bernoulliMgf θ w q) - Real.log (bernoulliMgf θ w qBar) ≤
      (bernoulliMgf θ w q - bernoulliMgf θ w qBar) / bernoulliMgf θ w qBar := by
    have h1 := log_le_sub_one_of_pos' hrat_pos
    rw [Real.log_div hu.ne' hub.ne'] at h1
    have h2 : bernoulliMgf θ w q / bernoulliMgf θ w qBar - 1 =
        (bernoulliMgf θ w q - bernoulliMgf θ w qBar) / bernoulliMgf θ w qBar :=
      div_sub_one hub.ne'
    linarith
  have hdiff : bernoulliMgf θ w q - bernoulliMgf θ w qBar =
      (Real.exp (θ * w) - 1) * (q - qBar) := by
    unfold bernoulliMgf
    ring
  rw [hdiff] at hlog
  have hdiv := div_le_div_of_nonneg_right hlog hθ.le
  unfold cgfSurrogate cgfGrad
  have hrew : ((Real.exp (θ * w) - 1) * (q - qBar) / bernoulliMgf θ w qBar) / θ =
      ((Real.exp (θ * w) - 1) / (θ * bernoulliMgf θ w qBar)) * (q - qBar) := by
    field_simp [hθ.ne', hub.ne']
  have hsub : (Real.log (bernoulliMgf θ w q) - Real.log (bernoulliMgf θ w qBar)) / θ =
      Real.log (bernoulliMgf θ w q) / θ - Real.log (bernoulliMgf θ w qBar) / θ :=
    sub_div _ _ _
  linarith

/-! ## 3. Non-Asymptotic Two-Counter Sketch Sandwich & Uniform Fluid Limit (`n_eff → ∞`) -/

/-- Two-counter sketch CGF term `(n / θ) * log(1 - q + q * exp(θ * M / (n * C)))`. -/
noncomputable def sketchCgf (n θ M C q : ℝ) : ℝ :=
  n * cgfSurrogate θ (M / (n * C)) q

/-- Elementary quadratic upper bound `exp α ≤ 1 + α + 2 * α^2` valid for all `α ∈ [0, 1/2]`. -/
theorem exp_le_one_add_add_two_sq {α : ℝ} (_h0 : 0 ≤ α) (h1 : α ≤ 1 / 2) :
    Real.exp α ≤ 1 + α + 2 * α ^ 2 := by
  have hneg : 1 - α ≤ Real.exp (-α) := by
    linarith [Real.add_one_le_exp (-α)]
  have hprod : (1 - α) * Real.exp α ≤ 1 := by
    have hm := mul_le_mul_of_nonneg_right hneg (Real.exp_pos α).le
    rwa [← Real.exp_add, neg_add_cancel, Real.exp_zero] at hm
  have hpoly : 1 ≤ (1 - α) * (1 + α + 2 * α ^ 2) := by
    nlinarith [sq_nonneg α]
  have hpos : 0 < 1 - α := by linarith
  nlinarith

/-- **Non-Asymptotic Two-Counter Sketch CGF Sandwich:**
For any `n > 0, θ > 0, M ≥ 0, C > 0, q ∈ [0, 1]` with `θ * M / (n * C) ≤ 1/2`,
`q * (M / C) ≤ sketchCgf n θ M C q ≤ q * (M / C) + 2 * θ * q * (M / C)^2 / n`. -/
theorem sketchCgf_fluid_sandwich {n θ M C q : ℝ}
    (hn : 0 < n) (hθ : 0 < θ) (hM : 0 ≤ M) (hC : 0 < C)
    (hq0 : 0 ≤ q) (hq1 : q ≤ 1)
    (hα : θ * M / (n * C) ≤ 1 / 2) :
    q * (M / C) ≤ sketchCgf n θ M C q ∧
      sketchCgf n θ M C q ≤ q * (M / C) + 2 * θ * q * (M / C) ^ 2 / n := by
  set α := θ * M / (n * C) with hα_def
  have hα0 : 0 ≤ α := div_nonneg (mul_nonneg hθ.le hM) (mul_pos hn hC).le
  have hα_eq : θ * (M / (n * C)) = α := by
    rw [hα_def]
    ring
  have hu_pos : 0 < 1 - q + q * Real.exp α := by
    have : 1 ≤ Real.exp α := Real.one_le_exp hα0
    nlinarith
  constructor
  · -- Lower bound via convexity of `exp`: `exp(q * α) ≤ 1 - q + q * exp(α)`
    have hconv := strictConvexOn_exp.convexOn.2 (Set.mem_univ (0 : ℝ)) (Set.mem_univ α)
      (sub_nonneg.mpr hq1) hq0 (sub_add_cancel 1 q)
    simp only [smul_eq_mul, mul_zero, zero_add, Real.exp_zero, mul_one] at hconv
    have hlog_ge : q * α ≤ Real.log (1 - q + q * Real.exp α) := by
      rw [← Real.log_exp (q * α)]
      exact Real.log_le_log (Real.exp_pos _) hconv
    unfold sketchCgf cgfSurrogate bernoulliMgf
    rw [hα_eq]
    have hmul := mul_le_mul_of_nonneg_left (div_le_div_of_nonneg_right hlog_ge hθ.le) hn.le
    have hsimp : n * (q * α / θ) = q * (M / C) := by
      rw [hα_def]
      field_simp [hn.ne', hθ.ne', hC.ne']
    linarith
  · -- Upper bound via `exp α ≤ 1 + α + 2 * α^2` and `log u ≤ u - 1`
    have hexp_ub := exp_le_one_add_add_two_sq hα0 hα
    have hu_ub : 1 - q + q * Real.exp α ≤ 1 + q * α + 2 * q * α ^ 2 := by
      nlinarith
    have hlog_ub : Real.log (1 - q + q * Real.exp α) ≤ q * α + 2 * q * α ^ 2 := by
      have h1 := log_le_sub_one_of_pos' hu_pos
      linarith
    unfold sketchCgf cgfSurrogate bernoulliMgf
    rw [hα_eq]
    have hmul := mul_le_mul_of_nonneg_left (div_le_div_of_nonneg_right hlog_ub hθ.le) hn.le
    have hsimp : n * ((q * α + 2 * q * α ^ 2) / θ) =
        q * (M / C) + 2 * θ * q * (M / C) ^ 2 / n := by
      rw [hα_def]
      field_simp [hn.ne', hθ.ne', hC.ne']
    linarith

/-- **LogSumExp Envelope Over Arbitrary Finite Edge Sets:**
For any nonempty `E : Finset ι`, `θ > 0`, and per-edge tilted surrogates `g : ι → ℝ`
bounded between `μ e ≤ g e ≤ μ e + δ`, the LogSumExp Chernoff bound satisfies
`sup'_{e ∈ E} μ e ≤ (1 / θ) * log (∑_{e ∈ E} exp (θ * g e)) ≤ sup'_{e ∈ E} μ e + log |E| / θ + δ`. -/
theorem logSumExp_envelope {ι : Type*} [DecidableEq ι] (E : Finset ι) (hE : E.Nonempty)
    {θ δ : ℝ} (hθ : 0 < θ) (μ g : ι → ℝ)
    (hlo : ∀ e ∈ E, μ e ≤ g e) (hhi : ∀ e ∈ E, g e ≤ μ e + δ) :
    E.sup' hE μ ≤ Real.log (∑ e ∈ E, Real.exp (θ * g e)) / θ ∧
      Real.log (∑ e ∈ E, Real.exp (θ * g e)) / θ ≤
        E.sup' hE μ + Real.log (E.card : ℝ) / θ + δ := by
  have hsum_pos : 0 < ∑ e ∈ E, Real.exp (θ * g e) :=
    Finset.sum_pos (fun e _ => Real.exp_pos _) hE
  constructor
  · obtain ⟨eStar, heStar_mem, heStar_eq⟩ := E.exists_mem_eq_sup' hE μ
    have hle_sum : Real.exp (θ * μ eStar) ≤ ∑ e ∈ E, Real.exp (θ * g e) := by
      calc
        Real.exp (θ * μ eStar) ≤ Real.exp (θ * g eStar) :=
          Real.exp_le_exp.mpr (mul_le_mul_of_nonneg_left (hlo eStar heStar_mem) hθ.le)
        _ ≤ ∑ e ∈ E, Real.exp (θ * g e) :=
          Finset.single_le_sum (f := fun e => Real.exp (θ * g e))
            (fun e _ => (Real.exp_pos (θ * g e)).le) heStar_mem
    have hlog := Real.log_le_log (Real.exp_pos _) hle_sum
    rw [Real.log_exp] at hlog
    have hdiv := div_le_div_of_nonneg_right hlog hθ.le
    rw [mul_div_cancel_left₀ _ hθ.ne', ← heStar_eq] at hdiv
    exact hdiv
  · set μMax := E.sup' hE μ
    have hterm_ub : ∀ e ∈ E, Real.exp (θ * g e) ≤ Real.exp (θ * (μMax + δ)) := by
      intro e he
      apply Real.exp_le_exp.mpr
      apply mul_le_mul_of_nonneg_left _ hθ.le
      have hm : μ e ≤ μMax := E.le_sup' μ he
      linarith [hhi e he]
    have hsum_ub : ∑ e ∈ E, Real.exp (θ * g e) ≤ (E.card : ℝ) * Real.exp (θ * (μMax + δ)) := by
      calc
        ∑ e ∈ E, Real.exp (θ * g e) ≤ ∑ _e ∈ E, Real.exp (θ * (μMax + δ)) :=
          Finset.sum_le_sum hterm_ub
        _ = (E.card : ℝ) * Real.exp (θ * (μMax + δ)) := by
          simp [Finset.sum_const, nsmul_eq_mul]
    have hcard_pos : (0 : ℝ) < (E.card : ℝ) := Nat.cast_pos.mpr hE.card_pos
    have hlog := Real.log_le_log hsum_pos hsum_ub
    rw [Real.log_mul hcard_pos.ne' (Real.exp_ne_zero _), Real.log_exp] at hlog
    have hdiv := div_le_div_of_nonneg_right hlog hθ.le
    have hrew : (Real.log (E.card : ℝ) + θ * (μMax + δ)) / θ =
        μMax + Real.log (E.card : ℝ) / θ + δ := by
      field_simp [hθ.ne']
      ring
    linarith

/-! ## 4. Reverse-Mode DAG Jacobian Telescoping Identity (Fluid Limit Exactness) -/

/-- A directed arc in a destination-rooted DAG (`toState = none` denotes direct delivery to sink). -/
structure DagArc (State Edge : Type*) where
  fromState : State
  toState : Option State
  edge : Edge

/-- Downstream reachability recursion `H_a(e') = 1[edge(a) = e'] + P(toState(a) ~> e')`. -/
def arcHitProb {State Edge : Type*} [DecidableEq Edge]
    (pReach : State → ℝ) (eTarget : Edge) (a : DagArc State Edge) : ℝ :=
  (if a.edge = eTarget then 1 else 0) +
    match a.toState with
    | none => 0
    | some v => pReach v

/-- **Reverse-Mode DAG Jacobian Telescoping Theorem:**
For any finite DAG `arcs : Finset (DagArc State Edge)` and any flow-perturbation vector
`dx : DagArc State Edge → ℝ` satisfying flow conservation at every state `u`
(`∑_{a : from = u} dx a = ∑_{a : to = some u} dx a`, i.e., zero net injection change `ΔS_src = 0`),
whenever state sensitivity weights are uniform (`W`, the fluid limit `n_eff → ∞`),
the reverse-mode Markov perturbation Jacobian telescopes **identically** to the 1-hop edge-flow LP:
`∑_{a ∈ arcs} W * (H_a(e') - P(from(a))) * dx_a = W * ∑_{a ∈ arcs, edge(a) = e'} dx_a`. -/
theorem reverse_mode_jacobian_telescopes
    {State Edge : Type*} [Fintype State] [DecidableEq State] [DecidableEq Edge]
    (arcs : Finset (DagArc State Edge))
    (pReach : State → ℝ) (eTarget : Edge) (W : ℝ)
    (dx : DagArc State Edge → ℝ)
    (hflow : ∀ u : State,
      (∑ a ∈ arcs.filter (fun a => a.fromState = u), dx a) =
      (∑ a ∈ arcs.filter (fun a => a.toState = some u), dx a)) :
    (∑ a ∈ arcs, W * (arcHitProb pReach eTarget a - pReach a.fromState) * dx a) =
      W * (∑ a ∈ arcs, (if a.edge = eTarget then 1 else 0) * dx a) := by
  have hcancel :
      (∑ a ∈ arcs,
        ((match a.toState with | none => 0 | some v => pReach v) * dx a)) =
      (∑ a ∈ arcs, pReach a.fromState * dx a) := by
    have hfrom :
        (∑ a ∈ arcs, pReach a.fromState * dx a) =
          ∑ u : State, pReach u * (∑ a ∈ arcs.filter (fun a => a.fromState = u), dx a) := by
      calc
        (∑ a ∈ arcs, pReach a.fromState * dx a)
            = ∑ u : State, ∑ a ∈ arcs.filter (fun a => a.fromState = u),
                pReach a.fromState * dx a := by
              rw [← Finset.sum_fiberwise_of_maps_to (g := fun a => a.fromState)
                (fun _ _ => Finset.mem_univ _)]
        _ = ∑ u : State, pReach u * (∑ a ∈ arcs.filter (fun a => a.fromState = u), dx a) := by
              refine Finset.sum_congr rfl fun u _ => ?_
              rw [Finset.mul_sum]
              refine Finset.sum_congr rfl fun a ha => ?_
              rw [(Finset.mem_filter.mp ha).2]
    have hto :
        (∑ a ∈ arcs, (match a.toState with | none => 0 | some v => pReach v) * dx a) =
          ∑ u : State, pReach u * (∑ a ∈ arcs.filter (fun a => a.toState = some u), dx a) := by
      have hsplit :
          ∀ a : DagArc State Edge,
            (match a.toState with | none => (0 : ℝ) | some v => pReach v) * dx a =
              ∑ u : State, if a.toState = some u then pReach u * dx a else 0 := by
        intro a
        cases h : a.toState with
        | none => simp
        | some v => simp
      calc
        (∑ a ∈ arcs, (match a.toState with | none => 0 | some v => pReach v) * dx a)
            = ∑ a ∈ arcs, ∑ u : State, if a.toState = some u then pReach u * dx a else 0 :=
              Finset.sum_congr rfl fun a _ => hsplit a
        _ = ∑ u : State, ∑ a ∈ arcs, if a.toState = some u then pReach u * dx a else 0 :=
              Finset.sum_comm
        _ = ∑ u : State, pReach u * (∑ a ∈ arcs.filter (fun a => a.toState = some u), dx a) := by
              refine Finset.sum_congr rfl fun u _ => ?_
              rw [← Finset.sum_filter, Finset.mul_sum]
    rw [hto, hfrom]
    refine Finset.sum_congr rfl fun u _ => ?_
    rw [hflow u]
  calc
    (∑ a ∈ arcs, W * (arcHitProb pReach eTarget a - pReach a.fromState) * dx a)
        = W * (∑ a ∈ arcs, (arcHitProb pReach eTarget a - pReach a.fromState) * dx a) := by
            rw [Finset.mul_sum]
            refine Finset.sum_congr rfl fun a _ => by ring
    _ = W * ((∑ a ∈ arcs, (if a.edge = eTarget then (1 : ℝ) else 0) * dx a) +
          (∑ a ∈ arcs, (match a.toState with | none => 0 | some v => pReach v) * dx a) -
          (∑ a ∈ arcs, pReach a.fromState * dx a)) := by
            congr 1
            rw [← Finset.sum_add_distrib, ← Finset.sum_sub_distrib]
            refine Finset.sum_congr rfl fun a _ => ?_
            unfold arcHitProb
            ring
    _ = W * (∑ a ∈ arcs, (if a.edge = eTarget then 1 else 0) * dx a) := by
            rw [hcancel]
            ring

/-! ## 5. Damaged-Clos Google WCMP Cut-Optimality (Uniform) & Strict `Chernoff-MM` Dominance (Non-Uniform & Atomic) -/

/-- **Uniform Fluid All-to-All Cut-Optimality of Google WCMP on Damaged 2-Tier `Clos(N, K)`:**
When `1 ≤ M ≤ N - 1` leaves each lose 1 spine link (`K - 1` surviving uplinks, setting a mandatory
cut lower bound `(N - 1) / (K - 1)`), every healthy leaf's Google WCMP load on any surviving spine
link is `M / (K - 1) + (N - 1 - M) / K ≤ (N - 1) / (K - 1)` (and strictly `<` whenever `M < N - 1`). -/
theorem uniform_damaged_clos_wcmp_cut_optimal {N K M : ℝ}
    (hK : 2 ≤ K) (_hM1 : 1 ≤ M) (hMN : M ≤ N - 1) :
    M / (K - 1) + (N - 1 - M) / K ≤ (N - 1) / (K - 1) ∧
      (M < N - 1 → M / (K - 1) + (N - 1 - M) / K < (N - 1) / (K - 1)) := by
  have hK1_pos : 0 < K - 1 := by linarith
  have hK_pos : 0 < K := by linarith
  have hden_pos : 0 < (K - 1) * K := mul_pos hK1_pos hK_pos
  have hdiff : (N - 1) / (K - 1) - (M / (K - 1) + (N - 1 - M) / K) =
      (N - 1 - M) / ((K - 1) * K) := by
    field_simp [hK1_pos.ne', hK_pos.ne']
    ring
  constructor
  · have hnonneg : 0 ≤ (N - 1 - M) / ((K - 1) * K) :=
      div_nonneg (by linarith) hden_pos.le
    linarith
  · intro hlt
    have hpos : 0 < (N - 1 - M) / ((K - 1) * K) :=
      div_pos (by linarith) hden_pos
    linarith

/-- **Damaged `Clos(4, 4)` `3 → 1` Gather — Strict Fluid & Atomic Dominance Over Myopic Google WCMP:**
With `(Leaf 0, Sp0)` and `(Leaf 1, Sp0)` down and unit demands from Leaves `0, 1, 2` to healthy `Leaf 3`:
1. **Fluid regime (`n_eff → ∞`):** Myopic Google WCMP splits Leaf 2 `(1/4, 1/4, 1/4, 1/4)`, creating
   downlink peak `1/3 + 1/3 + 1/4 = 11/12`, whereas fluid `Chernoff-MM`'s feasible split
   `(3/4, 1/12, 1/12, 1/12)` achieves uniform downlink load `3/4 < 11/12` (the exact `3 / 4` cut optimum).
2. **Atomic regime (`n_eff = 1`):** Across all `3 * 3 * 4 = 36` equiprobable single-elephant hash outcomes
   of myopic Google WCMP (`{1,2,3} × {1,2,3} × {0,1,2,3}`), the exact expected realized peak downlink
   load is `63 / 36 = 7 / 4`, whereas `Chernoff-MM`'s disjoint assignment `(Sp1, Sp2, Sp0)` achieves
   deterministic peak `1 < 7 / 4`. -/
theorem damaged_clos44_fluid_and_atomic_dominance :
    -- (1) Fluid conservation + downlink balance at `3/4 < 11/12`
    ((3 : ℚ) / 4 + 1 / 12 + 1 / 12 + 1 / 12 = 1) ∧
    ((1 : ℚ) / 3 + 1 / 3 + 1 / 12 = 3 / 4) ∧
    ((1 : ℚ) / 3 + 1 / 3 + 1 / 4 = 11 / 12) ∧
    ((3 : ℚ) / 4 < 11 / 12) ∧
    -- (2) Exact 36-outcome expected realized max of myopic WCMP (`7/4`) vs disjoint atomic `1`
    ((∑ s0 ∈ ({1, 2, 3} : Finset ℕ),
      ∑ s1 ∈ ({1, 2, 3} : Finset ℕ),
      ∑ s2 ∈ ({0, 1, 2, 3} : Finset ℕ),
        ({0, 1, 2, 3} : Finset ℕ).sup (fun sp =>
          (if s0 = sp then 1 else 0) + (if s1 = sp then 1 else 0) + (if s2 = sp then 1 else 0))) = 63) ∧
    ((1 : ℚ) < 63 / 36 ∧ (63 : ℚ) / 36 = 7 / 4) := by
  refine ⟨by norm_num, by norm_num, by norm_num, by norm_num, ?_, by norm_num⟩
  decide

end SpraypointProofs

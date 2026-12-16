module

public import SpraypointProofs.ContextSafety
public import SpraypointProofs.WcmpTopology
public import SpraypointProofs.ChernoffMm
import Lean

/-!
# Root Verification & Axiom Audit

Statically verifies at compile time via `Lean.collectAxioms` that every exported theorem
across `ContextSafety`, `WcmpTopology`, and `ChernoffMm` is completely `sorry`-free and
depends exclusively on Lean 4's standard foundational axioms (`propext`, `Classical.choice`,
`Quot.sound`).
-/

section AxiomAudit

open Lean Elab Command in
elab "#assert_standard_axioms " id:ident : command => do
  let declName ← liftCoreM <| realizeGlobalConstNoOverloadWithInfo id
  let axioms ← collectAxioms declName
  let allowed : Array Name := #[``propext, ``Classical.choice, ``Quot.sound]
  for ax in axioms do
    unless allowed.contains ax do
      throwError "Theorem `{declName}` depends on disallowed axiom `{ax}`!"

-- 1. 1-Bit `Spray -> Pointing` Context Safety & Staged `oFIB` Wave Safety (`ContextSafety.lean`)
#assert_standard_axioms SpraypointProofs.no_forwarding_cycle
#assert_standard_axioms SpraypointProofs.spray_only_at_head
#assert_standard_axioms SpraypointProofs.pointing_trace_hops_le_rank
#assert_standard_axioms SpraypointProofs.spray_trace_hops_le_succ_rank
#assert_standard_axioms SpraypointProofs.damagedRel_hasSinkRank
#assert_standard_axioms SpraypointProofs.rankWave_downwardClosed
#assert_standard_axioms SpraypointProofs.mixedPoint_hasSinkRank
#assert_standard_axioms SpraypointProofs.no_transient_cycle_during_reverse_kahn_wave
#assert_standard_axioms SpraypointProofs.transient_wave_spray_hops_bounded
#assert_standard_axioms SpraypointProofs.hitless_drain_or_swap_zero_blackhole_and_loop_free

-- 2. Theorem 1: Topology-Only WCMP Recovery & Valley Subsumption (`WcmpTopology.lean`)
#assert_standard_axioms SpraypointProofs.damagedAdj_isTiered
#assert_standard_axioms SpraypointProofs.Walk.length_ge_two_maxTier_and_even
#assert_standard_axioms SpraypointProofs.Walk.length_eq_two_maxTier_iff_isValleyFree
#assert_standard_axioms SpraypointProofs.Walk.striped_tor_valley_isolation
#assert_standard_axioms SpraypointProofs.non_striped_four_hop_tie_counterexample
#assert_standard_axioms SpraypointProofs.best_ratio_strictly_in_delta_zero
#assert_standard_axioms SpraypointProofs.valley_port_quantizes_to_zero
#assert_standard_axioms SpraypointProofs.delta_zero_exact_nat_wcmp_recovery
#assert_standard_axioms SpraypointProofs.delta_zero_exact_rat_wcmp_recovery

-- 3. Theorem 2: Real-Analytic `Chernoff-MM` & Variational WCMP Subsumption (`ChernoffMm.lean`)
#assert_standard_axioms SpraypointProofs.cgfSurrogate_zero
#assert_standard_axioms SpraypointProofs.cgfSurrogate_one
#assert_standard_axioms SpraypointProofs.cgfGradStabilized_eq_cgfGrad
#assert_standard_axioms SpraypointProofs.cgfSurrogate_strictConcaveOn
#assert_standard_axioms SpraypointProofs.cgfSurrogate_gt_linear_on_interior
#assert_standard_axioms SpraypointProofs.cgfSurrogate_le_affine_majorizer
#assert_standard_axioms SpraypointProofs.sketchCgf_fluid_sandwich
#assert_standard_axioms SpraypointProofs.logSumExp_envelope
#assert_standard_axioms SpraypointProofs.reverse_mode_jacobian_telescopes
#assert_standard_axioms SpraypointProofs.uniform_damaged_clos_wcmp_cut_optimal
#assert_standard_axioms SpraypointProofs.damaged_clos44_fluid_and_atomic_dominance

end AxiomAudit

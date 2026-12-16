# `SpraypointProofs` — Lean 4 + Mathlib4 Mechanization

Machine-checked Lean `4.35.0` + `Mathlib4` proofs of the 1-bit `Spray -> Pointing` safety boundary ([Part 13](../blog/13-loop-free-multipath-a-la-carte.md)) and the Google WCMP Subsumption & Recovery Theorems ([Part 16 §6](../blog/16-chernoff-mm-oblivious-dispatch.md)).

Every theorem is audited at compile time in [`SpraypointProofs.lean`](./SpraypointProofs.lean) via `Lean.collectAxioms` (`#assert_standard_axioms`) to guarantee zero `sorryAx` and zero custom axioms.

## Modules

- **[`SpraypointProofs/ContextSafety.lean`](./SpraypointProofs/ContextSafety.lean)** — *1-Bit `Spray -> Pointing` Proof Boundary:*
  - `no_forwarding_cycle`: Under any reverse-Kahn rank witness `HasSinkRank point rank`, no non-empty two-context walk can ever cycle, even when hop-1 `Spray` traverses arbitrary uphill or valley links.
  - `spray_only_at_head` & `spray_trace_hops_le_succ_rank`: `Context.spray` never re-enters after hop 0 (at most one valley bounce), and total packet hops are bounded by `rank v + 1`.
- **[`SpraypointProofs/WcmpTopology.lean`](./SpraypointProofs/WcmpTopology.lean)** — *Theorem 1 (Topology-Only Google WCMP Recovery & Valley Subsumption):*
  - `Walk.length_ge_two_maxTier_and_even` & `Walk.length_eq_two_maxTier_iff_isValleyFree`: On any `(L + 1)`-tier adjacent-tier graph under arbitrary link failures `DamagedAdj adj failed`, `p.length + tier u + tier w ≥ 2 * p.maxTier tier` with even parity, and equality holds **if and only if** `p` is strictly valley-free.
  - `Walk.striped_tor_valley_isolation`: Every surviving valley-free path at minimum apex `ℓ₀` has exact shortest length `2 * ℓ₀` (`Δ = 0`), while every valley path has length `≥ 2 * ℓ₀ + 2` (`Δ ≥ 2`).
  - `non_striped_four_hop_tie_counterexample`: Constructive 6-switch non-striped 3-tier Clos witness proving sharpness of the pod-striping hypothesis.
  - `best_ratio_strictly_in_delta_zero`, `valley_port_quantizes_to_zero`, `delta_zero_exact_nat_wcmp_recovery`: Exact `Nat.div` integer floor-division proof matching [`crates/spraypoint-core/src/routing.rs`](../crates/spraypoint-core/src/routing.rs) (`γ^2 > 2 W |P₀|` prunes 100% of `Δ ≥ 2` valley ports to `0` and cancels `S₀` bit-for-bit to Google WCMP weights).
- **[`SpraypointProofs/ChernoffMm.lean`](./SpraypointProofs/ChernoffMm.lean)** — *Theorem 2 (Real-Analytic `Chernoff-MM` & Variational WCMP Subsumption):*
  - `cgfSurrogate_zero`, `cgfSurrogate_one`, `cgfSurrogate_strictConcaveOn`, `cgfSurrogate_gt_linear_on_interior`: Real-analytic strict concavity on `[0, 1]`, exact deterministic corner values `{0, w}`, and strict fractional variance penalty on `(0, 1)`.
  - `cgfGradStabilized_eq_cgfGrad` & `cgfSurrogate_le_affine_majorizer`: Exact equivalence of the overflow-safe gradient in [`crates/chernoff-mm/src/lib.rs`](../crates/chernoff-mm/src/lib.rs) and global tight affine majorization (`Chernoff-MM` LP soundness).
  - `sketchCgf_fluid_sandwich` & `logSumExp_envelope`: Non-asymptotic two-counter `(M, n_eff)` fluid sandwich and multi-edge LogSumExp convergence envelope (`n_eff → ∞`).
  - `reverse_mode_jacobian_telescopes`: Algebraic telescoping of the reverse-mode DAG Markov perturbation Jacobian to the 1-hop edge-flow LP on the flow-conservation subspace in the fluid limit.
  - `uniform_damaged_clos_wcmp_cut_optimal` & `damaged_clos44_fluid_and_atomic_dominance`: Cut-optimality of Google WCMP on uniform fluid damaged `Clos(N, K)` (`M / (K - 1) + (N - 1 - M) / K ≤ (N - 1) / (K - 1)`) and strict `Chernoff-MM` dominance on damaged `Clos(4, 4)` `3 → 1` gathers (`3/4 < 11/12` fluid, `1 < 7/4` atomic 36-outcome expectation).

## Building & Checking via Nix

```bash
nix build .#lean-proofs
nix build .#checks.x86_64-linux.lean-proofs
nix develop .#lean
```

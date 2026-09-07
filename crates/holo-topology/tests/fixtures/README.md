# Captured Holo modeled state

`holo-0.9-state.json` is an unmodified JSON-IETF gNMI STATE response from the
two-router NixOS capability gate, router 0, Holo 0.9.0 from the pinned nixpkgs.
`holo-0.9-local.json` is that router's local-only provider configuration.

Captured while implementing the integration on 2026-09-07. In particular it
preserves the real `holo-isis:state` and `holo-isis:ipv4-addresses` augmentations,
the standard fragmented LSDB layout, and incidental counters/lifetimes. Tests
must not replace it with a hand-authored approximation. Runtime timestamps are
fixture data, not consulted clocks.

Regenerate by running the `vm-holo-pair` gate and reviewing the output under
`results/spraypoint-results/r0/{state,local}.json`. Provider decoding and live
status observation tests consume this fixture directly.

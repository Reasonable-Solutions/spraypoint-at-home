# Initial scale measurements

Recorded 2026-09-06 with the locked Nix toolchain (Rust 1.97.1), release profile,
using `cargo bench -p spraypoint-sim --bench scale`. Raw observations are in
[benchmarks.csv](benchmarks.csv). These are single samples from this development
machine, taken while other validation ran; they are not stable performance gates.

Each topology uses seed 42 and degree-preserving swaps. Traffic combines a cyclic
permutation and a hub, with 16 flow IDs per selected pair. Each flow has unit demand.
Capacity is 1,000 demand units per direction; latency is one virtual unit per link.

`calculation_us` measures the standalone calculator and its independent verifier.
`simulation_us` includes another calculation, reconciliation, flow evaluation,
accounting, and forwarding digests. JSON byte size is measured separately. For SPF
rows (p=h=0), standalone calculation time is unmeasured and recorded as zero.
`state_bytes` is serialized forwarding-state size, not resident memory or allocations.

The paper-reference case (1,000 routers, degree 64, p=4, h=2) completed: calculation
13.741 s, simulation 20.943 s, 295.3 MB serialized FIB, 31,984 flows. SPF completed
the same case in 18.893 s with 450.7 MB serialized FIB. These measurements establish
feasibility at the paper's reference scale; they do not reproduce its theoretical
bounds or its optimized hardware group sharing.

Several low-degree cases reject the selected parameters. Those rows intentionally
remain present with accepted=false and state_bytes=0. Their short times measure
rejection, not successful routing. Every requested size/degree also runs the SPF
reference. The accepted small cases and the separate 8-router degree-3 cube prove
the simulator and calculator run below paper scale as well.

The unfiltered property run covers 1,024 generated inputs with shrinkable graphs,
host placement, seeds, and failure/recovery sequences. It observed 160 complete
strict-SprayPoint successes and 864 scenarios with at least one Unsupported result;
all were also checked with SPF. This is intentionally an adversarial tiny-graph
sample, not an estimate of rejection probability for random regular expanders.

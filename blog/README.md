# SprayPoint at Home

A ten-part research log investigating AWS’s **SprayPoint** routing algorithm ([*RNG: Flat Datacenter Networks at Scale*, arXiv:2604.15261v3](https://arxiv.org/html/2604.15261v3)) outside its asymptotic 1,000-router, high-radix datacenter comfort zone.

What started as a weekend Rust simulator turned into a full-stack and mathematical rabbit hole: a formally verified two-context FIB calculator, real-packet Linux netlink and DPDK/VPP router backends with distributed IS-IS, an exhaustive `nauty` census of all 12,112 connected graphs up to eight nodes, dual-certified LP/QP/MILP allocation bounds, a multi-million-realization cross-scale campaign hot-swapped mid-flight across CPU and OpenCL iGPU executors, a 638-line `tc` eBPF dataplane testing flowlets, FlowCut, RFC 6040 ECN, and Linux 6.18 MPTCP, and a 47-campaign KVM marathon scaling up to 128 Linux routers (`levels = 2`), hop-class normalized `NHA_GROUP` WCMP weights, and loop-free router-local adaptive decay.

Every claim, counterexample, and negative result in these posts links back to reproducible scripts, frozen plans, and content-addressed artifacts in this repository.

## Series Index

1. **[Part 1: Implementing AWS’s SprayPoint from Scratch (and Proving Every Hop Honest)](01-spraypoint-from-scratch.md)**
   Two-context (`Spray` / `Pointing`) routing, deterministic SplitMix64 tie-breaking, an 18-line reverse-Kahn verifier that proves loop-freedom across all choices without sampling flows, unfiltered property shrinking, and cutting 1,000-router simulation from 25 s / 1.9 GiB down to 4.1 s / 397 MiB.
2. **[Part 2: Same FIB, Real Packets — Linux Netlink, Patched VPP/DPDK, and Distributed Holo IS-IS](02-same-fib-real-packets.md)**
   Driving Linux policy routing and FD.io VPP from the exact same `ForwardingState` with zero shadow databases, patching VPP 26.02 + DPDK 26.03 mempool limits, writing a 105-line C VPP plugin to punt raw LLC IS-IS frames to Holo, and catching transient micro-loops during router-by-router updates.
3. **[Part 3: Testing Every 8-Node Graph in Existence — Why Connected Networks Reject SprayPoint](03-every-eight-node-graph.md)**
   Running `nauty` over all 12,112 non-isomorphic connected simple graphs ($n = 2\dots 8$), dissecting why two graphs with identical expansion and conductance go `0/4` vs. `4/4` on routing seeds, and deriving a 91.8%-precise topology-only obstruction filter with zero false negatives across 21,852 rejections.
4. **[Part 4: Why More Paths Can Make Your Network 50% Worse — Demand Matrices, Flow Granularity, and the Size Myth](04-more-paths-higher-load.md)**
   Factoring expected peak load into capacity work $\times$ concentration ($E = C \times Q$), separating *realization-limited loss* (uniform permutation, rescued at 64 flows/pair) from *expected-allocation loss* (all-pairs and hub), and why a 950-shape campaign across $n = 8\dots 256$ refutes any simple "minimum router count" cutoff.
5. **[Part 5: The Flat-Optimum Trap — Why Min-Max LP Weights Maximize Variance (and How Coarsening Rescues Elephants)](05-the-flat-optimum-trap.md)**
   Decomposing $R/P = (A/P) \times (E/A) \times (R/E)$ with dual-certified LPs and 192 unsplittable-flow MILPs, discovering why flat LP weights sit near the $q(1-q)$ Bernoulli variance peak, refuting single-pass peak gating, and reversing that refutation with iterated risk-set coarsening.
6. **[Part 6: When Lower Prediction Error Makes Worse Decisions — Parity Traps and Tail Calibration Holdouts](06-when-lower-error-lies.md)**
   How cutting held-out log-ratio error by 14% collapsed win/loss accuracy on bridged bottlenecks from 100% to 33%, and why beating independent edge marginals by 41% on Wasserstein-1 bought zero p95 pinball-loss improvement across 245,760 crossed training/evaluation draws.
7. **[Part 7: Changing Engines in Mid-Air — OpenCL iGPU vs. Flat CPU and Live Campaign Surgery Without Breaking Provenance](07-changing-engines-in-mid-air.md)**
   Resetting an Intel Arc 140T iGPU with sequential kernels, uncovering how laptop power contention hid a 2.3× GPU win at $n = 512$, hot-swapping a running multi-day campaign onto a flat-CPU interpreter and a 43× faster SQLite WAL selector via `systemd` timers, and catching `"10" < "2"` across 3,083 JSON digests.
8. **[Part 8: Ordered Chaos at Home — Flowlets, FlowCut, RFC 6040 ECN, and MPTCP in 638 Lines of `tc` eBPF](08-ordered-chaos-at-home.md)**
   Building a host-side IP-in-UDP entropy shim over unmodified Linux router FIBs, taming `netem` bufferbloat with shallow `1 ms` `fq_codel` ECN across CUBIC, DCTCP, and BBR, scaling 4- and 8-subflow MPTCP + ECN-only FlowCut to 32-router / 96-link fabrics, and confronting fixed-demand headroom models with closed-loop TCP goodput.
9. **[Part 9: Killing the Hop Tax — 29 Real-Kernel KVM Campaigns, 128-Router Fabrics, and `NHA_GROUP` Weighted SprayPoint](09-killing-the-hop-tax.md)**
   Benchmarking expanders against folded Clos and $k=6$ Fat-Trees per switch and per cable, uncovering why MPTCP hurts 64 KB RPC mice while FlowCut slashes `Ring-AllReduce` barriers and heals mid-flow blackholes, debugging a Linux `nexthop_is_good_nh()` ARP trap at 128 routers (`levels = 2`), and erasing 70%–90% of SprayPoint’s hop tax with zero-traffic-matrix `16 : 4 : 1` `NHA_GROUP` WCMP weights.
10. **[Part 10: Breaking the Static WCMP Pareto Wall — Hop-Class Multiplicity Normalization and Loop-Free Router-Local Adaptive Decay](10-adaptive-wcmp.md)**
    Eliminating high-radix detour swamping with hop-class multiplicity normalization (`NormalizedHopDecay`, beating `SPF-ECMP` outright on `regular/32/8` permutations and validated over 5 graph seeds $\times$ 3 reps), mapping the static $\gamma \in [2, 16]$ Pareto wall, deriving a self-feedback-free flow-conservation transit sensor $\rho_r$ from `AF_NETLINK` `IFLA_STATS64` counters, and breaking through every static $\gamma$ and `SPF-ECMP` across live 3-phase workload shifts and 32-switch $d = 4, 6, 8$ fabrics.

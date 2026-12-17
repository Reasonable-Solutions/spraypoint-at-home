# Literature and Related Work

This repository tracks the core SprayPoint/RNG paper alongside recent multipath
load-balancing, flowlet/drain-switching, packet-spraying, and expander-fabric
papers that directly inform our experiments and host-side `tc` eBPF dataplane.

## Foundational Routing Algorithm

1. **RNG: Flat Datacenter Networks at Scale** — *arXiv:2604.15261v3* (21 May 2026)
   - Link: <https://arxiv.org/html/2604.15261v3>
   - Role in repo: Source of truth for SprayPoint construction (Section 5,
     two-context Spray/Pointing forwarding) implemented in
     [spraypoint-core](../crates/spraypoint-core/src/routing.rs) and documented
     in [algorithm.md](algorithm.md).

## Multipath Transport, Flowlets, and Spraying

2. **Ordered Chaos: Adaptive Multipath Load Balancing with Precise Fast Loss Detection**
   — Bonato et al., *SC26* (15–20 November 2026)
   - Link: <https://spcl.inf.ethz.ch/Publications/.pdf/bonato-ordered-chaos.pdf>
   - Summary: Splits a single connection into ordered logical subflows, reroutes
     poorly performing subflows, and couples that with explicit loss detection
     to distinguish real loss from multipath delay skew. Reports up to 3× better
     tail FCT and 35% faster collective/training communication across simulation,
     application workloads, and a DPU prototype.
   - Mapping to this repo: Directly explains our real-kernel `static-16`
     (232.5 Mbps, 3.24× SPF/ECMP) vs. single-stream forced-splitting gap, and
     motivates our **Linux 6.18 MPTCP + per-subflow FlowCut/ECN rerouting**
     experiment track ("Ordered Chaos at home" from a single application socket).

3. **Flowcut Switching: High-Performance Adaptive Routing with In-Order Delivery Guarantees**
   — Bonato, De Sensi, Di Girolamo, Bataineh, Hewson, Roweth, and Hoefler, *IEEE/ACM Transactions on Networking*, Vol. 34, pp. 1974–1987 (2026; preprint *arXiv:2506.21406*, 2025)
   - Link: <https://spcl.inf.ethz.ch/Publications/.pdf/Flowcut_Latest.pdf>
   - Summary: Rather than guessing an idle gap, tracks outstanding packets and
     switches paths only after they drain—briefly pausing continuous traffic to
     create a clean drain window. Supports switch, ingress-only, and NIC
     implementations; reports up to 50% lower FCT than ECMP and 40% lower than
     its flowlet baseline in simulation.
   - Mapping to this repo: Directly implemented in our host-side `tc` eBPF shim
     as `MODE_FLOWCUT` in [flowlet.bpf.c](../nix/flowlet/flowlet.bpf.c): shared
     `egress`/`ingress` BPF maps track TCP `max_seq_sent` and returning
     `ack_seq`, briefly pacing post-cut packets with `fq` EDT
     (`bpf_skb_set_tstamp`) and releasing early once `ack_seq >= cut_seq`.
     Note: FlowCut guarantees safe *migration* (1 path at a time per flow), not
     simultaneous multi-link aggregation for a single TCP stream.

4. **Conflet: Congestion-Aware Load Balancing with Flowlet Switching**
   — *Computers, Materials & Continua*, Vol. 89 No. 2 (September 2026)
   - Link: <https://www.techscience.com/cmc/v89n2/68782>
   - Summary: Combines centralized path selection with adaptive flowlet timeouts
     driven by path-delay spread and congestion feedback.
   - Mapping to this repo: Reinforces our finding that a fixed timeout cannot
     cover changing queue depths; motivates our in-BPF per-flow EWMA RTT
     estimator (`est_rtt_ns`) and ECN `ECE` / dup-ACK congestion triggers
     (implemented host-locally without centralized switch coordination).

5. **Rondo: Controlling Reordering in High-Throughput Packet Spraying**
   — *arXiv:2611.04594* (3 November 2026, preprint)
   - Link: <https://arxiv.org/abs/2611.04594>
   - Summary: Separates *transient queueing differences* from *persistent
     path-delay differences*, addressing them via per-path control and packet
     scheduling respectively.
   - Mapping to this repo: Mirrors our two saturated-TCP VM runs verbatim—a
     transient 960 ms bufferbloat (`netem limit 2000`) collapsed CUBIC flowlets
     from 240 → 87 Mbps, whereas bounding the queue to 42 packets (~20 ms)
     allowed Linux 6.18 RACK-TLP to absorb the persistent 2–3 ms SprayPoint
     hop-count skew and reach 143–151 Mbps (1.6–1.7× SPF/ECMP) on a single TCP
     flow.

## Flat Expander Topologies and Physical Fabrics

6. **Experimental Topological Analysis: STRAT and Clos Topologies**
   — *IEEE Transactions on Network and Service Management (TNSM)* (2026)
   - Link: <https://doi.org/10.1109/TNSM.2026.3685175>
   - Summary: Evaluates a flat expander fabric built from commercial ToR
     switches and passive optical interconnects against Clos (hardware testbed +
     simulations up to 256 switches / 1,024 hosts, with dynamic group multipath
     and the DEALER routing algorithm), reporting up to 43% higher throughput
     and ~40% fewer switches.
   - Mapping to this repo: Closest architectural reference for physical
     homelab/small-cluster expander builds and switch/budget trade-offs (note
     that topology and forwarding vary jointly in STRAT).

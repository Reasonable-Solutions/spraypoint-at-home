# Part 12: Same Cables, Zero Spines — Leaf-Spine vs. SprayPoint in Linux Software RoCEv2

*Part 12 of [SprayPoint at Home](./). Previous: [Part 11: RoCEv2 on Flat Expanders](11-rocev2-on-expanders.md). Next: [Part 13: Loop-Free Multipath à la Carte](13-loop-free-multipath-a-la-carte.md).*

Presenting [Part 11](11-rocev2-on-expanders.md) to datacenter network engineers raises two immediate questions:

1. **Where is the packet segmentation and reassembly layer?** There isn't one: instead of spraying packets of one QP across unequal paths and reassembling out of order, each QP stays on one path at a time and drains in-flight sequence numbers before moving.
2. **Why not build a standard Leaf-Spine (Clos) fabric? What happens when both networks are wired with the exact same cables?**

For **Campaign 13** (16 KVM VMs, 832 measurement cells; full per-repeat tables in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)), we ran that cable-for-cable comparison on 8-rack and 16-rack pods across elephant writes, skewed shuffles, mixed 64 KB RPCs, `Ring-AllReduce`, and a synthetic skewed `All-to-All` proxy modeled on Mixture-of-Experts (`MoE-8`) token routing.

**Scope — Linux software RoCEv2 (`rdma_rxe`) in KVM:**
- Switch-to-switch fabric links are shaped at 25 Mbit/s with 1 ms/hop delay, 64 KB tail-drop `tbf` buffers, and 1 ms `fq_codel` ECN marking.
- Host-to-rack-switch links are unshaped `veth` pairs (modeling an aggregate multi-NIC rack uplink faster than any single 25 Mbit/s fabric cable rather than a 1:1 single-NIC bottleneck).
- Measurements exercise Linux 7.3.7’s strict in-order IBTA RC sequence check and Go-Back-N state machine, not physical RDMA NIC silicon, hardware DCQCN, PFC, or NIC out-of-order placement (ConnectX-7 DDP / Ultra Ethernet).
- Same-cable comparisons (Sections 1–3) are kept separate from illustrative dollar CapEx and 4-port Fat-Tree comparisons (Section 4).

---

## 1. Same-Cable Hardware Accounting

Consider 16 server racks (one host namespace per rack switch) and a fixed budget of 64 fabric cables (128 optical transceivers):

```text
  OPTION A: 2-Tier Leaf-Spine (Clos)            OPTION B: Flat SprayPoint (Direct-Connect)
  ==================================            ==========================================
     [Spine 1] [Spine 2] [Spine 3] [Spine 4]          (0 Spine Switches — 4 fewer boxes)
         |   \     |     /   |     /   |
         |    \  64 Cables  /     /    |                 64 Exact Same Cables
         |     \   |   /   /     /     |             wired directly rack-to-rack
     [Rack 1] [Rack 2]  ...  [Rack 16]             [Rack 1] <===> [Rack 2] ... [Rack 16]

   • 20 switches (16 leaf + 4 16-port spines)    • 16 switches (16 rack + 0 spines)
   • 64 cables (128 optics), 144 active ports    • 64 cables (128 optics), 144 active ports
   • 4 fabric uplinks per rack (5p per leaf)     • 8 fabric links per rack (9p per switch)
   • Every rack-to-rack trip is 2 hops           • 53% of rack pairs are 1 hop apart
```

In Leaf-Spine, half of all cable ends terminate on spine switches that attach zero servers, leaving each rack 4 uplinks. Removing the 4 spines and wiring the same 64 cables directly rack-to-rack terminates both ends of every cable on a server rack—giving each rack 8 fabric links, connecting 53% of rack pairs in 1 hop instead of 2, and saving 4 switch boxes at the exact same 144 active ports (16 host + 128 fabric).

Across our five same-cable tiers—shown alongside two illustrative 400G reference cost models (**Modular:** \$2.0k/switch + \$0.4k/active-port + \$1.6k/fabric-cable + \$0.4k/host-DAC; **Uniform-Box:** \$8.0k/switch + \$1.6k/fabric-cable + \$0.4k/host-DAC):

| Same-Cable Tier | Cables (Optics) | Active Ports | Leaf-Spine Switches (Ports) | SprayPoint Switches (Ports) | Modular Cost (Clos $\to$ SP) | Uniform-Box Cost (Clos $\to$ SP) |
| :--- | ---: | ---: | :--- | :--- | :---: | :---: |
| **8 racks, 16 cables** | 16 (32) | 40 | 10 = 8×3p + 2×8p spines | **8×5p (0 spines)** | \$64.8k $\to$ **\$60.8k** | \$108.8k $\to$ **\$92.8k** |
| **8 racks, 24 cables** | 24 (48) | 56 | 11 = 8×4p + 3×8p spines | **8×7p (0 spines)** | \$86.0k $\to$ **\$80.0k** | \$129.6k $\to$ **\$105.6k** |
| **16 racks, 32 cables** | 32 (64) | 80 | 18 = 16×3p + 2×16p spines | **16×5p (0 spines)** | \$125.6k $\to$ **\$121.6k** | \$201.6k $\to$ **\$185.6k** |
| **16 racks, 48 cables** | 48 (96) | 112 | 19 = 16×4p + 3×16p spines | **16×7p (0 spines)** | \$166.0k $\to$ **\$160.0k** | \$235.2k $\to$ **\$211.2k** |
| **16 racks, 64 cables** | 64 (128) | 144 | 20 = 16×5p + 4×16p spines | **16×9p (0 spines)** | \$206.4k $\to$ **\$198.4k** | \$268.8k $\to$ **\$236.8k** |

On software RoCEv2, `SPF-ECMP` strands extra mesh links on 1-hop pairs while per-packet spraying collapses Go-Back-N ([Part 11](11-rocev2-on-expanders.md)). Campaign 13 pairs sub-quantum-pruned adaptive SprayPoint (`spraypoint_adp`, pruning sub-quantum detours at rest and opening 2-hop detours locally every 100 ms under hotspot load) with 4–8 QPs per peer (`static` or PSN-drained `escape`).

---

## 2. Same-Cable Results (`rdma_rxe` KVM)

Every cell in Campaign 13 ran $n = 2$ interleaved repetitions (reversing strategy order on rep 1; exact `[r0, r1]` pairs in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)). `Goodput / $` divides wall-clock goodput (Mbps) by Uniform-Box CapEx relative to Leaf-Spine.

### 2.1 Three-Way Comparison on 16 Racks, 64 Cables (`regular(16,8)` vs. `clos(16,4)`)

Comparing **Mesh `SPF-ECMP`**, **SprayPoint**, and **Leaf-Spine (`clos(16,4)`)** on the 16-rack, 64-cable tier separates routing gain from mesh-topology gain and marks where Clos still leads:

| Workload on 16 Racks, 64 Cables ($n = 2$ mean) | Mesh `SPF-ECMP` (`regular(16,8)`) | SprayPoint (`regular(16,8)`) | Leaf-Spine (`clos(16,4)`) | Regime & Repeat Separation |
| :--- | ---: | ---: | ---: | :--- |
| **Elephants, 4 static QPs** | 63.3 Mbps | **113.1 Mbps** | 108.2 Mbps | **Routing gain:** +79% non-overlapping over Mesh ECMP; overlaps Clos (1.19×/`$`). |
| **Elephants, 1 static QP** | **78.4 Mbps** | 74.9 Mbps | 68.7 Mbps | 1-hop mesh pairs edge 2-hop Clos under either mesh policy (1.24×/`$`). |
| **`MoE-8`, 8 QPs + escape** | **1,224 ms** | 1,249 ms | 1,312 ms | **Mesh-topology gain:** both mesh policies beat Clos (0 rep overlap; 1.17× SP/`$`). |
| **Ring, 1 static QP** | 2,224 ms | 2,001 ms | **1,896 ms** | Overlapping $n = 2$ repeats; Clos mean finishes first. |
| **Ring, 4 static QPs** | 3,942 ms | 2,728 ms | **2,198 ms** | **Clos symmetry edge:** SP cuts Mesh ECMP barrier 31%; Clos wins (0 overlap). |
| **Skewed shuffle, 4 static QPs** | 307.4 Mbps | 314.7 Mbps | **331.7 Mbps** | Clos holds a 5% raw edge (1.08× SP/`$`; `1qp` & `8qp-esc` overlap). |
| **Mixed 64 KB RPCs, 4 static QPs** | 149.3M (p99 193 ms) | **174.3M** (p99 192 ms) | 167.1M (p99 188 ms) | SP lifts mixed goodput +17% over Mesh ECMP to match Clos (1.18×/`$`). |

### 2.2 Synthetic `MoE-8 All-to-All` Across All 5 Same-Cable Tiers

`MoE-8` (`roce-moe-alltoall` in [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py) and [`roce_bench.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/roce_bench.c)) is a CPU-only synthetic skewed `All-to-All` proxy (not an external GPU benchmark such as `nccl-tests` or `DeepEP`): each host writes to $k = \min(8, N - 1)$ peers over 6 rounds (80 KiB to one of 4 fixed hot racks vs. 32 KiB to $k - 1$ cold peers), reporting slowest-flow 6-round completion (`moe_barrier_ms`):

| Same-Cable Tier | Treatment | Leaf-Spine (`Clos`) | Mesh `SPF-ECMP` | SprayPoint (`adp`) | SP Goodput / `$` (Box) |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **8 racks, 16 cables** | 8 QPs + escape | 1,512 ms | 1,197 ms | **1,129 ms** | 1.47× |
| **8 racks, 24 cables** | 4 static / 8 escape | 1,450 / 1,166 ms | 1,160 / **870 ms** | **1,016** / 881 ms | 1.66× / 1.52× |
| **16 racks, 32 cables** | 1 static / 4 static* | 2,750 / 2,000 ms | **2,141** / 1,905 ms | 2,290 / **1,851 ms** | 1.28× / 1.14× |
| **16 racks, 48 cables** | 1 static / 8 escape | 2,082 / 1,462 ms | 2,190 / 1,506 ms | **1,810 / 1,356 ms** | 1.28× / 1.22× |
| **16 racks, 64 cables** | 8 QPs + escape | 1,312 ms | **1,224 ms** | 1,249 ms | 1.17× |

*\*On sparse 16 racks / 32 cables at 8 QPs + escape, Mesh ECMP finishes in 1,587 ms, Clos in 1,843 ms, and SprayPoint overlaps Clos at 1,918 ms.*

**Fan-in qualification:** Because host-facing `veth` pairs are unshaped while fabric cables are shaped at 25 Mbit/s, replacing $k$ spine downlinks with $2k$ direct mesh links doubles each rack switch’s fabric ingress ceiling ($2k \times 25\text{ Mbit/s}$ vs. $k \times 25\text{ Mbit/s}$) during bursts toward hot expert racks. We treat this as a plausible mechanism rather than a proven single bottleneck because the harness integrates link utilization over the full 4.5 s window (0.27–0.73), and on hardware with a 1:1 host-NIC-to-uplink ratio, receiver NIC serialization caps single-host fan-in earlier.

---

## 3. The Sparse-Mesh Ring Gap and Physical-Cycle Rank Ordering

The flat mesh’s worst loss occurs on 16 racks, 32 cables (`regular(16,4)` vs. 2-spine `clos(16,2)`), where `clos(16,2)` wins 4-QP shuffles (290.5 vs. 210.1 Mbps) and beats a wiring-blind `0 → 1 → 2 → … → 15` `Ring-AllReduce` by 1.3–2.1×. On a degree-4 mesh, sequential rank numbering sends most ring steps across 2–3 hops (112–165 MB of fabric hop work), and stock Layer-3 Ethernet `NCCL` does not discover multi-switch Hamiltonian cycles automatically.

To isolate rank order as a single variable, `physical-ring` ([`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py)) kept the identical `regular(16,4)` switches, cables, routing daemons, 25 Mbit/s shaping, and $256\text{ KB} \times 8$ workload, changing only collective rank order to follow a verified 1-hop physical cable cycle (`0 → 3 → 4 → 6 → 1 → 14 → 8 → 7 → 11 → 9 → 15 → 12 → 13 → 5 → 2 → 10 → 0`):

| Policy & QPs (16 Racks, 32 Cables) | Wiring-Blind `0→1→…→15` (Hop Work) | 1-Hop `physical-ring` (Hop Work) | Same-Cable `clos(16,2)` | Gap Closed / vs. Clos |
| :--- | ---: | ---: | ---: | :--- |
| **Mesh `SPF-ECMP`, 1 static QP** | 4,354 ms (112 MB) | 2,464 ms (56 MB) | **2,225 ms** | 89% closed; Clos 11% faster |
| **Mesh `SPF-ECMP`, 4 static QPs** | 3,516 ms (136 MB) | 2,855 ms (67 MB) | **2,673 ms** | 78% closed; Clos 7% faster |
| **SprayPoint, 4 QPs + escape** | 4,886 ms (165 MB) | 2,940 ms (79 MB) | **2,318 ms** | 76% closed; Clos 27% faster |
| **SprayPoint, 4 static QPs** | 4,782 ms (152 MB) | 2,954 ms (76 MB) | **2,673 ms** | 87% closed; Clos 11% faster |

Walking the 1-hop cable cycle halved fabric hop work across all four rows and closed 76–89% of the barrier gap (0 repeat overlap between blind and physical rings). `clos(16,2)` still held a 7–27% lead: unpaced 256 KB `rdma_rxe` bursts into 64 KB tail-drop queues incur ~335 Go-Back-N NAKs even on a 1-hop static QP, and under SprayPoint burst utilization opens a small fraction of 2-hop neighbor detours (plus ~470 ECN drain pauses on 4-QP escape) on an already edge-disjoint cycle.

---

## 4. Secondary Comparisons: Equal Spend (~\$236k) and the 4-Port Fat-Tree

- **Equal Uniform-Box spend (~\$236k):** Under Section 1’s Uniform-Box pricing (\$8k/switch + \$1.6k/cable + \$0.4k/host), saving 3 spine boxes lets a 64-cable `regular(16,8)` pod (\$236.8k) match a 48-cable, 3-spine `clos(16,3)` pod (\$235.2k). The 64-cable SprayPoint pod leads on 4-QP elephants (113.1 vs. 105.9 Mbps) and `MoE-8` 8-QP escape (1,249 vs. 1,462 ms), overlaps on 1-QP shuffles (271.4 vs. 262.5 Mbps) and 4-QP mixed RPC p99 (191.6 vs. 188.4 ms), and trails `clos(16,3)` on 4-QP shuffles (314.7 vs. 337.7 Mbps) and 1-QP rings (2,001 vs. 1,684 ms). Cheaper copper DACs favor buying extra mesh cables; expensive long-reach optics pull equal-spend back toward Section 2’s same-cable comparison.
- **4-port 3-tier Fat-Tree (`fat-tree k=4`) under 1-host-per-rack-switch:** Connecting 8 hosts only forces a 3-tier, 20-switch, 32-cable Fat-Tree (\$214.4k Uniform-Box) when constrained to 1 host per rack switch (packing 2 hosts per leaf connects 8 hosts in a 6-switch 2-tier Clos), and comparing it against 8 5-port (`regular(8,4)`, 16 cables, \$92.8k) or 7-port (`regular(8,6)`, 24 cables, \$105.6k) switches varies switch radix, cable count, and topology simultaneously while Uniform-Box prices 4-, 5-, and 7-port boxes identically. Under those assumptions, avoiding 4-hop core hairpins speeds `MoE-8` up 1.65× on 5-port switches (1,129 vs. 1,864 ms, -15% mouse p99) and 2.12× on 7-port switches (881 ms, 2.13× 4-QP shuffle, -31% mouse p99; full table in [`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)).

[Part 13](13-loop-free-multipath-a-la-carte.md) steps back to formalize the 1-bit `Spray -> Pointing` architecture that unifies Parts 1–12—and isolates the three open questions that launch Parts 14–17.

# Part 12: Same Cables, Zero Spines — Leaf-Spine vs. SprayPoint in Linux Software RoCEv2

*Part 12 of [SprayPoint at Home](./). Previous: [Part 11: RoCEv2 on Flat Expanders](11-rocev2-on-expanders.md). Next: [Part 13: Loop-Free Multipath à la Carte](13-loop-free-multipath-a-la-carte.md).*

Presenting [Part 11](11-rocev2-on-expanders.md) to datacenter network engineers raises two immediate questions:

1. **Where is the packet segmentation and reassembly layer?** There isn't one: instead of spraying packets of one QP across unequal paths and reassembling out of order, each QP stays on one path at a time and drains in-flight sequence numbers before moving.
2. **Why not build a standard Leaf-Spine (Clos) fabric? What happens when both networks are wired with the exact same cables?**

For **Campaign 13** (`16` KVM VMs, `832` measurement cells), we ran that cable-for-cable comparison on `8`-rack and `16`-rack pods across elephant writes, skewed shuffles, mixed `64 KB` RPCs, `Ring-AllReduce`, and a synthetic skewed `All-to-All` proxy modeled on Mixture-of-Experts (`MoE-8`) token routing.

**Scope — Linux software RoCEv2 (`rdma_rxe`) in KVM:**
- Switch-to-switch fabric links are shaped at `25 Mbit/s` with `1 ms` per-hop delay, `64 KB` tail-drop `tbf` buffers, and `1 ms` `fq_codel` ECN marking.
- Host-to-rack-switch links are unshaped `veth` pairs (modeling an aggregate multi-NIC rack uplink faster than any single `25 Mbit/s` fabric cable rather than a `1 : 1` single-NIC bottleneck).
- Measurements exercise Linux `7.3.7`’s strict in-order IBTA RC sequence check and Go-Back-N state machine, not physical RDMA NIC silicon, hardware DCQCN, PFC, or NIC out-of-order placement (ConnectX-7 DDP / Ultra Ethernet).
- Same-cable comparisons (Sections 1–4) are kept separate from illustrative dollar CapEx and 4-port Fat-Tree comparisons (Section 5).

---

## 1. Same-Cable Hardware Accounting

Consider `16` server racks (one host namespace per rack switch) and a fixed budget of `64` fabric cables (`128` optical transceivers):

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

In Leaf-Spine, half of all cable ends terminate on spine switches that attach zero servers, leaving each rack `4` uplinks. Removing the `4` spines and wiring the same `64` cables directly rack-to-rack terminates both ends of every cable on a server rack—giving each rack `8` fabric links, connecting `53%` of rack pairs in `1` hop instead of `2`, and saving `4` switch boxes at the exact same `144` active ports (`16` host + `128` fabric).

For secondary cost normalization, the table also lists two illustrative 400G reference models (**Modular:** `$2.0k/switch + $0.4k/active-port + $1.6k/fabric-cable + $0.4k/host-DAC`; **Uniform-Box:** `$8.0k/switch + $1.6k/fabric-cable + $0.4k/host-DAC`):

| Tier (`Hosts / Cables`) | Network Design | Switches (Spines) | Ports Used per Switch | Cables (`2×` Optics) | Active Ports | Modular Cost | Uniform-Box Cost |
| :--- | :--- | ---: | :--- | ---: | ---: | ---: | ---: |
| **8 racks, 16 cables** | **SprayPoint (`deg 4`)** | **8 (0)** | 5 ports (`1` host + `4` fab) | 16 (32) | 40 | **`$60.8k`** | **`$92.8k`** |
| **8 racks, 16 cables** | Leaf-Spine (`2` spines) | 10 (2) | `3`p leaf / `8`p spine | 16 (32) | 40 | `$64.8k` | `$108.8k` |
| **8 racks, 24 cables** | **SprayPoint (`deg 6`)** | **8 (0)** | 7 ports (`1` host + `6` fab) | 24 (48) | 56 | **`$80.0k`** | **`$105.6k`** |
| **8 racks, 24 cables** | Leaf-Spine (`3` spines) | 11 (3) | `4`p leaf / `8`p spine | 24 (48) | 56 | `$86.0k` | `$129.6k` |
| **8 racks, 4-port Fat-Tree** | 3-Tier Fat-Tree (`k=4`) | 20 (12) | 4 ports (`3`p edge, `4`p agg/core) | 32 (64) | 72 | `$123.2k` | `$214.4k` |
| **16 racks, 32 cables** | **SprayPoint (`deg 4`)** | **16 (0)** | 5 ports (`1` host + `4` fab) | 32 (64) | 80 | **`$121.6k`** | **`$185.6k`** |
| **16 racks, 32 cables** | Leaf-Spine (`2` spines) | 18 (2) | `3`p leaf / `16`p spine | 32 (64) | 80 | `$125.6k` | `$201.6k` |
| **16 racks, 48 cables** | **SprayPoint (`deg 6`)** | **16 (0)** | 7 ports (`1` host + `6` fab) | 48 (96) | 112 | **`$160.0k`** | **`$211.2k`** |
| **16 racks, 48 cables** | Leaf-Spine (`3` spines) | 19 (3) | `4`p leaf / `16`p spine | 48 (96) | 112 | `$166.0k` | `$235.2k` |
| **16 racks, 64 cables** | **SprayPoint (`deg 8`)** | **16 (0)** | 9 ports (`1` host + `8` fab) | 64 (128) | 144 | **`$198.4k`** | **`$236.8k`** |
| **16 racks, 64 cables** | Leaf-Spine (`4` spines) | 20 (4) | `5`p leaf / `16`p spine | 64 (128) | 144 | `$206.4k` | `$268.8k` |

---

## 2. Why Flat Meshes Struggle With In-Order Software RoCEv2

1. **`SPF-ECMP` strands extra mesh links:** On Leaf-Spine, all 4 spines tie at 2 hops. On a flat mesh, adjacent racks have only one 1-hop cable while neighbor detours take 2 hops, so `SPF-ECMP` piles all 4–8 QPs onto the single direct link.
2. **Per-packet spraying collapses Go-Back-N:** Spraying packets of one QP across 1-hop and 2-hop paths simultaneously collapsed `rdma_rxe` goodput by `91%–99%` in [Part 11](11-rocev2-on-expanders.md).

SprayPoint avoids both on software RoCEv2 by combining adaptive hop-1 WCMP detours (`spraypoint_adp`, pruning sub-quantum detours at rest and opening 2-hop detours locally every `100 ms` under hotspot load) with `4–8` QPs per peer—either pinned (`static`) or PSN-drained on ECN (`escape`, ~98% ACK-confirmed drains in verification).

---

## 3. Same-Cable Results (`rdma_rxe` KVM)

> **Repeat protocol and `Goodput / $`:** Every cell in Campaign 13 ran `n = 2` interleaved repetitions (`[rep 0, rep 1]`, reversing strategy order on `rep 1`). Tables list both the mean and `[rep 0, rep 1]`. `Goodput / $` divides wall-clock goodput (`Mbps`) by Uniform-Box CapEx relative to Leaf-Spine; for collectives, cells report both barrier time (`ms`) and goodput (`Mbps`).

### 3.1 Three-Way Comparison on `16` Racks, `64` Cables (`regular(16,8)` vs. `clos(16,4)`)

Comparing **Mesh `SPF-ECMP`**, **SprayPoint**, and **Leaf-Spine (`clos(16,4)`)** on the `16`-rack, `64`-cable tier separates routing gain from mesh-topology gain and marks where Clos still leads:

| Workload on `16` Racks, `64` Cables (`n = 2` `[r0, r1]`) | Mesh `SPF-ECMP` (`regular(16,8)`) | SprayPoint (`regular(16,8)`) | Leaf-Spine (`clos(16,4)`) | Interpretation |
| :--- | :--- | :--- | :--- | :--- |
| **Elephants, `4` static QPs** | `63.3 Mbps` `[64.7, 61.9]` | **`113.1 Mbps` `[116.2, 110.0]`** | `108.2 Mbps` `[98.8, 117.7]` | `+79%` non-overlapping routing gain over Mesh ECMP; overlaps Clos (`1.19×` goodput/`$`). |
| **Elephants, `1` static QP** | **`78.4 Mbps` `[78.7, 78.0]`** | `74.9 Mbps` `[73.7, 76.1]` | `68.7 Mbps` `[65.7, 71.8]` | `1`-hop mesh pairs edge `2`-hop Clos under either mesh policy (`1.24×` goodput/`$`). |
| **`MoE-8`, `8` QPs + escape** | **`1,224 ms` `[1,209, 1,238]`** (`162.4M`) | `1,249 ms` `[1,244, 1,254]` (`154.4M`) | `1,312 ms` `[1,311, 1,313]` (`149.2M`) | Mesh beats Clos under either routing policy (`0` overlap vs. Clos; `1.17×` SP goodput/`$`). |
| **Ring, `1` static QP** | `2,224 ms` `[2,519, 1,929]` (`108.3M`) | `2,001 ms` `[1,850, 2,152]` (`117.6M`) | **`1,896 ms` `[2,050, 1,742]`** (`123.2M`) | SprayPoint improves mean over Mesh ECMP (overlapping `n = 2`), Clos finishes first. |
| **Ring, `4` static QPs** | `3,942 ms` `[4,331, 3,552]` (`62.9M`) | `2,728 ms` `[2,735, 2,722]` (`88.2M`) | **`2,198 ms` `[2,315, 2,082]`** (`107.5M`) | SprayPoint cuts Mesh ECMP barrier by `31%`; Clos still finishes first (`0` overlap). |
| **Skewed shuffle, `4` static QPs** | `307.4 Mbps` `[343.1, 271.7]` | `314.7 Mbps` `[324.7, 304.8]` | **`331.7 Mbps` `[336.2, 327.2]`** | Clos holds a `5%` raw edge (`0.95×` raw; `1.08×` SP goodput/`$`). |
| **Skewed shuffle, `1` static / `8` esc.** | `286.9` `[305, 269]` / `241.7` `[254, 230]` | `271.4` `[300, 243]` / `241.5` `[222, 261]` | `271.8` `[262, 281]` / `225.5` `[243, 208]` | Overlapping `n = 2` repeats (`1.00×–1.07×` mean; `1.13×–1.22×` goodput/`$`). |
| **Mixed `64 KB` RPCs, `4` static QPs** | `149.3M` `[141, 158]`, `p99 193 ms` `[198, 187]` | **`174.3M`** `[159, 189]`, `p99 192 ms` `[184, 199]` | `167.1M` `[177, 158]`, `p99 188 ms` `[179, 197]` | SprayPoint lifts mixed goodput `+17%` over Mesh ECMP to match Clos (`1.18×` goodput/`$`). |

The three regimes separate directly:
- **Routing gain (`Elephants, 4 static QPs`):** SprayPoint lifts the 64-cable mesh from `[64.7, 61.9]` to `[116.2, 110.0] Mbps` (`+79%`), matching `clos(16,4)` (`[98.8, 117.7] Mbps`).
- **Mesh-topology gain (`MoE-8, 8 QPs`):** Both `Mesh ECMP` (`[1,209, 1,238] ms`) and `SprayPoint` (`[1,244, 1,254] ms`) finish ahead of `clos(16,4)` (`[1,311, 1,313] ms`).
- **Clos symmetry advantage (`Ring-AllReduce` and `4`-QP shuffles):** SprayPoint cuts `Mesh ECMP`’s `4`-QP ring barrier by `31%` (`3,942 → 2,728 ms`), while `clos(16,4)`’s dedicated 2-hop spines finish first (`2,198 ms`).

### 3.2 Synthetic `MoE-8 All-to-All` Across All 5 Same-Cable Tiers

> **Definition of `MoE-8` (`roce-moe-alltoall`):** `MoE-8` is our CPU-only synthetic skewed `All-to-All` proxy ([`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py), [`nix/flowlet/roce_bench.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/roce_bench.c)), not an external GPU benchmark such as `nccl-tests` or `DeepEP`: each host writes to `k = min(8, N - 1)` peers over `6` rounds (`80 KiB` to one of `4` fixed hot racks vs. `32 KiB` to `k - 1` cold peers), reporting slowest-flow `6`-round completion (`moe_barrier_ms`).

| Same-Cable Tier | Treatment | Leaf-Spine (`Clos`) | Mesh `SPF-ECMP` | SprayPoint (`adp`) | SP Goodput / `$` (Box) |
| :--- | :--- | :--- | :--- | :--- | ---: |
| **8 racks, 16 cables** | `8` QPs + esc. | `1,512 ms` `[1471, 1553]` (`59.6M`) | `1,197 ms` `[1245, 1149]` (`72.3M`) | **`1,129 ms` `[1060, 1198]`** (`74.6M`) | `1.47×` |
| **8 racks, 24 cables** | `4` static / `8` esc. | `1,450` `[1546, 1354]` / `1,166` `[1169, 1163]` | `1,160` `[1318, 1001]` / **`870` `[824, 915]`** | **`1,016` `[1026, 1006]`** / `881` `[820, 942]` | `1.66×` / `1.52×` |
| **16 racks, 32 cables** | `1` static / `4` static | `2,750` `[2660, 2839]` / `2,000` `[2071, 1929]` | **`2,141` `[2044, 2238]`** / `1,905` `[1990, 1820]` | `2,290` `[2233, 2346]` / **`1,851` `[1890, 1812]`** | `1.28×` / `1.14×` |
| **16 racks, 48 cables** | `1` static / `8` esc. | `2,082` `[1941, 2224]` / `1,462` `[1522, 1402]` | `2,190` `[2341, 2039]` / `1,506` `[1658, 1354]` | **`1,810` `[1639, 1982]`** / **`1,356` `[1255, 1457]`** | `1.28×` / `1.22×` |
| **16 racks, 64 cables** | `8` QPs + esc. | `1,312 ms` `[1311, 1313]` (`149.2M`) | **`1,224 ms` `[1209, 1238]`** (`162.4M`) | `1,249 ms` `[1244, 1,254]` (`154.4M`) | `1.17×` |

*(On sparse `16` racks / `32` cables at `8` QPs + escape, `Mesh ECMP` finishes in `1,587 ms` `[1,606, 1,568]`, `Clos` in `1,843 ms` `[1,802, 1,884]`, and `SprayPoint` overlaps `Clos` at `1,918 ms` `[1,841, 1,994]`.)*

**Fan-in qualification:** Because host-facing `veth` pairs are unshaped while fabric cables are shaped at `25 Mbit/s`, replacing `k` spine downlinks with `2k` direct mesh links doubles each rack switch’s fabric ingress ceiling (`2k × 25 Mbit/s` vs. `k × 25 Mbit/s`) during bursts toward hot expert racks. We treat this as a plausible mechanism rather than a proven single bottleneck because the harness integrates link utilization over the full `4.5 s` window (`0.27–0.73`), and on hardware with a `1 : 1` host-NIC-to-uplink ratio, receiver NIC serialization caps single-host fan-in earlier.

---

## 4. The Sparse-Mesh Ring Gap and Physical-Cycle Rank Ordering (`Campaign 13D`)

The flat mesh’s worst loss occurs on `16` racks, `32` cables (`regular(16,4)` vs. 2-spine `clos(16,2)`), where `clos(16,2)` wins `4`-QP shuffles (`290.5` vs. `210.1 Mbps`) and beats a wiring-blind `0 → 1 → 2 → … → 15` `Ring-AllReduce` by `1.3×–2.1×` (`2,225–2,673 ms` vs. `3,516–4,886 ms`). On a degree-4 mesh, sequential rank numbering sends most ring steps across 2–3 hops (`112–165 MB` of fabric hop work), and stock Layer-3 Ethernet `NCCL` does not discover multi-switch Hamiltonian cycles automatically.

To isolate rank order as a single variable, `physical-ring` (`campaign-13-physring-sp-*` in [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py)) kept the identical `regular(16,4)` (`seed = 1`) switches, cables, routing daemons, `25 Mbit/s` shaping, and `256 KB × 8` workload, changing only collective rank order to follow a verified 1-hop physical cable cycle:

```text
0 → 3 → 4 → 6 → 1 → 14 → 8 → 7 → 11 → 9 → 15 → 12 → 13 → 5 → 2 → 10 → 0
```

| Policy & QPs (`16` Racks, `32` Cables) | Wiring-Blind `0→1→…→15` (`[r0, r1]`, Hop Work) | 1-Hop `physical-ring` (`[r0, r1]`, Hop Work) | Same-Cable `clos(16,2)` (`[r0, r1]`) | Gap Closed / vs. `Clos` |
| :--- | :--- | :--- | :--- | :--- |
| **Mesh `SPF-ECMP`, `1` static QP** | `4,354 ms` `[4095, 4612]` (`58.2M`, `112 MB`) | `2,464 ms` `[2294, 2635]` (`97.0M`, `56 MB`) | **`2,225 ms` `[2041, 2409]`** (`107.8M`) | `89%` closed; Clos `11%` faster |
| **Mesh `SPF-ECMP`, `4` static QPs** | `3,516 ms` `[3695, 3338]` (`71.0M`, `136 MB`) | `2,855 ms` `[3038, 2672]` (`86.3M`, `67 MB`) | **`2,673 ms` `[2810, 2536]`** (`91.7M`) | `78%` closed; Clos `7%` faster |
| **SprayPoint, `4` QPs + escape** | `4,886 ms` `[4890, 4883]` (`50.3M`, `165 MB`) | `2,940 ms` `[2892, 2988]` (`81.9M`, `79 MB`) | **`2,318 ms` `[2349, 2287]`** (`102.3M`) | `76%` closed; Clos `27%` faster |
| **SprayPoint, `4` static QPs** | `4,782 ms` `[4966, 4599]` (`50.0M`, `152 MB`) | `2,954 ms` `[2777, 3130]` (`82.5M`, `76 MB`) | **`2,673 ms` `[2810, 2536]`** (`91.7M`) | `87%` closed; Clos `11%` faster |

1. **Fabric hop work dropped in half (`112 → 56 MB`, `136 → 67 MB`, `165 → 79 MB`, `152 → 76 MB`) and closed `76%–89%` of the barrier gap** (`0` overlap between blind and physical rings).
2. **`clos(16,2)` still held a `7%–27%` lead:** Unpaced `256 KB` `rdma_rxe` bursts into `64 KB` tail-drop queues incur ~`335` Go-Back-N NAKs even on a 1-hop static QP, and under `SprayPoint` (`2,940–2,954 ms` vs. `2,464–2,855 ms` on `SPF-ECMP`) burst utilization opens a small fraction of 2-hop neighbor detours (plus ~`470` ECN drain pauses on `4`-QP escape) on an already edge-disjoint cycle.

---

## 5. Secondary Comparisons: Equal Spend (`~$236k`) and the 4-Port Fat-Tree

### 5.1 Equal Uniform-Box Spend (`~$236k`)

Under Section 1’s Uniform-Box pricing (`$8k/switch + $1.6k/cable + $0.4k/host`), saving `3` spine boxes lets a 64-cable `regular(16,8)` pod (`$236.8k`) match a 48-cable, 3-spine `clos(16,3)` pod (`$235.2k`). The 64-cable SprayPoint pod leads on `4`-QP elephants (`113.1` vs. `105.9 Mbps`) and `MoE-8` `8`-QP escape (`1,249` vs. `1,462 ms`), overlaps on `1`-QP shuffles (`271.4` vs. `262.5 Mbps`) and `4`-QP mixed RPC `p99` (`191.6` vs. `188.4 ms`), and trails `clos(16,3)` on `4`-QP shuffles (`314.7` vs. `337.7 Mbps`) and `1`-QP rings (`2,001` vs. `1,684 ms`). Cheaper copper DACs favor buying extra mesh cables; expensive long-reach optics pull equal-spend back toward the same-cable comparison in Section 3.

### 5.2 4-Port 3-Tier Fat-Tree (`fat-tree k=4`) Under 1-Host-per-Rack-Switch

Two qualifications apply: (1) 8 hosts only require a 3-tier `20`-switch Fat-Tree under a `1`-host-per-rack-switch constraint (packing 2 hosts per leaf connects 8 hosts in a 6-switch 2-tier Clos); and (2) this comparison changes switch radix (`4` vs. `5` and `7` ports), cable count (`32` vs. `16` and `24`), and topology together while Uniform-Box prices `4`-, `5`-, and `7`-port switches identically (`$8k`). Under those assumptions, `8` 5-port (`regular(8,4)`) or 7-port (`regular(8,6)`) switches avoid 4-hop core hairpins:

| Workload (`8` Rack Switches, `n = 2` `[r0, r1]`) | 4-Port Fat-Tree (`20`×4p, `32` cables, `$214.4k`) | 5-Port SprayPoint (`8`×5p, `16` cables, `$92.8k`) | 7-Port SprayPoint (`8`×7p, `24` cables, `$105.6k`) |
| :--- | :--- | :--- | :--- |
| **`MoE-8`, `8` QPs + escape** | `1,864 ms` `[1732, 1997]` (`50.5M`) | `1,129 ms` `[1060, 1198]` (`74.6M`, `3.41×` / `$`) | **`881 ms` `[820, 942]`** (`92.2M`, `3.71×` / `$`) |
| **Skewed shuffle, `4` static QPs** | `83.3 Mbps` `[76.0, 90.6]` | `140.7 Mbps` `[118.3, 163.1]` (`3.90×` / `$`) | **`177.4 Mbps` `[178.2, 176.6]`** (`4.32×` / `$`) |
| **Mixed `64 KB` RPCs, `4` QPs + esc.** | `61.6M`, `p99 303.8 ms` `[302.5, 305.0]` | `100.9M`, `p99 257.6 ms` `[258.6, 256.7]` (`-15%`) | **`106.9M`, `p99 210.9 ms`** `[231.8, 190.0]` (`-31%`) |

All 16 Campaign 13 derivations (`campaign-13-isocost-*` and `campaign-13-physring-*` in [`flake.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/flake.nix)), [`scripts/run-local-c13.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-local-c13.sh), and full cell tables ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)) live in the repository. [Part 13](13-loop-free-multipath-a-la-carte.md) steps back to formalize the 1-bit `Spray -> Pointing` architecture that unifies Parts 1–12—and isolates the three open cracks that launch Parts 14–16.

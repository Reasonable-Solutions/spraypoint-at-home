# Part 12: Same Cables, Zero Spines — Leaf-Spine vs. SprayPoint in Linux Software RoCEv2

*Part 12 of [SprayPoint at Home](./). Previous: [Part 11: RoCEv2 on Flat Expanders](11-rocev2-on-expanders.md). Next: [Part 13: Loop-Free Multipath à la Carte](13-loop-free-multipath-a-la-carte.md).*

When you show [Part 11](11-rocev2-on-expanders.md) to a working datacenter network engineer, you almost always get two blunt questions—usually in this exact order:

1. *"Wait... how does your packet segmentation and reassembly layer work?"*
   **(Short answer: there isn't one. Instead of spraying individual packets and reassembling them at the receiver, each RDMA connection stays on one path at a time and drains in-flight packets before moving.)**
2. *"Okay, neat trick—but why wouldn't I just build a normal Leaf-Spine (Clos) network? What happens when you wire both networks with the **same cables**?"*

For **Campaign 13** (`16` virtual-machine campaigns, `832` measurement cells), we stripped away the internal routing jargon and ran that exact comparison on `8`-rack and `16`-rack pods across heavy elephant transfers, skewed cluster shuffles, mixed `64 KB` RPCs, `Ring-AllReduce`, and a synthetic skewed `All-to-All` proxy inspired by **Mixture-of-Experts (`MoE`)** LLM token routing (`MoE-8`).

**Scope up front — Linux software RoCEv2 (`rdma_rxe`) in KVM:** Every measurement in this post comes from **Linux `7.3.7`’s software RoCEv2 driver (`rdma_rxe`) inside NixOS KVM virtual machines**:
- **Switch-to-switch fabric links** are shaped at **`25 Mbit/s`** with `1 ms` per-hop delay, `64 KB` tail-drop `tbf` buffers, and `1 ms` `fq_codel` ECN marking.
- **Host-to-rack-switch links** are **unshaped `veth` pairs** (modeling an aggregate multi-NIC rack attachment faster than any single `25 Mbit/s` fabric cable, rather than a `1 : 1` single-NIC bottleneck).
- That setup tests the Linux kernel’s strict in-order IBTA Reliable Connection (`RC`) sequence check and Go-Back-N state machine—**not** physical RDMA NIC silicon, hardware DCQCN rate limiters, PFC, or modern NIC hardware out-of-order placement (ConnectX-7 DDP / Ultra Ethernet).

We also keep **same cables** (our primary, price-independent comparison) strictly separate from **illustrative dollar CapEx** and **multi-tier Fat-Tree** comparisons (which depend on unit-price and pod-attachment assumptions, and appear at the end in Section 5).

---

## 1. The Same-Cable Hardware Math: Where Do the Cables Go?

Picture **16 server racks** (one host namespace per rack switch) and a fixed pile of **64 fabric cables** (`128` optical transceivers).

```text
  OPTION A: 2-Tier Leaf-Spine (Clos)            OPTION B: Flat SprayPoint (Direct-Connect)
  ==================================            ==========================================
     [Spine 1] [Spine 2] [Spine 3] [Spine 4]          (0 Spine Switches — 4 fewer boxes!)
         |   \     |     /   |     /   |
         |    \  64 Cables  /     /    |                 64 Exact Same Cables
         |     \   |   /   /     /     |             wired directly rack-to-rack
     [Rack 1] [Rack 2]  ...  [Rack 16]             [Rack 1] <===> [Rack 2] ... [Rack 16]

   • 20 switches (16 leaf + 4 16-port spines)    • 16 switches (16 rack + 0 spines)
   • 64 cables (128 optics), 144 active ports    • 64 cables (128 optics), 144 active ports
   • 4 fabric uplinks per rack (5p per leaf)     • 8 fabric links per rack (9p per switch)
   • Every rack-to-rack trip is 2 hops           • Over half (53%) of racks are 1 hop apart!
```

In Leaf-Spine, half of all cable ends plug into spine switches that have zero servers attached to them, so `64` cables only give each of the `16` racks **`4` uplinks**. When you remove the `4` spine switches and wire those exact same `64` cables directly between rack switches, *both* ends of every cable land on a server rack—giving every rack **`8` fabric links** (`2×` the rack-facing fabric capacity ceiling), connecting **`53%` of rack pairs in `1` hop** instead of `2`, and using `4` fewer switch boxes for the exact same `144` active ports (`16` host ports + `128` fabric ports).

Alongside the exact physical counts, the table below lists two illustrative 400G reference cost models (**Modular:** `$2.0k/switch + $0.4k/active-port + $1.6k/fabric-cable + $0.4k/host-DAC`; **Uniform-Box:** `$8.0k/switch + $1.6k/fabric-cable + $0.4k/host-DAC`). Every rack switch count includes **`1` host port** plus its fabric ports:

| Tier (`Hosts / Cables`) | Network Design | Switches (Spines) | Ports Used per Switch | Cables (`2×` Optics) | Active Ports | Modular Cost | Uniform-Box Cost |
| :--- | :--- | ---: | :--- | ---: | ---: | ---: | ---: |
| **8 racks, 16 cables** | **SprayPoint (`deg 4`)** | **8 (0)** | **5 ports** (`1` host + `4` fab) | 16 (32) | 40 | **`$60.8k`** | **`$92.8k`** |
| **8 racks, 16 cables** | Leaf-Spine (`2` spines) | 10 (2) | `3`p leaf / `8`p spine | 16 (32) | 40 | `$64.8k` | `$108.8k` |
| **8 racks, 24 cables** | **SprayPoint (`deg 6`)** | **8 (0)** | **7 ports** (`1` host + `6` fab) | 24 (48) | 56 | **`$80.0k`** | **`$105.6k`** |
| **8 racks, 24 cables** | Leaf-Spine (`3` spines) | 11 (3) | `4`p leaf / `8`p spine | 24 (48) | 56 | `$86.0k` | `$129.6k` |
| **8 racks, 4-port Fat-Tree** | 3-Tier Fat-Tree (`k=4`) | 20 (12) | **4 ports** (`3`p edge, `4`p agg/core) | 32 (64) | 72 | `$123.2k` | `$214.4k` |
| **16 racks, 32 cables** | **SprayPoint (`deg 4`)** | **16 (0)** | **5 ports** (`1` host + `4` fab) | 32 (64) | 80 | **`$121.6k`** | **`$185.6k`** |
| **16 racks, 32 cables** | Leaf-Spine (`2` spines) | 18 (2) | `3`p leaf / `16`p spine | 32 (64) | 80 | `$125.6k` | `$201.6k` |
| **16 racks, 48 cables** | **SprayPoint (`deg 6`)** | **16 (0)** | **7 ports** (`1` host + `6` fab) | 48 (96) | 112 | **`$160.0k`** | **`$211.2k`** |
| **16 racks, 48 cables** | Leaf-Spine (`3` spines) | 19 (3) | `4`p leaf / `16`p spine | 48 (96) | 112 | `$166.0k` | `$235.2k` |
| **16 racks, 64 cables** | **SprayPoint (`deg 8`)** | **16 (0)** | **9 ports** (`1` host + `8` fab) | 64 (128) | 144 | **`$198.4k`** | **`$236.8k`** |
| **16 racks, 64 cables** | Leaf-Spine (`4` spines) | 20 (4) | `5`p leaf / `16`p spine | 64 (128) | 144 | `$206.4k` | `$268.8k` |

---

## 2. Why Flat Meshes Struggle With Software RoCEv2 (And How We Avoid Reassembly)

In our Linux `rdma_rxe` KVM tests, standard off-the-shelf routing hits two opposite failure modes on a flat mesh:

1. **Shortest-Path Routing (`SPF-ECMP`) starves the extra links:**
   In Leaf-Spine, all `4` spines tie at `2` hops, so standard ECMP spreads connections across all `4` uplinks. On a flat mesh, two neighboring racks only have **one** `1`-hop cable between them; alternate routes via neighbors take `2` hops. Shortest-path routing ignores `2`-hop paths—so even `4` or `8` parallel RDMA connections pile onto that single direct cable while `7` other cables sit idle.
2. **Per-packet spraying triggers Go-Back-N storms in strict in-order `rdma_rxe`:**
   If a host sprays individual packets of one RDMA connection across `1`-hop and `2`-hop paths simultaneously, `1`-hop packets overtake `2`-hop packets. In **Linux software `rdma_rxe`**—which enforces strict sequential arrival (`BTH.PSN`) with Go-Back-N recovery and has no hardware out-of-order placement—per-packet spraying collapsed single-connection throughput by **`91%–99%`** (`1.0–7.5 Mbps` vs. `73–85 Mbps` pinned in [Part 11](11-rocev2-on-expanders.md)). *(Hardware NICs with out-of-order placement silicon, such as ConnectX-7 DDP or UEC transports, are designed specifically to absorb out-of-order spray in hardware.)*

SprayPoint sidesteps both traps in software RoCEv2 using two standard pieces:
- **Switches install loop-free weighted detours:** Each Linux router allows a neighbor detour on hop 1 and enforces strict shortest paths thereafter (`0` loops). At rest or under uniform load, weights strongly favor shortest paths (pruning sub-quantum detours completely out of the table); when a link saturates locally, that switch shifts weight onto `2`-hop detours every `100 ms` from local port byte counters alone.
- **Hosts use `4–8` connections and drain before path changes:** In **`static` mode**, each Queue Pair (QP) stays pinned to one hashed path. In **`escape` mode**, when switches mark **ECN** congestion bits, a host `tc` eBPF filter holds new packets on that QP until its in-flight sequence numbers are ACKed (`~98%` ACK-confirmed drains in verification, cutting `rdma_rxe` sequence-error NAKs by `~91%` relative to blind flowlet switching—though drain timeouts and `64 KB` tail drops still cause occasional Go-Back-N retransmissions) before moving it to a new UDP source port.

---

## 3. Same-Cable Results in Linux Software RoCEv2 (`rdma_rxe` KVM)

> **Repeat protocol & how `Goodput / $` is computed:** Every cell in Campaign 13 ran **`n = 2` interleaved repetitions** (`[rep 0, rep 1]`; on expander VMs, `rep 0` runs `SprayPoint` then `Mesh ECMP` and `rep 1` reverses the order). In the tables below, we show both the `2`-rep mean and **`[rep 0, rep 1]`** so you can immediately distinguish large, non-overlapping separations from `4%–7%` finishes within `n = 2` run-to-run spread.
>
> Every `Goodput / $` ratio divides **measured wall-clock goodput (`Mbps`)** by Uniform-Box CapEx:
> $$\text{Goodput / \$ ratio} = \frac{\text{SprayPoint Goodput (Mbps)} / \text{SprayPoint Box Cost}}{\text{Leaf-Spine Goodput (Mbps)} / \text{Leaf-Spine Box Cost}}$$
> For collectives, cells list **both** barrier time (`ms`) and measured goodput (`Mbps`). Note that inverse barrier time per dollar can differ slightly because `goodput` divides payload bytes by full cell wall time; e.g., in Row 1 of Section 3.2 (`8h / 16L MoE`), goodput per dollar is `(74.6 / 92.8) ÷ (59.6 / 108.8) = 1.47×`, whereas inverse barrier time per dollar is `(1512 / 1129) × (108.8 / 92.8) = 1.57×`.

### 3.1 Centerpiece: Three-Way Same-Cable Comparison on `16` Racks, `64` Cables

Putting **Mesh `SPF-ECMP`**, **SprayPoint**, and **Same-Cable Leaf-Spine (`clos(16,4)`)** side by side on the `16`-rack, `64`-cable tier (`regular(16,8)` vs. `clos(16,4)`) separates **routing gain** from **mesh-topology gain** and marks the **boundary** where Clos still leads:

| Workload on `16` Racks, `64` Cables (`n = 2` `[r0, r1]`) | Mesh `SPF-ECMP` (`regular(16,8)`) | SprayPoint (`regular(16,8)`) | Leaf-Spine (`clos(16,4)`) | What the Result Supports |
| :--- | :--- | :--- | :--- | :--- |
| **Elephants, `4` static QPs** | `63.3 Mbps` `[64.7, 61.9]` | **`113.1 Mbps` `[116.2, 110.0]`** | `108.2 Mbps` `[98.8, 117.7]` | **Isolates a `+79%` non-overlapping routing gain** over ECMP on the same mesh; SprayPoint and Clos overlap across `n = 2` repeats (`1.19×` goodput/`$`). |
| **Elephants, `1` static QP** | **`78.4 Mbps` `[78.7, 78.0]`** | `74.9 Mbps` `[73.7, 76.1]` | `68.7 Mbps` `[65.7, 71.8]` | At `8` links/rack, `1`-hop mesh pairs edge `2`-hop Clos under either mesh policy (`1.24×` goodput/`$`). |
| **`MoE-8`, `8` QPs + escape** | **`1,224 ms` `[1,209, 1,238]`** (`162.4M`) | **`1,249 ms` `[1,244, 1,254]`** (`154.4M`) | `1,312 ms` `[1,311, 1,313]` (`149.2M`) | **The mesh beats Clos under either routing policy** (`0` overlap vs. Clos); Mesh ECMP has the lowest observed barrier (`1.17×` SP goodput/`$`). |
| **Ring, `1` static QP** | `2,224 ms` `[2,519, 1,929]` (`108.3M`) | `2,001 ms` `[1,850, 2,152]` (`117.6M`) | **`1,896 ms` `[2,050, 1,742]`** (`123.2M`) | SprayPoint improves the mean over Mesh ECMP (with `n = 2` overlap), **but Clos finishes first** (`1.08×` SP goodput/`$`). |
| **Ring, `4` static QPs** | `3,942 ms` `[4,331, 3,552]` (`62.9M`) | `2,728 ms` `[2,735, 2,722]` (`88.2M`) | **`2,198 ms` `[2,315, 2,082]`** (`107.5M`) | Clear non-overlapping claim boundary: SprayPoint cuts Mesh ECMP’s barrier by `31%`, **and Clos still finishes first**. |
| **Skewed shuffle, `4` static QPs** | `307.4 Mbps` `[343.1, 271.7]` | `314.7 Mbps` `[324.7, 304.8]` | **`331.7 Mbps` `[336.2, 327.2]`** | Clos holds a tight `5%` raw edge (`0.95×` raw; `1.08×` SP goodput/`$`). |
| **Skewed shuffle, `1` static / `8` esc.** | `286.9` `[305, 269]` / `241.7` `[254, 230]` | `271.4` `[300, 243]` / `241.5` `[222, 261]` | `271.8` `[262, 281]` / `225.5` `[243, 208]` | Overlapping `n = 2` repeats (`1.00×`–`1.07×` mean; `1.13×`–`1.22×` goodput/`$`). |
| **Mixed `64 KB` RPCs, `4` static QPs** | `149.3M` `[141, 158]`, `p99 193 ms` `[198, 187]` | `174.3M` `[159, 189]`, `p99 192 ms` `[184, 199]` | `167.1M` `[177, 158]`, `p99 188 ms` `[179, 197]` | SprayPoint lifts mixed goodput `+17%` over Mesh ECMP to match Clos with overlapping `p99` (`1.18×` goodput/`$`). |

Notice how cleanly those three regimes separate:
- **Where SprayPoint’s routing does the heavy lifting (`Elephants, 4 static QPs`):** Plain `SPF-ECMP` on the mesh strands multi-QP pairs on single links (`[64.7, 61.9] Mbps`); SprayPoint jumps to **`[116.2, 110.0] Mbps` (`+79%`)**, bringing the flat mesh into the same band as `clos(16,4)` (`[98.8, 117.7] Mbps`).
- **Where the flat mesh topology itself wins (`MoE-8, 8 QPs`):** Both `Mesh ECMP` (`[1,209, 1,238] ms`) and `SprayPoint` (`[1,244, 1,254] ms`) finish ahead of `clos(16,4)` (`[1,311, 1,313] ms`).
- **Where `clos(16,4)` still finishes first (`Ring-AllReduce` and `4`-QP shuffles):** SprayPoint substantially improves `4`-QP rings over `Mesh ECMP` (`2,728` vs. `3,942 ms`), but uniform `2`-hop spine symmetry keeps `clos(16,4)` ahead (`2,198 ms`).

### 3.2 Synthetic `MoE-8 All-to-All` Across All 5 Same-Cable Tiers (And Qualifying the Fan-In Hypothesis)

> **What `"MoE-8"` is (and isn't):** **Mixture of Experts (`MoE`)** is the sparse neural-network design behind modern models like DeepSeek-V3 and Mixtral, where different racks host specialist "expert" sub-networks and every batch triggers a skewed `All-to-All` token shuffle toward popular ("hot") experts instead of a neat `Ring-AllReduce` circle. **`MoE-8` (`roce-moe-alltoall`) is our own CPU-only synthetic proxy** ([`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py), [`nix/flowlet/roce_bench.c`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/flowlet/roce_bench.c))—not an external GPU suite like `nccl-tests` or `DeepEP`: each host writes to `k = min(8, N - 1)` peers over `6` rounds (`80 KiB` to one of `4` fixed hot racks vs. `32 KiB` to `k - 1` strided cold peers), synchronized per sender host at the end of each round (`moe_barrier_ms` = slowest flow's `6`-round completion, without a cross-host dispatch$\to$compute$\to$combine barrier).

Across all five same-cable tiers (`n = 2` `[r0, r1]` barriers below), the flat mesh achieves a lower observed `MoE-8` barrier than same-cable Leaf-Spine:

| Same-Cable Tier | Treatment | Leaf-Spine (`Clos`) | Mesh `SPF-ECMP` | SprayPoint (`adp`) | SP Goodput / `$` (Box) |
| :--- | :--- | :--- | :--- | :--- | ---: |
| **8 racks, 16 cables** | `8` QPs + esc. | `1,512 ms` `[1471, 1553]` (`59.6M`) | `1,197 ms` `[1245, 1149]` (`72.3M`) | **`1,129 ms` `[1060, 1198]`** (`74.6M`) | **`1.47×` / `$`** |
| **8 racks, 24 cables** | `4` static / `8` esc. | `1,450` `[1546, 1354]` (`60.7M`) / `1,166` `[1169, 1163]` (`74.2M`) | `1,160` `[1318, 1001]` (`76.6M`) / **`870` `[824, 915]`** (`93.8M`) | **`1,016` `[1026, 1006]`** (`82.0M`) / `881` `[820, 942]` (`92.2M`) | **`1.66×` / `1.52×` / `$`** |
| **16 racks, 32 cables** | `1` static / `4` static | `2,750` `[2660, 2839]` (`78.8M`) / `2,000` `[2071, 1929]` (`104.9M`) | **`2,141` `[2044, 2238]`** (`98.8M`) / `1,905` `[1990, 1820]` (`108.7M`) | `2,290` `[2233, 2346]` (`93.0M`) / **`1,851` `[1890, 1812]`** (`110.0M`) | **`1.28×` / `1.14×` / `$`** |
| **16 racks, 48 cables** | `1` static / `8` esc. | `2,082` `[1941, 2224]` (`100.8M`) / `1,462` `[1522, 1402]` (`135.5M`) | `2,190` `[2341, 2039]` (`96.1M`) / `1,506` `[1658, 1354]` (`135.7M`) | **`1,810` `[1639, 1982]`** (`116.0M`) / **`1,356` `[1255, 1457]`** (`148.0M`) | **`1.28×` / `1.22×` / `$`** |
| **16 racks, 64 cables** | `8` QPs + esc. | `1,312 ms` `[1311, 1313]` (`149.2M`) | **`1,224 ms` `[1209, 1238]`** (`162.4M`) | `1,249 ms` `[1244, 1254]` (`154.4M`) | **`1.17×` / `$`** |

*(Completeness note on sparse `16` racks / `32` cables at `8` QPs + escape: `Mesh ECMP` achieves the lowest barrier at `1,587 ms` `[1,606, 1,568]`, `Clos` gets `1,843 ms` `[1,802, 1,884]`, and `SprayPoint` overlaps `Clos` at `1,918 ms` `[1,841, 1,994]`.)*

**Why does the flat mesh help `MoE-8` under *both* `Mesh ECMP` and `SprayPoint`? A plausible fan-in explanation:** Because each rack’s host-facing `veth` is unshaped while switch-to-switch fabric links are shaped at `25 Mbit/s`, replacing `k` spine downlinks with `2k` direct mesh links doubles each rack switch’s **fabric ingress capacity ceiling** (`2k × 25 Mbit/s` vs. `k × 25 Mbit/s`) when multiple peers burst toward a popular expert rack. We call this a *plausible explanation* rather than a proven single bottleneck because our harness records link utilization integrated over the full `4.5 s` cell window (`0.27–0.73`), rather than sub-round queue traces proving the Clos downlinks stayed pinned at `100%` while the host port sat idle—and on real hardware where host NIC bandwidth matches ToR uplink bandwidth `1 : 1`, receiver NIC serialization would cap single-host fan-in sooner.

---

## 4. The Sparse-Mesh Catch — And Changing Only the Ring Order (`Campaign 13D`)

The sharpest loss for the flat mesh happens on the sparsest `16`-rack tier: **`16` racks, `32` cables** (`regular(16,4)`, `4` fabric links/rack vs. `clos(16,2)` with two `16`-port spines). There, `clos(16,2)` wins `4`-QP skewed shuffles (`290.5 Mbps` `[300.3, 280.8]` vs. `210.1 Mbps` `[205.4, 214.8]`) and beats a **wiring-blind `0 → 1 → 2 → … → 15` `Ring-AllReduce`** by `1.3×–2.1×` (`2,225–2,673 ms` vs. `3,516–4,886 ms`).

That failure came with a concrete, testable diagnosis:
- Two `16`-port spines guarantee that *every* consecutive host ID pair `(i, i + 1)` is `2` fabric hops apart.
- On a `16`-rack mesh with only `4` cables per rack, numbering the ring `0 → 1 → 2 → … → 15` without consulting the cable map sends most ring steps across `2` to `3` fabric hops, inflating total fabric traffic (`112–165 MB` of fabric hop work across the `8` rounds) and colliding ring steps on shared transit links.
- Over standard Layer-3 Ethernet, stock `NCCL` does **not** automatically discover multi-switch expander Hamiltonian cycles on its own; an orchestrator or topology plugin has to pass explicit rank ordering.

### The Single-Variable Experiment: Re-Ordering Ranks Along Physical `1`-Hop Cables

To test that diagnosis directly rather than waving our hands at "topology-aware rings," we added `physical-ring` (`campaign-13-physring-sp-*`) to [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py). We kept the **exact same `regular(16,4)` (`seed = 1`) switches, cables, routing daemons, `25 Mbit/s` shaping, and `256 KB × 8` `rdma_rxe` ring workload**, and changed **only** the collective rank order to walk a verified `1`-hop physical cycle of the switch graph:

```text
0 → 3 → 4 → 6 → 1 → 14 → 8 → 7 → 11 → 9 → 15 → 12 → 13 → 5 → 2 → 10 → 0
```

Running wiring-blind `ring` and `1`-hop `physical-ring` interleaved (`n = 2` `[r0, r1]` repeats) inside the same KVM VM produced a textbook experimental check:

| Policy & QPs (`16` Racks, `32` Cables) | Wiring-Blind `0→1→…→15` (`[r0, r1]`, Hop Work) | Measured 1-Hop `physical-ring` (`[r0, r1]`, Hop Work) | Same-Cable `clos(16,2)` (`[r0, r1]`) | Gap Closed / vs. `Clos` |
| :--- | :--- | :--- | :--- | :--- |
| **Mesh `SPF-ECMP`, `1` static QP** | `4,354 ms` `[4095, 4612]` (`58.2M`, `112 MB`) | **`2,464 ms` `[2294, 2635]`** (`97.0M`, **`56 MB`**) | `2,225 ms` `[2041, 2409]` (`107.8M`) | **`89%` of gap closed**; Clos `11%` faster (`+11%` time) |
| **Mesh `SPF-ECMP`, `4` static QPs** | `3,516 ms` `[3695, 3338]` (`71.0M`, `136 MB`) | **`2,855 ms` `[3038, 2672]`** (`86.3M`, **`67 MB`**) | `2,673 ms` `[2810, 2536]` (`91.7M`) | **`78%` of gap closed**; Clos `7%` faster (`1.02×` SP-box goodput/`$`) |
| **SprayPoint, `4` QPs + escape** | `4,886 ms` `[4890, 4883]` (`50.3M`, `165 MB`) | **`2,940 ms` `[2892, 2988]`** (`81.9M`, **`79 MB`**) | `2,318 ms` `[2349, 2287]` (`102.3M`) | **`76%` of gap closed**; Clos `27%` faster (`+27%` time) |
| **SprayPoint, `4` static QPs** | `4,782 ms` `[4966, 4599]` (`50.0M`, `152 MB`) | **`2,954 ms` `[2777, 3130]`** (`82.5M`, **`76 MB`**) | `2,673 ms` `[2810, 2536]` (`91.7M`) | **`87%` of gap closed**; Clos `11%` faster (`+11%` time) |

Look at both halves of what happened when *only* the rank order changed:

1. **Measured fabric hop work dropped in half (`112 → 56 MB`, `136 → 67 MB`, `165 → 79 MB`, `152 → 76 MB`) and closed `76%–89%` of the original barrier-time gap** (`0` overlap between blind and physical rings across repeats). Multi-hop ring routing really was the dominant penalty on the sparse mesh.
2. **Yet `clos(16,2)` still retained a `7%–27%` lead** (`2,464` vs. `2,225 ms` on `1` static QP; `2,855–2,954` vs. `2,673 ms` on `4` static QPs; and `2,940` vs. `2,318 ms`—`27%` longer—on `4`-QP escape). Why doesn't a `1`-hop cycle beat `2`-hop `clos(16,2)` in `rdma_rxe`? Two reasons show up directly in the counters: first, `256 KB` unpaced `rdma_rxe` bursts into `64 KB` tail-drop queues still incur ~`335` Go-Back-N sequence NAKs per run even on a `1`-hop static QP; second, under `SprayPoint` (`2,940–2,954 ms` vs. `2,464–2,855 ms` on `SPF-ECMP`), sustained burst utilization causes routers to open a small share of `2`-hop neighbor paths (plus `~470` ECN drain pauses on `4`-QP escape), creating mild cross-step contention on an already edge-disjoint cycle.

---

## 5. Secondary Comparisons: Equal Spend (`~$236k`) & the 4-Port Fat-Tree

Both comparisons below change more than topology alone, so treat them as secondary context rather than the primary benchmark:

### 5.1 Roughly the Same Spend (`~$236k` Under Illustrative Uniform-Box Pricing)

Under the Uniform-Box price assumptions in Section 1 (`$8k/switch + $1.6k/cable + $0.4k/host`), saving `3` spine boxes lets a **64-cable `regular(16,8)` pod (`$236.8k`)** match the sticker price of a **48-cable, 3-spine `clos(16,3)` pod (`$235.2k`)**. Between those two builds, the 64-cable SprayPoint pod leads on `4`-QP elephants (`113.1` `[116.2, 110.0]` vs. `105.9 Mbps` `[104.6, 107.3]`) and `MoE-8` `8`-QP escape (`1,249 ms` `[1,244, 1,254]` vs. `1,462 ms` `[1,522, 1,402]`), while overlapping on `1`-QP shuffles (`271.4` vs. `262.5 Mbps`) and `4`-QP mixed RPC `p99` (`191.6` vs. `188.4 ms`; `clos(16,3)` still leads `4`-QP shuffles `337.7` vs. `314.7 Mbps` and `1`-QP rings `1,684` vs. `2,001 ms`).

**Price-sensitivity caveat:** Cheaper short-reach copper DACs or LPO optics let `3–4` saved spine switches buy *more* extra cables per rack; pricier long-reach optics buy *fewer* extra cables and pull equal-spend back toward the **same-cable** comparison in Section 3.

### 5.2 Against a 4-Port 3-Tier Fat-Tree (`fat-tree k=4`) Under One-Host-per-Rack-Switch

Note two important qualifications before reading the multipliers below:
1. **Eight hosts alone do not force a 3-tier Fat-Tree with 4-port switches** (a 2-tier Clos packing `2` hosts + `2` uplinks onto each of `4` leaf switches + `2` spines connects `8` hosts in just `6` switches). What forces a 3rd tier (`20` 4-port switches, `32` fabric cables) here is **our `1`-host-per-rack-switch pod assumption**, where `8` separate edge switches exceed a `4`-port spine’s radix.
2. **This comparison varies switch radix (`4` ports vs. `5` and `7` ports), cable count (`32` vs. `16` and `24`), and topology together**, and the Uniform-Box model prices `4`-, `5`-, and `7`-port boxes identically (`$8k`).

Under that `1`-host-per-rack-switch constraint, stepping from `20` **4-port** switches (`fat-tree k=4`, `32` cables, `$214.4k` box) to `8` **5-port** switches (`regular(8,4)`, `16` cables, `$92.8k` box) or `8` **7-port** switches (`regular(8,6)`, `24` cables, `$105.6k` box) avoids `4`-hop core hairpins:

| Workload (`8` Rack Switches, `n = 2` `[r0, r1]`) | 4-Port Fat-Tree (`20`×4p, `32` cables, `$214.4k`) | 5-Port SprayPoint (`8`×5p, `16` cables, `$92.8k`) | 7-Port SprayPoint (`8`×7p, `24` cables, `$105.6k`) |
| :--- | :--- | :--- | :--- |
| **`MoE-8`, `8` QPs + escape** | `1,864 ms` `[1732, 1997]` (`50.5M`) | **`1,129 ms` `[1060, 1198]`** (`74.6M`, `3.41×` goodput/`$`) | **`881 ms` `[820, 942]`** (`92.2M`, `3.71×` goodput/`$`) |
| **Skewed shuffle, `4` static QPs** | `83.3 Mbps` `[76.0, 90.6]` | **`140.7 Mbps` `[118.3, 163.1]`** (`3.90×` goodput/`$`) | **`177.4 Mbps` `[178.2, 176.6]`** (`4.32×` goodput/`$`) |
| **Mixed `64 KB` RPCs, `4` QPs + esc.** | `61.6M` `[60.1, 63.0]`, `p99 303.8 ms` `[302.5, 305.0]` | **`100.9M` `[99.7, 102.0]`, `p99 257.6 ms` `[258.6, 256.7]`** (`-15%` `p99`) | **`106.9M` `[108.0, 105.7]`, `p99 210.9 ms` `[231.8, 190.0]`** (`-31%` `p99`) |

---

## Summary of What the `rdma_rxe` KVM Runs Support

- **Routing gain vs. topology gain vs. Clos boundary (`16` racks, `64` cables):** On the same 64-cable mesh, SprayPoint lifts `4`-QP elephant throughput by **`+79%` over `SPF-ECMP`** (`113.1` `[116.2, 110.0]` vs. `63.3 Mbps` `[64.7, 61.9]`) into parity with `clos(16,4)` (`108.2` `[98.8, 117.7]`); on `MoE-8` (`8` QPs), **the flat mesh beats `clos(16,4)` under either routing policy** (`1,224` and `1,249 ms` vs. `1,312 ms`); on `Ring-AllReduce` and `4`-QP shuffles, SprayPoint improves over `Mesh ECMP` (`-31%` `4`-QP ring barrier), **while `clos(16,4)` still finishes first**.
- **Sparse `32`-cable ring (`regular(16,4)` vs. `clos(16,2)`):** Changing *only* the collective rank order from `0→1→…→15` to a verified `1`-hop physical cable cycle (`0→3→4→…→10→0`) cuts measured fabric hop work roughly in half across all four tested configurations and **closes `76%–89%` of the original barrier-time gap**—while `clos(16,2)` retains a **`7%–27%` lead** (`2,464–2,954 ms` vs. `2,225–2,673 ms`).
- **Next boundary to test:** Physical RoCEv2 NICs (hardware DCQCN rate control, line-rate host-to-ToR port ratios, and hardware out-of-order placement) on real switch silicon.

All 16 Campaign 13 VM derivations (`campaign-13-isocost-*` and `campaign-13-physring-*` in [`flake.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/flake.nix)), the local runner ([`scripts/run-local-c13.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-local-c13.sh)), and the full tables ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)) live in the repository.

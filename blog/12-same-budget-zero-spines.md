# Part 12: Same Cables, Zero Spines — Leaf-Spine vs. SprayPoint in Linux Software RoCEv2

*Part 12 of [SprayPoint at Home](./). Previous: [Part 11: RoCEv2 on Flat Expanders](11-rocev2-on-expanders.md).*

When you show [Part 11](11-rocev2-on-expanders.md) to a working datacenter network engineer, you almost always get two blunt questions—usually in this exact order:

1. *"Wait... how does your packet segmentation and reassembly layer work?"*
   **(Short answer: there isn't one. Instead of spraying individual packets and reassembling them at the receiver, each RDMA connection stays on one path at a time and drains in-flight packets before moving.)**
2. *"Okay, neat trick—but why wouldn't I just build a normal Leaf-Spine (Clos) network? What happens when you wire both networks with the **same cables**?"*

That second question is the right test. So for **Campaign 13** (`16` virtual-machine campaigns, `832` runs), we stripped away the internal routing jargon and compared classic Leaf-Spine and 4-port Fat-Tree networks directly against flat SprayPoint networks on `8` and `16` hosts.

**Scope up front — Linux software RoCEv2 (`rdma_rxe`) in KVM:** Every measurement in this post comes from **Linux `7.3.7`’s software RoCEv2 driver (`rdma_rxe`) running inside NixOS KVM virtual machines** over `tc`-shaped virtual links (`25 Mbit/s`, `1 ms` per-hop delay, `64 KB` tail-drop buffers, and `1 ms` `fq_codel` ECN marking). That setup exercises the real Linux kernel IBTA Reliable Connection (`RC`) sequence check and Go-Back-N retransmission state machine, **not** physical RDMA NIC silicon, hardware DCQCN rate limiters, Priority Flow Control (PFC), or modern NIC hardware out-of-order placement (such as ConnectX-7 DDP or Ultra Ethernet).

We also keep **two comparisons strictly separate**:

1. **Same cables (primary, price-independent):** Wiring `8` or `16` racks with the **exact same number of fabric cables, optical transceivers, and active switch ports**—no price assumptions required.
2. **Illustrative dollar CapEx (secondary, price-dependent):** Applying a simple 400G reference price list to see what the spine-switch savings look like in dollars—and noting how cheaper copper DACs vs. pricier long-reach optics change what each side can buy.

---

## 1. The Same-Cable Hardware Math: Where Do the Cables Go?

Picture **16 server racks** and a fixed pile of **64 fabric cables** (`128` optical transceivers).

How can you wire those 16 racks together?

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

Look at what happens physically when you remove the 4 spine switches and plug those **exact same 64 cables** directly between the 16 rack switches:

- **Identical cables, optics, and active port count—fewer switch boxes:** Both networks use `64` fabric cables, `128` transceivers, and `144` active switch ports (`16` host ports + `128` fabric ports), but the flat network eliminates all `4` spine switches.
- **Every rack gets `2×` the fabric links (`8` instead of `4`):** In Leaf-Spine, half of all cable ends terminate on spine switches that host zero servers, leaving only `4` uplinks per rack (`5` ports per leaf switch including the host port, paired with `16`-port spines). Wiring racks directly to racks lands *both* ends of every cable on a server rack—giving each rack **`8` fabric links** (`9` ports per rack switch including the host port).
- **Shorter average paths:** Instead of sending every rack-to-rack packet `2` hops through a spine, **`53%` of rack pairs at 64 cables are `1` hop directly connected** (and `86%` on an 8-rack, 24-cable pod).

### Port Counts and Illustrative 400G Reference Pricing

To also translate box savings into illustrative CapEx, the table below shows two simple 400G reference models alongside the exact physical counts (**Modular:** `$2.0k/switch + $0.4k/active-port + $1.6k/fabric-cable + $0.4k/host-DAC`; **Uniform-Box:** `$8.0k/switch + $1.6k/fabric-cable + $0.4k/host-DAC`). Note that every rack switch includes **`1` host port** in addition to its fabric ports:

| Tier (` Hosts / Cables `) | Network Design | Switches (Spines) | Ports Used per Switch | Cables (`2×` Optics) | Active Ports | Modular Cost | Uniform-Box Cost |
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

## 2. Why Flat Meshes Usually Struggle With Software RoCEv2 (And How We Avoid Reassembly)

If flat wiring gives every rack twice as many fabric links for the same cables, why do network engineers rightly worry when strict in-order **RoCEv2** enters the picture?

In our Linux `rdma_rxe` KVM tests, standard off-the-shelf routing hits two classic failure modes on a flat mesh:

1. **Trap #1 — Shortest-Path Routing (`ECMP`) starves the extra links:**
   In Leaf-Spine, all 4 spines tie at `2` hops, so standard ECMP spreads connections across all 4 uplinks. On a flat mesh, two neighboring racks only have **one** `1`-hop cable between them; routes via other neighbors are `2` hops. Plain shortest-path routing ignores `2`-hop paths—so even if an app opens 4 or 8 parallel RDMA connections, all of them pile onto that single direct cable while 7 other cables sit idle.
2. **Trap #2 — Per-packet spraying triggers Go-Back-N storms in strict in-order receivers:**
   If a host sprays individual packets of a single RDMA connection across `1`-hop and `2`-hop paths simultaneously, `1`-hop packets overtake `2`-hop packets. In **Linux software `rdma_rxe`**—which enforces strict sequential packet arrival (`BTH.PSN`) with Go-Back-N recovery and has no hardware out-of-order placement—per-packet spraying collapsed single-connection throughput by **`91%–99%`** (`1.0–7.5 Mbps` vs. `73–85 Mbps` pinned in [Part 11](11-rocev2-on-expanders.md)). *(Hardware NICs with out-of-order placement silicon, such as ConnectX-7 DDP or upcoming UEC NICs, are designed specifically to absorb out-of-order spray in hardware; `rdma_rxe` isolates what happens when the transport demands in-order delivery.)*

### How SprayPoint Sidesteps Both Traps in `rdma_rxe`

- **On the switches (loop-free weighted detours):**
  Each Linux router installs SprayPoint’s two-table forwarding rules: a packet can take a neighbor detour on its *first* hop, and from then on follows strict shortest paths so it can **never loop**. When a switch is lightly loaded or carrying uniform traffic, its weights strongly favor shortest paths (pruning tiny sub-quantum detours completely out of the table); when a link saturates locally, that switch shifts weight onto `2`-hop detours every `100 ms` from local port byte counters alone.
- **On the hosts (4–8 connections + drained path changes on congestion):**
  Applications open **4 to 8 standard RDMA connections (Queue Pairs)** per peer. In **`static` mode**, each connection hashes to a single path and stays pinned there. In **`escape` mode**, when switches mark **ECN** congestion bits, a host `tc` eBPF filter pauses new packets on that connection until its in-flight sequence numbers are ACKed (`~98%` ACK-confirmed drains in our verification check, cutting `rdma_rxe` sequence-error NAKs by `~91%` relative to blind flowlet switching—though drain timeouts and `64 KB` queue tail drops still cause occasional Go-Back-N retransmissions) and then moves that connection to a fresh UDP source port.

---

## 3. Same-Cable & Fat-Tree Results in Linux Software RoCEv2 (`rdma_rxe` KVM)

> **How performance per dollar is computed below:** Every `per $` ratio in the tables below divides **measured wall-clock goodput (`Mbps`)** by the Uniform-Box CapEx from Section 1:
> $$\text{Goodput / \$ ratio} = \frac{\text{SprayPoint Goodput (Mbps)} / \text{SprayPoint Box Cost}}{\text{Baseline Goodput (Mbps)} / \text{Baseline Box Cost}}$$
> For collective workloads (`MoE All-to-All` and `Ring-AllReduce`), we list **both** the collective barrier time (`ms`) and the measured goodput (`Mbps`) in every cell. Note that inverse barrier time per dollar can be slightly higher than goodput per dollar because `goodput` divides total payload bytes by full end-to-end cell wall time (including connection/round framing); for example, in Row 1 of the `MoE` table (`8 racks, 16 cables`), goodput per dollar is `(74.6 / 92.8) ÷ (59.6 / 108.8) = 1.47×`, whereas inverse barrier time per dollar is `(1512 / 1129) × (108.8 / 92.8) = 1.57×`.

### Finding 1: Against a 4-Port 3-Tier Fat-Tree (`fat-tree k=4`)

When a Clos fabric is built out of **4-port switches**, spanning 8 hosts forces a 3-tier Fat-Tree (`20` 4-port switches, `32` fabric cables, `$214.4k` illustrative box cost). If instead you use **5-port rack switches** (`regular(8,4)`: `1` host + `4` fabric ports, `8` switches, `16` cables, `$92.8k` box) or **7-port rack switches** (`regular(8,6)`: `1` host + `6` fabric ports, `8` switches, `24` cables, `$105.6k` box), flat SprayPoint wins across every workload at roughly half the hardware:

| Workload (`8` Hosts in `rdma_rxe` KVM) | 4-Port Fat-Tree (`20`×4p sw, `32` cables, `$214.4k`) | 5-Port SprayPoint (`8`×5p sw, `16` cables, `$92.8k`) | 7-Port SprayPoint (`8`×7p sw, `24` cables, `$105.6k`) |
| :--- | ---: | ---: | ---: |
| **`MoE-8` All-to-All (`8` conn. escape)** | `1,864 ms` (`50.5 Mbps`) | **`1,129 ms` (`74.6 Mbps`)** — `1.65×` faster, **`3.41×` goodput/`$`** | **`881 ms` (`92.2 Mbps`)** — `2.12×` faster, **`3.71×` goodput/`$`** |
| **Skewed shuffle (`4` conn. static)** | `83.3 Mbps` | **`140.7 Mbps`** — `1.69×` raw, **`3.90×` goodput/`$`** | **`177.4 Mbps`** — `2.13×` raw, **`4.32×` goodput/`$`** |
| **Mixed `64 KB` RPCs + elephants (`4` conn. esc.)** | `61.6 Mbps` (`p99 303.8 ms`) | **`100.9 Mbps` (`p99 257.6 ms`)** — `+64%` goodput (`3.78×/$`), **`-15%` `p99`** | **`106.9 Mbps` (`p99 210.9 ms`)** — `+74%` goodput (`3.52×/$`), **`-31%` `p99`** |

*(Notice the distinction between the two flat tiers: the `$92.8k` 5-port degree-4 pod already delivers `1.65×–1.69×` faster shuffles/MoE and `15%` lower `p99` RPC latency (`257.6` vs. `303.8 ms`), while stepping up to the `$105.6k` 7-port degree-6 pod pushes the `p99` latency reduction to `31%` (`210.9 ms`) and `MoE` speedup to `2.12×`.)*

### Finding 2: Same-Cable `MoE All-to-All` Beats 2-Tier Leaf-Spine Across All 5 Cable Budgets

Next, give 2-tier Leaf-Spine `8`-port or `16`-port spines and compare **at the exact same cable count**. On sharded **Mixture-of-Experts (`MoE-8`) All-to-All**—where every host sends larger token chunks to popular "hot" expert racks—SprayPoint finishes faster than same-cable Leaf-Spine at every tier:

| Same-Cable Tier | Leaf-Spine (`Clos`) Barrier & Goodput | SprayPoint Barrier & Goodput | Raw Barrier Speedup | Goodput / `$` (Box) |
| :--- | ---: | ---: | ---: | ---: |
| **8 racks, 16 cables** (`4` fab vs `2` up; `$92.8k` vs `$108.8k`) | `1,512 ms` (`59.6 Mbps`, `8` conn.) | **`1,129 ms` (`74.6 Mbps`)** | **`1.34×` faster** | **`1.47×` / `$`** |
| **8 racks, 24 cables** (`6` fab vs `3` up; `$105.6k` vs `$129.6k`) | `1,450 ms` (`60.7 Mbps`, `4` conn.) | **`1,016 ms` (`82.0 Mbps`)** | **`1.43×` faster** | **`1.66×` / `$`** |
| **16 racks, 32 cables** (`4` fab vs `2` up; `$185.6k` vs `$201.6k`) | `2,750 ms` (`78.8 Mbps`, `1` conn.) / `2,000 ms` (`104.9 Mbps`, `4` conn.) | **`2,290 ms` (`93.0 Mbps`) / `1,851 ms` (`110.0 Mbps`)** | **`1.20×` / `1.08×` faster** | **`1.28×` / `1.14×` / `$`** |
| **16 racks, 48 cables** (`6` fab vs `3` up; `$211.2k` vs `$235.2k`) | `2,082 ms` (`100.8 Mbps`, `1` conn.) / `1,462 ms` (`135.5 Mbps`, `8` conn.) | **`1,810 ms` (`116.0 Mbps`) / `1,356 ms` (`148.0 Mbps`)** | **`1.15×` / `1.08×` faster** | **`1.28×` / `1.22×` / `$`** |
| **16 racks, 64 cables** (`8` fab vs `4` up; `$236.8k` vs `$268.8k`) | `1,312 ms` (`149.2 Mbps`, `8` conn.) | **`1,249 ms` (`154.4 Mbps`)** | **`1.05×` faster** | **`1.17×` / `$`** |

The physical reason is fan-in: when many racks burst tokens toward a hot expert rack at the same time, `clos(16,4)` funnels all incoming traffic through that rack’s **4 spine downlinks**, whereas `regular(16,8)` has **8 direct cables** feeding into that rack’s switch.

### Finding 3: Same-Cable Crossover at `16` Racks, `64` Cables (`regular(16,8)` vs. `clos(16,4)`)

At **64 cables on 16 racks** (`8` fabric links/rack flat vs. `4` uplinks/rack + `4` `16`-port spines in Leaf-Spine), here is the full same-cable scorecard—including **Naive Mesh (`SPF-ECMP`)** so you can see where SprayPoint’s weighted detours matter:

| Workload (`16` Racks, `64` Cables) | Naive Mesh (`SPF-ECMP`) | Same-Cable Leaf-Spine (`clos(16,4)`) | SprayPoint (`regular(16,8)`) | Same-Cable Verdict (`SprayPoint` vs. `Leaf-Spine`) |
| :--- | ---: | ---: | ---: | :--- |
| **Heavy elephant pairs (`4` conn. static)** | `63.3 Mbps` *(starves!)* | `108.2 Mbps` | **`113.1 Mbps`** | **`1.05×` raw (`1.19×` goodput/`$`)** *(+79% vs. naive mesh)* |
| **Heavy elephant pairs (`1` conn. static)** | `78.4 Mbps` | `68.7 Mbps` | **`74.9 Mbps`** | **`1.09×` raw (`1.24×` goodput/`$`)** |
| **Skewed shuffle (`1` static / `8` escape)** | `286.9` / `241.7 Mbps` | `271.8` / `225.5 Mbps` | **`271.4` / `241.5 Mbps`** | **`1.00×`–`1.07×` raw (`1.13×`–`1.22×` goodput/`$`)** |
| **Skewed shuffle (`4` conn. static)** | `307.4 Mbps` | **`331.7 Mbps`** | `314.7 Mbps` | `0.95×` raw (**`1.08×` goodput/`$`**) |
| **Mixed `64 KB` RPCs + elephants (`4` static)** | `149.3 Mbps` (`p99 192.7 ms`) | `167.1 Mbps` (`p99 187.9 ms`) | **`174.3 Mbps` (`p99 191.6 ms`)** | **`1.04×` raw (`1.18×` goodput/`$`), ~tied `p99`** |
| **`MoE-8` All-to-All (`8` conn. escape)** | `1,224 ms` (`162.4 Mbps`) | `1,312 ms` (`149.2 Mbps`) | **`1,249 ms` (`154.4 Mbps`)** | **`1.05×` faster (`1.17×` goodput/`$`)** |
| **`Ring-AllReduce` (`1` conn. static)** | `2,224 ms` (`108.3 Mbps`) | **`1,896 ms` (`123.2 Mbps`)** | `2,001 ms` (`117.6 Mbps`) | `0.95×` raw (**`1.08×` goodput/`$`**; `1.44×` faster on `8h/24L`) |

### Secondary Comparison: What About Roughly the Same Spend (`~$236k`)?

If you also look at the illustrative Uniform-Box column (`$8k/switch + $1.6k/cable + $0.4k/host`), saving `3` spine switches lets a **64-cable `regular(16,8)` pod (`$236.8k`)** match the sticker price of a **48-cable, 3-spine `clos(16,3)` pod (`$235.2k`)**. Between those two pods, the 64-cable SprayPoint network leads on `elephant-4` (`113.1` vs. `105.9 Mbps`), `MoE-8` (`1,249–1,408 ms` vs. `1,462–1,637 ms`), and `1`/`8`-connection shuffles (`271.4` vs. `262.5 Mbps`) while matching `64 KB` RPC `p99` (`191.6` vs. `188.4 ms`).

**Price-sensitivity caveat:** Unlike the **same-cable** comparison above, any equal-dollar comparison depends directly on the ratio of switch-box price to cable/optics price:
- With **cheaper interconnects** (e.g., short-reach copper DACs or LPO optics inside an adjacent row), saving `3–4` spine boxes buys *even more* extra cables per rack.
- With **pricier long-reach optics** that dwarf the switch box cost, saving `3–4` spine boxes buys *fewer* extra cables—pushing the equal-spend comparison right back toward the **same-cable** comparison.

---

## 4. The Honest Catch: Sparse `32`-Cable Meshes & Measuring a Physical 1-Hop Ring

There is one same-cable tier where 2-tier Leaf-Spine wins clearly, and it deserves top billing:

- At **`16` racks and only `32` cables** (`regular(16,4)`, `4` fabric links/rack vs. `clos(16,2)` with two `16`-port spines), Leaf-Spine leads on `4`-connection skewed shuffles (`290.5` vs. `210.1 Mbps`) and beats a **wiring-blind `0 → 1 → 2 → … → 15` `Ring-AllReduce`** by roughly `2×` (`2,225 ms` vs. `4,354–5,491 ms`).

Why? Because two `16`-port spines guarantee that *every* pair of host IDs is `2` hops apart, whereas numbering a ring `0 → 1 → 2 → … → 15` without looking at the cable map of a 4-link-per-rack mesh sends most steps across `2` to `3` hops.

### Testing the Actual 1-Hop Physical Ring in KVM (`Campaign 13D`)

Can you fix that sparse-ring penalty just by ordering collective ranks along actual `1`-hop cables? First, note an operational caveat: over standard Layer-3 Ethernet, stock `NCCL` does **not** automatically discover multi-switch expander Hamiltonian cycles on its own—an orchestrator or topology plugin has to pass explicit rank/ring ordering.

To measure what happens when you *do* supply that exact physical ring—rather than guessing—we added `physical-ring` (`campaign-13-physring-sp-*`) to [`nix/tests/flowlet.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/nix/tests/flowlet.py) and ran `regular(16,4)` (`seed = 1`) back-to-back against wiring-blind `ring` in KVM. On `regular(16,4)` (`seed = 1`), the solver selected the verified 16-rack `1`-hop physical cable cycle:

```text
0 → 3 → 4 → 6 → 1 → 14 → 8 → 7 → 11 → 9 → 15 → 12 → 13 → 5 → 2 → 10 → 0
```

Here is what `rdma_rxe` actually measured across `8` synchronized `256 KB` `Ring-AllReduce` rounds on `16` racks / `32` cables:

| Routing & Connections (`16` Racks, `32` Cables) | Wiring-Blind `0→1→…→15` | Measured 1-Hop `physical-ring` | Same-Cable `clos(16,2)` | What Happened? |
| :--- | ---: | ---: | ---: | :--- |
| **Mesh `SPF-ECMP` (`1` conn. static)** | `4,354 ms` (`58.2 Mbps`, `112 MB` hop work) | **`2,464 ms` (`97.0 Mbps`, `56 MB` hop work)** | `2,225 ms` (`107.8 Mbps`) | **`1.77×` faster (`-50%` fabric hop work)**; closes within `10%` of Clos |
| **Mesh `SPF-ECMP` (`4` conn. static)** | `3,516 ms` (`71.0 Mbps`, `136 MB` hop work) | **`2,855 ms` (`86.3 Mbps`, `67 MB` hop work)** | `2,673 ms` (`91.7 Mbps`) | **`1.23×` faster**; within `6%` raw (**`1.02×` goodput/`$`**) |
| **SprayPoint (`4` conn. escape)** | `4,886 ms` (`50.3 Mbps`, `165 MB` hop work) | **`2,940 ms` (`81.9 Mbps`, `79 MB` hop work)** | `2,318 ms` (`102.3 Mbps`) | **`1.66×` faster (`-52%` fabric hop work)**; `Clos` still `21%` faster |
| **SprayPoint (`4` conn. static)** | `4,782 ms` (`50.0 Mbps`, `152 MB` hop work) | **`2,954 ms` (`82.5 Mbps`, `76 MB` hop work)** | `2,673 ms` (`91.7 Mbps`) | **`1.62×` faster**; within `10%` of Clos (`0.98×` goodput/`$`) |

Running the physical ring revealed two grounded lessons:

1. **Explicit 1-hop ring ordering eliminates ~`80%–90%` of the sparse-mesh penalty:** Walking along physical cables cuts total fabric hop work in half (`112 → 56 MB` and `165 → 79 MB`) and drops `regular(16,4)` barrier time from `4.4–4.9 s` down to **`2.46–2.95 s`**.
2. **It closes the gap to `clos(16,2)`, rather than beating `clos(16,2)` outright:** Even on a `1`-hop physical cycle, `256 KB` bursts over `25 Mbit/s` links with `64 KB` tail-drop buffers are dominated by link serialization time and `rdma_rxe` tail-drop Go-Back-N recovery (`~335` NAKs even on a single static `1`-hop QP) rather than `1 ms` vs. `2 ms` propagation delay—and under `spraypoint_adp`, local high-utilization detection diverts a small share of multi-QP traffic onto `2`-hop neighbor links, leaving `clos(16,2)` `6%–10%` ahead at `4` links/rack.

---

## The Bottom Line (Within Linux `rdma_rxe` KVM)

- **Lead with same cables (`clos(H, k)` vs. `regular(H, 2k)`):** Using the exact same fiber cables, transceivers, and active switch ports, wiring racks directly together removes all `k` spine switches and doubles per-rack fabric links (`2k` instead of `k`).
- **Against a 4-port 3-tier Fat-Tree (`k=4`, `$214.4k`):** Using `5`-port (`$92.8k`) or `7`-port (`$105.6k`) rack switches flat delivers `1.48×–2.13×` higher goodput (`3.4×–4.3×` goodput per dollar), with `15%` (`deg 4`) to `31%` (`deg 6`) lower `64 KB` RPC `p99` latency.
- **Against same-cable 2-tier Leaf-Spine:** SprayPoint wins sharded `MoE-8 All-to-All` at **every** cable tier (`1.05×–1.43×` faster barriers, `1.14×–1.66×` goodput per dollar), and once cabled to **`8` fabric links/rack (`64` cables on `16` racks)** matches or beats `clos(16,4)` on elephants (`+5%–9%` raw), mixed RPCs (`+4%` goodput, ~tied `p99`), and `1`/`8`-connection shuffles while trailing by `5%` raw on `4`-connection shuffles and `1`-connection rings (`+8%` goodput per dollar under illustrative box pricing).
- **Where 2-tier Leaf-Spine still leads:** Sparse `4`-link-per-rack (`16` racks, `32` cables) uniform shuffles and wiring-blind rings—where passing an explicit `1`-hop physical cycle (`0→3→4→…→10→0`) cuts the sparse ring barrier from `4.4–4.9 s` to `2.46–2.95 s`, bringing it close to (though still `6%–10%` behind) `clos(16,2)`. Validating how hardware NIC DCQCN and hardware out-of-order placement shift these curves is the natural physical-testbed next step.

All 16 Campaign 13 VM derivations (`campaign-13-isocost-*` and `campaign-13-physring-*` in [`flake.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/flake.nix)), the local runner ([`scripts/run-local-c13.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-local-c13.sh)), and the full tables ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)) live in the repository.

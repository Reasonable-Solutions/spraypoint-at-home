# Part 12: Same Cables, Zero Spines — Leaf-Spine vs. SprayPoint at the Same Budget

*Part 12 of [SprayPoint at Home](./). Previous: [Part 11: RoCEv2 on Flat Expanders](11-rocev2-on-expanders.md).*

When you show [Part 11](11-rocev2-on-expanders.md) to a working datacenter network engineer, you almost always get the same two reactions—usually in this exact order:

1. *"Wait... how does your packet segmentation and reassembly layer work?"*
   **(Short answer: there isn't one. We never let packets inside a connection get out of order in the first place.)**
2. *"Okay, neat trick—but why wouldn't I just build a normal Leaf-Spine (Clos) network? What happens when you compare them at the **exact same hardware budget**?"*

That second question is the whole ballgame. It is easy to look good against a strawman, and it is easy to get lost in routing math. So for **Campaign 13**, we set aside the internal jargon and ran a straight dollar-for-dollar, cable-for-cable showdown on `8`-rack and `16`-rack networks running real Linux RoCEv2 RDMA workloads—heavy point-to-point transfers, cluster-wide shuffles, short `64 KB` RPCs, `Ring-AllReduce`, and `Mixture-of-Experts (MoE) All-to-All`.

Here is how the hardware math works on the back of a napkin, how the "no reassembly" trick actually functions in plain English, where flat SprayPoint beats Leaf-Spine, and the one honest case where Leaf-Spine still wins.

---

## 1. The Napkin Hardware Trick: Where Do the Cables Go?

Picture **16 server racks** and a fixed pile of **64 high-speed fiber cables** (`128` optical transceivers—often the most expensive line item on a cluster bill of materials).

How can you wire those 16 racks together?

```text
  OPTION A: Standard Leaf-Spine (Clos)          OPTION B: Flat SprayPoint (Direct-Connect)
  ====================================          ==========================================
     [Spine 1] [Spine 2] [Spine 3] [Spine 4]          (0 Spine Switches — $32k saved!)
         |   \     |     /   |     /   |
         |    \  64 Cables  /     /    |                 64 Exact Same Cables
         |     \   |   /   /     /     |             wired directly rack-to-rack
     [Rack 1] [Rack 2]  ...  [Rack 16]             [Rack 1] <===> [Rack 2] ... [Rack 16]

   • 20 switches total (16 rack + 4 spine)       • 16 switches total (16 rack + 0 spine)
   • 64 cables (128 optics)                      • 64 cables (128 optics) — IDENTICAL
   • 4 fabric links per rack                     • 8 fabric links per rack (2x burst!)
   • Every rack-to-rack trip is 2 hops           • Over half (53%) of racks are 1 hop apart!
```

Look closely at what happens when you **throw all 4 spine switches in the trash** and plug those **exact same 64 cables** directly between the rack switches:

- **Same cables, same optics, same total switch ports—fewer boxes:** You buy **0 spine switches**, saving 2 to 4 chassis right off the top (`10%–19%` lower switch+optics CapEx).
- **Every rack gets `2×` the network pipes for free:** In a Leaf-Spine pod, *half* of all cable ends are plugged into spine switches that have zero GPUs attached to them, so 64 cables only give each of the 16 racks **4 uplinks**. When you wire racks directly to racks, *both* ends of every cable land on a GPU rack—so those exact same 64 cables give every single rack **8 fabric links**!
- **Shorter trips:** Instead of bouncing *every* packet 2 hops up to a spine and back down, **more than half (`53%`) of rack pairs at 64 cables are 1 hop directly connected** (and `86%` on an 8-rack / 24-cable pod).

And if you are forced to use **small-radix switches** (say, 4 fabric ports per switch, where a Leaf-Spine can no longer span the pod in 2 tiers and has to stack into a **3-tier Fat-Tree**), the gap gets dramatic: connecting just 8 racks takes **20 switches and 32 cables** in a 3-tier Fat-Tree (`$214k`), versus **8 switches and 16 cables** flat (`$93k`).

Using standard reference 400G pricing (`$8k` per uniform switch box, `$1.6k` per fabric cable / pair of 400G optics, `$0.4k` per host DAC; or `$2k` base + `$0.4k`/active port for modular chassis), here are the exact tiers we built and tested in KVM:

| Pod Size & Cable Budget | Network Design | Switches (Spines) | Cables (`2×` Optics) | Fabric Links / Rack | Modular Cost | Uniform-Box Cost |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| **8 racks, 16 cables** | **SprayPoint Flat** | **8 (0)** | 16 (32) | **4 links/rack** | **`$60.8k`** | **`$92.8k` (`-15%`)** |
| **8 racks, 16 cables** | Leaf-Spine (2 spines) | 10 (2) | 16 (32) | 2 uplinks/rack | `$64.8k` | `$108.8k` |
| **8 racks, 24 cables** | **SprayPoint Flat** | **8 (0)** | 24 (48) | **6 links/rack** | **`$80.0k`** | **`$105.6k` (`-19%`)** |
| **8 racks, 24 cables** | Leaf-Spine (3 spines) | 11 (3) | 24 (48) | 3 uplinks/rack | `$86.0k` | `$129.6k` |
| **8 racks, small 4p switches** | 3-Tier Fat-Tree (`k=4`) | 20 (12) | 32 (64) | 2 uplinks/rack | `$123.2k` | `$214.4k` (`2.3×`!) |
| **16 racks, 32 cables** | **SprayPoint Flat** | **16 (0)** | 32 (64) | **4 links/rack** | **`$121.6k`** | **`$185.6k` (`-8%`)** |
| **16 racks, 32 cables** | Leaf-Spine (2 spines) | 18 (2) | 32 (64) | 2 uplinks/rack | `$125.6k` | `$201.6k` |
| **16 racks, 48 cables** | **SprayPoint Flat** | **16 (0)** | 48 (96) | **6 links/rack** | **`$160.0k`** | **`$211.2k` (`-10%`)** |
| **16 racks, 48 cables** | Leaf-Spine (3 spines) | 19 (3) | 48 (96) | 3 uplinks/rack | `$166.0k` | `$235.2k` |
| **16 racks, 64 cables** | **SprayPoint Flat** | **16 (0)** | 64 (128) | **8 links/rack** | **`$198.4k`** | **`$236.8k` (`-12%`)** |
| **16 racks, 64 cables** | Leaf-Spine (4 spines) | 20 (4) | 64 (128) | 4 uplinks/rack | `$206.4k` | `$268.8k` |

*(Notice one fun pairing in that table: under uniform-box pricing, a **64-cable SprayPoint pod (`$236.8k`)** costs virtually the exact same dollar amount as a **48-cable, 3-spine Leaf-Spine pod (`$235.2k`)**.)*

---

## 2. "Wait—Why Doesn't Everyone Already Wire RDMA Like This?"

If flat wiring gives you `2×` the links per rack and zero spine switches for the same cables, why do network engineers instinctively reach for Leaf-Spine whenever **RoCEv2 (RDMA over Converged Ethernet)** enters the room?

Because with off-the-shelf routing, flat meshes normally break RDMA in one of two ways:

1. **Trap #1 — Standard Shortest-Path Routing (ECMP) starves 7 of your 8 cables:**
   In Leaf-Spine, all 4 spines are tied for shortest path (`2` hops), so standard ECMP spreads connections across all 4 uplinks automatically. On a flat mesh, two neighboring racks only have **one** direct `1`-hop cable between them; alternate routes through a neighbor take `2` hops. Standard shortest-path routing refuses to touch `2`-hop paths—so even if you open 8 parallel RDMA connections, all 8 pile onto that **one** direct cable while 7 other cables sit idle.
2. **Trap #2 — Packet-by-Packet Spraying scrambles packet order:**
   If you try to use all 8 cables by spraying individual packets of a single RDMA stream across different-length paths, packets on `1`-hop cables overtake packets on `2`-hop detours. Standard RoCEv2 NICs enforce strict sequential arrival: a single out-of-order packet triggers a **Go-Back-N retransmit storm**, collapsing throughput by **91%–99%** unless you buy specialized NICs or FPGAs with large reassembly buffers.

### How SprayPoint Sidesteps Both Traps (With Zero Reassembly)

Instead of fixing out-of-order packets after the fact, we keep every RDMA connection strictly in order from start to finish using two standard ingredients:

- **On the switches (loop-free weighted detours):**
  Each commodity Layer-3 switch installs SprayPoint’s two-table forwarding rules: a packet is allowed to pick a slightly longer neighbor detour on its *first* hop, and from then on follows strict shortest paths home so it can **never loop**. Better yet, switches weight those choices: when a rack is quiet or carrying cluster-wide traffic, it heavily favors shortest paths (even trimming tiny rounding-dust detours completely out of the table); when a specific link heats up, that switch locally shifts weight onto `2`-hop neighbor detours—using only its own port byte counters, every `100 ms`, with zero custom switch silicon.
- **On the hosts (a few connections + "move only when stuck"):**
  Instead of spraying *packets*, the application opens **4 to 8 standard RDMA connections (Queue Pairs)** per peer—something modern AI libraries like `NCCL` already support out of the box. Each connection hashes to *one* path and stays there, so **every packet on that connection arrives in order (`0` reassembly buffers)**. And if two connections accidentally land on the same busy cable? Switches mark packets with standard **ECN (Explicit Congestion Notification)** bits as queues start to build; a lightweight host filter sees the mark, waits ~`2 ms` for the connection's in-flight packets to finish arriving, and nudges its outer UDP port onto a fresh path.

No packet slicing. No reassembly SRAM. Just standard Linux/switch routing tables and standard in-order RDMA verbs.

---

## 3. What Actually Happened in the 672-Run Showdown

We booted all 11 pods in isolated KVM virtual machines on Linux `7.3.7` (`25 Mbit/s` scaled links, `1 ms` per-hop delay, shallow `1 ms` ECN marking) and ran five identical RoCEv2 workloads across **Leaf-Spine**, **Naive Mesh (Shortest-Path ECMP)**, and **SprayPoint**.

### Finding 1: Against a 3-Tier Fat-Tree (Small Switches), It’s a Blowout

When switch port count is small (`4` fabric ports) so Clos has to add a core tier (`fat-tree k=4`, `$214.4k`), flat SprayPoint (`$92.8k`–`$105.6k`) wins everywhere while costing less than half as much:

- **MoE All-to-All:** **`1.65×–2.12×` faster** completion (**`3.4×–3.7×` performance per dollar**).
- **Cluster-wide skewed shuffle:** **`1.69×–2.13×` higher** throughput (`141–177 Mbps` vs. `83 Mbps` — **`3.9×–4.3×` per dollar**).
- **Short `64 KB` RPCs + background bulk transfers:** **`+74%` higher throughput** *and* **`31%` lower 99th-percentile RPC tail latency** (`211 ms` vs. `304 ms`).

### Finding 2: SprayPoint Wins `MoE All-to-All` Against 2-Tier Leaf-Spine at *Every* Budget

Even when we give Leaf-Spine big `16`-port spine switches so it stays flat at 2 tiers, **sharded Mixture-of-Experts (`MoE`) All-to-All**—where tokens surge asynchronously toward "hot" expert racks—finishes faster on SprayPoint at **every single cable tier**:

| Pod & Cable Budget | Leaf-Spine `MoE` Barrier | SprayPoint `MoE` Barrier | Raw Speedup | Throughput per `$` (Box) |
| :--- | ---: | ---: | ---: | ---: |
| **8 racks, 16 cables** (`$93k` vs `$109k`) | `1,512 ms` | **`1,129 ms`** | **`1.34×` faster** | **`1.47×` per `$`** |
| **8 racks, 24 cables** (`$106k` vs `$130k`) | `1,450 ms` (`4 QP`) / `1,166 ms` (`8 QP`) | **`1,016 ms` / `881 ms`** | **`1.43×` / `1.32×` faster** | **`1.66×` / `1.52×` per `$`** |
| **16 racks, 32 cables** (`$186k` vs `$202k`) | `2,750 ms` (`1 QP`) / `2,000 ms` (`4 QP`) | **`2,290 ms` / `1,851 ms`** | **`1.20×` / `1.08×` faster** | **`1.28×` / `1.14×` per `$`** |
| **16 racks, 48 cables** (`$211k` vs `$235k`) | `2,082 ms` (`1 QP`) / `1,462 ms` (`8 QP`) | **`1,810 ms` / `1,356 ms`** | **`1.15×` / `1.08×` faster** | **`1.28×` / `1.22×` per `$`** |
| **16 racks, 64 cables** (`$237k` vs `$269k`) | `1,312 ms` | **`1,249 ms`** | **`1.05×` faster** | **`1.17×` per `$`** |

The physical reason is dead simple: when 15 racks all try to push expert tokens into Rack #0 at once, a 4-spine Leaf-Spine funnels all of that traffic through Rack #0’s **4 spine downlinks**. On the 64-cable flat pod, Rack #0 has **8 direct cables** feeding into it—twice the last-hop drain bandwidth from the exact same pile of optics.

### Finding 3: At 6–8 Links per Rack (`16` Racks, `64` Cables), SprayPoint Matches or Beats Leaf-Spine Across the Board

Here is what happens on the 16-rack, 64-cable pod (`$236.8k` SprayPoint vs. `$268.8k` 4-spine Leaf-Spine) across all workloads—including **Naive Mesh ECMP** so you can see why plain mesh routing earned its bad reputation:

| Workload (`16` Racks, `64` Cables) | Naive Mesh (Shortest-Path) | Leaf-Spine (`$268.8k`) | SprayPoint (`$236.8k`) | Verdict (`SprayPoint` vs. `Leaf-Spine`) |
| :--- | ---: | ---: | ---: | :--- |
| **Heavy elephant pairs (`4` connections)** | `63.3 Mbps` *(chokes!)* | `108.2 Mbps` | **`113.1 Mbps`** | **Beats Clos raw (`+5%`) & `+19%` per `$`** *(+79% vs. naive mesh!)* |
| **Heavy elephant pairs (`1` connection)** | `78.4 Mbps` | `68.7 Mbps` | **`74.9 Mbps`** | **Beats Clos raw (`+9%`) & `+24%` per `$`** |
| **Cluster-wide shuffle (`1` / `8` connections)** | `286.9` / `241.7 Mbps` | `271.8` / `225.5 Mbps` | **`271.4` / `241.5 Mbps`** | **Ties / beats Clos raw (`1.00×`–`1.07×`) & `+13%–22%` per `$`** |
| **Mixed `64 KB` RPCs + elephants (`4` conn.)** | `149.3 Mbps` (`p99 193 ms`) | `167.1 Mbps` (`p99 188 ms`) | **`174.3 Mbps` (`p99 192 ms`)** | **Beats Clos throughput (`+4%`, `+18%/$`), same `p99` latency** |
| **`MoE` All-to-All barrier (`8` connections)** | `1,224 ms` | `1,312 ms` | **`1,249 ms`** | **`5%` faster raw & `+17%` per `$`** |
| **`Ring-AllReduce` barrier (`1` connection)** | `2,224 ms` | `1,896 ms` | **`2,001 ms`** | **Within `5%` raw & `+8%` per `$`** *(and `1.44×` faster on 8 racks!)* |

And if you enforce a **strict `~$236k` budget ceiling**—pitting the `$236.8k`, 64-cable SprayPoint pod against the `$235.2k`, 48-cable (3-spine) Leaf-Spine pod—SprayPoint wins outright on **elephants (`113` vs. `106 Mbps`)**, **cluster shuffles (`271` vs. `263 Mbps`)**, and **`MoE` (`16%–22%` faster barriers)** while tying `64 KB` RPC tail latency (`192` vs. `188 ms`).

---

## 4. The Honest Catch: Where Leaf-Spine Still Wins

There is one regime in our data where 2-tier Leaf-Spine wins cleanly, and any honest comparison has to put it in bold:

> **If you under-cable a 16-rack flat network down to only 4 links per rack (`32` cables total) *and* run a wiring-blind `0 → 1 → 2 → … → 15` `Ring-AllReduce`, 2-tier Leaf-Spine finishes in `2.2 s` while the sparse mesh takes `4.8 s` (and Leaf-Spine stays ~`28%` ahead on uniform shuffles at `4` links/rack).**

Why? Because two `16`-port spine switches guarantee that *every* rack is `2` hops from *every* other rack—so even if `Ring-AllReduce` pairs up `Rack 0 → Rack 1 → Rack 2` blindly by host ID without checking where the cables actually go, every ring step is still 2 hops. On a sparse 16-rack mesh with only 4 cables per rack, picking ring neighbors blindly means most steps bounce `2` to `3` hops through middlemen.

You have two straightforward ways around that catch:

1. **Make the ring follow the cables:** Every 4-link-per-rack regular graph has direct `1`-hop cycles running right along physical cables (`NCCL` topology-aware ring discovery does this for NVLink/PCIe trees already). Walking along actual cables turns a `2.5`-hop tax into a **`1`-hop advantage**.
2. **Don't starve the rack radix (`6–8` links/rack):** Once each rack has `8` fabric links (`64` cables on 16 racks—still `$32k` cheaper than a 4-spine Clos!), over half of all rack pairs are `1`-hop neighbors anyway, and even a completely wiring-blind ring closes right back up (`2.00 s` vs. `1.90 s`, **`+8%` performance per dollar**—and **`1.44×` faster** than Leaf-Spine on `8` racks / `6` links).

---

## The Bottom Line

If you need a one-minute takeaway for when a flat SprayPoint pod makes sense versus classic Leaf-Spine:

- **Same cables, zero spines, `2×` rack burst:** Taking the cables out of `k` spine switches and wiring racks directly together deletes every spine switch from the purchase order and doubles each rack’s fabric links (`2k` instead of `k`) for zero extra transceivers.
- **No exotic NICs or reassembly silicon:** Standard L3 weighted routing tables on the switches + 4–8 normal in-order RDMA connections with ECN collision-escape on the hosts eliminate RoCEv2 reordering without touching NIC firmware or switch ASICs.
- **Best fit:** Anything constrained by **small switch port counts** (`3.4×–4.3×` performance per dollar vs. 3-tier Fat-Tree), **bursty AI `MoE` All-to-All fan-in** (faster than Leaf-Spine at every cable tier), or **pods cabled to `6–8+` fabric links per rack** (matching or beating 2-tier Leaf-Spine on RoCEv2 for `10%–20%` less hardware).
- **When to stick with 2-tier Leaf-Spine (or add topology-aware rings):** Ultra-sparse `≤4`-link-per-rack cabling running topology-blind sequential rings, where big-radix spines buy guaranteed 2-hop uniformity.

All 11 Campaign 13 VM derivations (`campaign-13-isocost-*` in [`flake.nix`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/flake.nix)), the local runner ([`scripts/run-local-c13.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-local-c13.sh)), the mega-scale EPYC runner ([`scripts/run-epyc-c12.sh`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/scripts/run-epyc-c12.sh)), and the full cell-by-cell tables ([`docs/campaigns-sokk02.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/docs/campaigns-sokk02.md)) are in the repository.

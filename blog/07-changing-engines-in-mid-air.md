# Part 7: Changing Engines in Mid-Air — OpenCL iGPU vs. Flat CPU and Live Campaign Surgery Without Breaking Provenance

*Part 7 of [SprayPoint at Home](./). Previous: [Part 6: When Lower Prediction Error Makes Worse Decisions](06-when-lower-error-lies.md). Next: [Part 8: Ordered Chaos at Home](08-ordered-chaos-at-home.md).*

When I launched the cross-scale `regime-v1` campaign ([Part 4](04-more-paths-higher-load.md))—spanning $n = 8 \dots 256$ routers, 950 distinct `nauty` graph shapes, 484,160 discovery jobs, and hundreds of millions of flow traces—the planner locked down provenance before computing a single route:

1. It hashed every Rust crate, `Cargo.lock`, `flake.lock`, and Python analysis module into `plan.json`.
2. It copied the compiled `spraypoint-experiments` binary into `target/regime-v1/bin/`.
3. Every phase checked those hashes on startup and refused to run if a single source byte drifted.

That strictness is great for science right up until you watch `journalctl` and realize your laptop is going to chew through realizations and JSON summaries for **two weeks**.

Could I offload flow tracing to my laptop’s **Intel Arc 140T integrated GPU** via OpenCL, or build a cache-flat CPU batch executor and an indexed SQLite selector—and **hot-swap them under the live `systemd` service without invalidating a single frozen artifact or relaxing a single byte-identity check?**

That side-quest produced an `i915` kernel GPU reset, a deceptive 3.5× thermal-contention mirage, a 43× selection speedup via self-disarming `systemd` timers, and a Day-14 cliffhanger over `"10" < "2"`.

---

## Round 1: Writing bit-exact SprayPoint + `BLAKE3` in OpenCL (and resetting `i915`)

Accelerating a randomized simulation on a GPU usually involves compromises: `f32` atomic adds, GPU-friendly PRNGs (`xorwow`), and "statistically similar" distributions.

None of that was acceptable here. To drop into a frozen campaign, a new executor had to produce **the exact same `u128` directed-edge loads, exact same SplitMix64 flow-hash paths, and exact same `BLAKE3` rejection-sampled independent paths**—down to the SHA-256 of every JSON output line.

In [`experiments/gpu/src/kernel.cl`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/src/kernel.cl), I wrote a zero-floating-point, zero-atomic OpenCL C interpreter (`driver 26.31.039395` in a pinned Nix shell), including:
- Exact SplitMix64 ticket folding for `mode == 0` (actual flow hash),
- A specialized two-block `BLAKE3` compression function (`spraypoint-independent-choice-v1` over the 97-byte domain+field message) with unbiased rejection sampling (`threshold = (-total) % total`) for `mode == 1`, cross-tested against 3,584 Rust `blake3` crate vectors, and
- Limb-checked `u128` integer load accumulation (`add128`) that flags overflow explicitly instead of wrapping.

Alongside the OpenCL kernel, I wrote **`spraypoint-flat-cpu`** ([`flat_batch.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/src/flat_batch.rs))—a single-threaded Rust interpreter over the exact same dense, pointer-free `(destination, router, context)` integer tables used by the GPU uploader.

### Kernel v1 crashes the GPU

My first GPU kernel (`realize`) gave one OpenCL work item ownership of an entire network realization: loop sequentially over all $F$ flows, walk up to $2n$ hops, and accumulate `u128` loads directly into that sample’s slice of global memory.

It passed exact oracle checks at $n = 8, 16, 64$. Then it hit $n = 256$ SprayPoint—and **died with OpenCL error `-5` (`CL_OUT_OF_RESOURCES`) and a Linux kernel `i915` GPU context reset** ([`RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/RESULTS.md))! Divergent per-realization loops thrashing uncoalesced strided global writes tripped the driver’s hang-check watchdog.

Fixing that required inverting the memory layout in `trace_flows` (`parallel-flow-v3-resident-batch-host-reduction`):

```c
// Revised layout: one lane per (realization, flow). Coalesced step-major paths,
// with exact, checked load reduction on the host. All output words initialized.
__kernel void trace_flows(__global const ulong *meta, __global const ulong *routers,
    __global const ulong *entries, __global const ulong *hops,
    __global const ulong *flows, __global const ulong *draws, __global ulong *output) {
    size_t item=get_global_id(0), count=meta[4];
    ulong n=meta[0], flow_count=meta[2], bound=meta[3];
    ...
    output[(2+length)*count+item]=h[1]; length++;
```

Giving each GPU lane a single `(realization, flow)` pair, writing coalesced step-major edge IDs (`output[(2 + step) * count + item]`) across bounded dispatches while keeping the FIB resident on device, and running exact `u128` reduction on the host CPU eliminated every GPU reset and matched **all 4,096 archived realizations** across four completed campaign jobs bit-for-bit.

---

## Round 2: The laptop contention mirage (and where the GPU actually wins)

With `v3` verified, I ran my first timing benchmark while the 12-worker CPU campaign continued chugging in the background ([`RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/RESULTS.md)).

Flat CPU **crushed** the GPU across the board—beating the Arc 140T by **3.5×** even at $n = 256$ SprayPoint (`272.4 ms` vs. `962.2 ms`)! Case closed, right? Integrated GPUs are just too slow?

Wait: on an Intel Core Ultra 7 255H laptop, **12 busy CPU workers and the integrated Arc 140T share the same package power budget, memory bus, and thermal envelope!** Measuring an iGPU while 12 CPU workers saturate the SoC wasn’t benchmarking the GPU—it was benchmarking power starvation.

So I paused `spraypoint-regime-v1.service`, verified `MainPID=0`, and ran 22 paired repetitions in two passes (reversing size and strategy order on Pass 2) from $n = 8$ all the way up to **$n = 1,024$** ([`PAUSED-RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/PAUSED-RESULTS.md), [`512-RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/512-RESULTS.md), [`1024-RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/1024-RESULTS.md)):

| Routers ($n$) | Strategy | Original Rust tracer | Flat CPU (1 thread) | Arc 140T OpenCL + host reduce | Winner (22 paired reps) |
| ---: | --- | ---: | ---: | ---: | --- |
| **8** | SprayPoint | `2.69 ms` | **`1.24 ms`** | `3.04 ms` | Flat CPU (`2.45×`) |
| **16** | SprayPoint | `7.49 ms` | **`3.06 ms`** | `4.18 ms` | Flat CPU (`1.37×`) |
| **64** | SprayPoint | `63.10 ms` | **`10.97 ms`** | `12.66 ms` | Flat CPU (`1.15×`) |
| **256** | SprayPoint | `455.51 ms` | **`50.39 ms`** | **`52.16 ms`** | **Near-tie** (`1.04×`, GPU won 10/22!) |
| **512** | SprayPoint | `3,925.1 ms` | `648.0 ms` | **`280.4 ms`** | **GPU (`2.31×`, won 22/22, `14×` vs orig!)** |
| **512** | `SPF-ECMP` | `2,360.3 ms` | **`141.7 ms`** | `183.0 ms` | Flat CPU (`1.29×`, won 18/22) |
| **1,024** | SprayPoint | `5,883.5 ms` | `474.3 ms` | **`237.3 ms`** | **GPU (`2.00×`, won 22/22, `24.8×` vs orig!)** |
| **1,024** | `SPF-ECMP` | `3,388.7 ms` | **`160.8 ms`** | `186.7 ms` | Flat CPU (`1.16×`, won 15/22) |

*(Note: $n = 256, 512, 1024$ were separate runs under desktop conditions, so compare columns within each row rather than fitting a cross-row scaling curve.)*

Pausing the background campaign made the "3.5× CPU win" at $n = 256$ vanish completely (`50.4` vs. `52.2 ms`), and at **$n = 512$ and $n = 1,024$ SprayPoint**, the whole laptop iGPU beat **single-threaded** Flat CPU in **all 22 out of 22 paired repetitions (`2.0–2.3×` lower single-batch latency, and up to `25×` faster than the original tracer)**—because longer SprayPoint walks and multi-way `BLAKE3` ticket loops amortize OpenCL upload/readback overhead, whereas short `SPF-ECMP` hops still favor L2/L3-resident Flat CPU!

At the **package throughput** level, however, keep the thread count in view: the table compares the entire Arc 140T iGPU against **1 CPU thread**, whereas running 12 parallel `Flat CPU` worker processes across the Core Ultra 7 255H’s CPU cores still delivers ~`3–4×` higher aggregate batch throughput than the integrated GPU—even before accounting for shared-SoC power contention. For our running `regime-v1` campaign—which capped out at $n = 256$, ran 12 parallel workers on the same package, and included thousands of small-$n$ and `SPF-ECMP` jobs—the benchmark gave an unmistakable engineering answer: **ship multi-worker Flat CPU (`9×` per-core speedup over the original tracer with zero OpenCL driver contention), not iGPU.**

---

## Round 3: Hot-swapping two accelerators via guarded `systemd` timers

How do you switch a live campaign to `flat-cpu-v1`—and later to an accelerated parameter selector—without touching a single line of the frozen `analysis/regime_*.py` files?

By treating execution upgrades as **explicit, audited amendments** alongside the untouched original freeze checks:

1. **Activating `flat-cpu-v1` ([`experiments/flat-cpu/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/flat-cpu/README.md)):** Before redirecting a single live batch, `campaign.py validate` replayed **24,576 samples across 24 archived campaign batches** ($n = 8\dots 256$, intact and failed states, all strategies) and required 100% byte-identical outputs. After resuming `spraypoint-regime-v1.service` with `--workers 12`, we ran the *original* frozen binary’s `replay-job` against a newly written `flat-cpu` checkpoint (`n=48, d=8, p=8/h=8/ℓ=2`): byte-identical.
2. **Profiling the 2-hour `select` wall ([`experiments/selection/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/selection/README.md)):** Once discovery finished its 484,160 jobs, parameter selection bogged down badly. Profiling a 768-job slice showed **12.9 of 14.1 seconds** was spent decompressing `.json.gz` files and rebuilding `compact_summary` dicts (`0.15 s` in actual statistics!), because a 64-entry in-memory cache suffered 619 misses across 520 graph groups. Building a SHA-256-keyed, source-versioned SQLite WAL summary cache (`selector.py`) sped warm passes up **21–22×**.
3. **Self-verifying handoff (`handoff.py arm` in [`cached-campaign/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/cached-campaign/README.md)):** Rather than manually killing the running selector and hoping my new code agreed, I armed a transient `systemd --user` timer polling every 30 seconds under five strict gates—requiring both the background shadow run and the live original pass to finish and prove **`reference_equal: true`** across all 520 graph groups before restarting the service:
   - *Attempt 1 (`21:09`)* finished the shadow pass 21 minutes ahead of the original pass (`21:30`), saw the reference file wasn’t ready yet, and cleanly blocked without touching the live job.
   - *Attempt 2* caught a missing `labelg` Nix binary in the transient unit’s `PATH` during preflight—**aborting before stopping the live campaign** and preserving the failed receipt for the audit trail.
   - *Attempt 3 (`21:33`)* verified 100% byte-identical candidate scores and input digests across all 520 groups, swapped the composed executor in, and completed the live verification pass in **171.1 seconds instead of 122 minutes (~43× wall-time speedup)** before disarming its own timer.

*(Along the way, a read-only `/proc` + cgroup profiler in [`utilization/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/utilization/README.md) also explained why 12 Python threads under `CPUQuota=1200%` averaged only **3.91 active cores**: 56.7% of thread samples sat in `futex_do_wait`, 19.6% waited on subprocess pipes, and 8.1% contended on cache file locks while `ThreadPoolExecutor.map` suffered head-of-line blocking.)*

---

## Round 4: Day 14, `diameter = 10`, and `"10" < "2"`

On September 22, 2026, `regime-v1` finished every single discovery, validation, control, and reference simulation. Exact report replay passed. And then the final verification stage crashed:

```text
ValueError: feature replay differs
```

My stomach dropped. Had two weeks of compute suffered silent bit-rot or floating-point drift?

I wrote [`experiments/verification/diagnose.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/verification/diagnose.py) to isolate the first failing graph out of 3,083 scored topologies: `01232684…`, a **128-node graph of diameter 10** ([`verification/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/verification/README.md)).

Every single floating-point eigenvalue, residual, and rational betweenness count matched to the last bit. The culprit was **`distance_histogram`**:

- In memory, `structural_features()` built `distance_histogram` as a Python `dict[int, int]`: `{1: 192, 2: 540, ..., 9: 84, 10: 12}`.
- When saving to disk, `json.dumps(obj, sort_keys=True)` sorted those `int` keys **numerically** (`1, 2, ..., 9, 10`) and wrote JSON object keys (which are always strings!).
- When `verify()` loaded the saved JSON back from disk, `json.loads()` returned `dict[str, int]`—which the canonical byte comparator re-serialized in **lexicographical string order**: `"1", "10", "2", ..., "9"`!

For diameters `1..=9`, numeric order and ASCII order are identical—which is why every smoke test up to $n = 64$ passed! The instant a 128-node sparse graph hit diameter `10`, `"10"` jumped ahead of `"2"`.

Auditing all **3,083** archived graph scores (`audit.py`) confirmed **261** graphs had diameter $\ge 10$ and differed *exclusively* by string-vs-int key ordering, while **zero** graphs had any numerical or structural discrepancy. Adding a 5-line explicit verification adapter (`feature-json-v1`, converting freshly computed histogram keys to `str` before canonical encoding while keeping byte-for-byte equality checks intact and recording the amendment inside `verification.json.gz`) let the campaign finish cleanly—certifying all **2,926,835 artifacts** and exporting the final Parquet dataset.

---

## One huge piece of unfinished business

With `regime-v1` and `findings-v1` sealed, our offline research had a crystal-clear prediction waiting to be tested in a real kernel dataplane:

> On a regular expander, a single pinned TCP connection per pair (`1 flow/pair`) loses on SprayPoint because an indivisible elephant stays on one random path. Splitting each pair across many sub-flows (`16–64 flows/pair`) unlocks a huge permutation win, while all-pairs stays a negative control.

Can a **host-side `tc` eBPF shim**—using idle-gap flowlets, byte-capped cuts, ACK-drained **FlowCut** with EDT pacing, **RFC 6040 ECN**, or **Linux 6.18 MPTCP**—unlock that gain for single-socket senders over 100% unmodified Linux router FIBs?

When I built it and ran real TCP CUBIC and BBR saturation tests in KVM, the network taught me one last lesson. That’s **[Part 8: Ordered Chaos at Home](08-ordered-chaos-at-home.md)**.

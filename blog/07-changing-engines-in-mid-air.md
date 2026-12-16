# Part 7: Changing Engines in Mid-Air — OpenCL iGPU vs. Flat CPU and Live Campaign Surgery Without Breaking Provenance

*Part 7 of [SprayPoint at Home](./). Previous: [Part 6: When Lower Prediction Error Makes Worse Decisions](06-when-lower-error-lies.md). Next: [Part 8: Ordered Chaos at Home](08-ordered-chaos-at-home.md).*

When we launched the cross-scale `regime-v1` campaign ([Part 4](04-more-paths-higher-load.md))—$n = 8 \dots 256$ routers, 950 `nauty` shapes, `484,160` discovery jobs, and hundreds of millions of flow traces—the planner froze provenance before computing a single route:

1. Every Rust crate, `Cargo.lock`, `flake.lock`, and Python analysis module was hashed into `plan.json`.
2. The compiled `spraypoint-experiments` binary was snapshotted into `target/regime-v1/bin/`.
3. Every stage verified those hashes on startup and aborted if a single source byte drifted.

At initial throughput, the laptop running the campaign was on pace for two weeks of wall time. We wanted to test an OpenCL executor on the laptop’s **Intel Arc 140T integrated GPU**, build a flat-array CPU interpreter and an indexed SQLite selector, and hot-swap the winners under the live `systemd` unit without relaxing a single byte-identity check.

---

## 1. Bit-Exact SprayPoint + `BLAKE3` in OpenCL (and Resetting `i915`)

Dropping an accelerator into a frozen campaign rules out `f32` atomics, approximate PRNGs, or reordered reductions: every batch has to emit the exact same `u128` edge loads, SplitMix64 flow-hash paths, and `BLAKE3` rejection-sampled independent paths down to the output JSON SHA-256.

In [`experiments/gpu/src/kernel.cl`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/src/kernel.cl), we wrote a zero-float, zero-atomic OpenCL C interpreter (`driver 26.31.039395` in a pinned Nix shell) implementing:
- Exact SplitMix64 ticket folding for `mode == 0` (flow hash),
- A specialized two-block `BLAKE3` compression function (`spraypoint-independent-choice-v1` over the 97-byte message) with unbiased rejection sampling (`threshold = (-total) % total`) for `mode == 1`, verified against `3,584` Rust `blake3` test vectors, and
- Limb-checked `u128` load accumulation (`add128`) with explicit overflow flags.

In parallel, we wrote **`spraypoint-flat-cpu`** ([`flat_batch.rs`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/src/flat_batch.rs)), a single-threaded Rust interpreter operating over the exact same dense, pointer-free `(destination, router, context)` integer tables uploaded to the GPU.

Our first OpenCL kernel (`realize`) assigned one work item per network realization, looping sequentially over all $F$ flows and accumulating `u128` loads directly into global memory. It matched the Rust oracle at $n = 8, 16, 64$, then failed at $n = 256$ SprayPoint with OpenCL `-5` (`CL_OUT_OF_RESOURCES`) and a Linux `i915` GPU context reset ([`RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/RESULTS.md)): divergent per-realization loops and strided global writes tripped the driver hang-check watchdog.

Inverting the layout in `trace_flows` (`parallel-flow-v3-resident-batch-host-reduction`) fixed the hang:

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

Assigning one lane per `(realization, flow)` pair, writing coalesced step-major edge IDs (`output[(2 + step) * count + item]`) while keeping the FIB resident on device, and performing `u128` reduction on the host CPU eliminated all resets and matched all `4,096` archived realizations across four completed campaign jobs bit-for-bit.

---

## 2. Package Power Contention and Single-Thread vs. Package Throughput

In our first benchmark—run while the 12-worker CPU campaign continued in the background ([`RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/RESULTS.md))—`Flat CPU` beat the Arc 140T by `3.5×` even at $n = 256$ SprayPoint (`272.4 ms` vs. `962.2 ms`). On an Intel Core Ultra 7 255H laptop, however, 12 active CPU workers and the integrated Arc 140T share the same package power budget, memory bus, and thermal envelope.

Pausing `spraypoint-regime-v1.service` (`MainPID=0`) and running 22 paired repetitions in two alternating-order passes from $n = 8$ to $n = 1{,}024$ isolated true single-batch latency ([`PAUSED-RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/PAUSED-RESULTS.md), [`512-RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/512-RESULTS.md), [`1024-RESULTS.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/gpu/1024-RESULTS.md)):

| Routers ($n$) | Strategy | Original Rust tracer | Flat CPU (1 thread) | Arc 140T OpenCL + host reduce | Lower single-batch latency (22 reps) |
| ---: | --- | ---: | ---: | ---: | --- |
| **8** | SprayPoint | `2.69 ms` | **`1.24 ms`** | `3.04 ms` | Flat CPU (`2.45×`) |
| **16** | SprayPoint | `7.49 ms` | **`3.06 ms`** | `4.18 ms` | Flat CPU (`1.37×`) |
| **64** | SprayPoint | `63.10 ms` | **`10.97 ms`** | `12.66 ms` | Flat CPU (`1.15×`) |
| **256** | SprayPoint | `455.51 ms` | **`50.39 ms`** | `52.16 ms` | Near-tie (`1.04×`, GPU won 10/22) |
| **512** | SprayPoint | `3,925.1 ms` | `648.0 ms` | **`280.4 ms`** | **GPU (`2.31×`, won 22/22, `14×` vs orig)** |
| **512** | `SPF-ECMP` | `2,360.3 ms` | **`141.7 ms`** | `183.0 ms` | Flat CPU (`1.29×`, won 18/22) |
| **1,024** | SprayPoint | `5,883.5 ms` | `474.3 ms` | **`237.3 ms`** | **GPU (`2.00×`, won 22/22, `24.8×` vs orig)** |
| **1,024** | `SPF-ECMP` | `3,388.7 ms` | **`160.8 ms`** | `186.7 ms` | Flat CPU (`1.16×`, won 15/22) |

*(Note: $n = 256, 512, 1024$ were separate desktop runs; compare columns within each row rather than fitting a cross-row curve.)*

Without background CPU contention, $n = 256$ was a tie (`50.4` vs. `52.2 ms`), and at $n = 512$ and $n = 1{,}024$ SprayPoint the whole iGPU beat **1 thread** of `Flat CPU` by `2.0–2.3×` (`22/22` reps), because longer SprayPoint walks and multi-ticket `BLAKE3` loops amortize OpenCL transfer overhead while short `SPF-ECMP` walks stay L2/L3-resident on CPU.

At the **package throughput** level, thread count decides the deployment choice: the table pits the entire integrated GPU against a single CPU core, whereas 12 parallel `Flat CPU` workers across the Core Ultra 7 255H’s CPU cores deliver ~`3–4×` higher aggregate batch throughput than the iGPU even before shared-SoC power contention. Because `regime-v1` capped at $n = 256$ and mixed thousands of small-$n$ and `SPF-ECMP` jobs across 12 workers, we shipped multi-worker `Flat CPU` (`9×` faster per core than the original tracer, zero driver contention).

---

## 3. Guarded Hot-Swaps via `systemd` Timers

We applied execution upgrades as audited amendments without modifying the frozen `analysis/regime_*.py` modules:

1. **Activating `flat-cpu-v1` ([`experiments/flat-cpu/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/flat-cpu/README.md)):** Before switching live batches, `campaign.py validate` replayed `24,576` samples across 24 archived batches ($n = 8\dots 256$, intact and faulted states, all strategies) and required 100% byte-identical outputs. After resuming `spraypoint-regime-v1.service` with `--workers 12`, the original frozen binary’s `replay-job` verified a freshly written `flat-cpu` checkpoint (`n=48, d=8, p=8/h=8/ℓ=2`) byte-for-byte.
2. **SQLite WAL summary cache ([`experiments/selection/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/selection/README.md)):** Profiling a 768-job slice of the 2-hour `select` stage showed `12.9` of `14.1 s` spent decompressing `.json.gz` files and rebuilding `compact_summary` dicts (`0.15 s` in statistics) due to 619 misses in a 64-entry dict cache across 520 graph groups. Moving summaries into a SHA-256-keyed, source-versioned SQLite WAL cache (`selector.py`) sped warm passes up `21–22×`.
3. **Self-verifying handoff (`handoff.py arm` in [`cached-campaign/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/cached-campaign/README.md)):** A transient `systemd --user` timer polled every 30 seconds under five preflight gates, requiring both a shadow pass and the live original pass to complete with `reference_equal: true` across all 520 graph groups before swapping the service:
   - *Attempt 1 (`21:09`):* Shadow pass finished 21 minutes ahead of the live pass (`21:30`), saw no reference output yet, and waited without touching the running service.
   - *Attempt 2:* Preflight caught a missing `labelg` Nix binary in the transient unit’s `PATH`, aborted cleanly before stopping the service, and logged the failed receipt.
   - *Attempt 3 (`21:33`):* Verified byte-identical candidate scores and digests across all 520 groups, swapped the executor in, finished the live verification pass in `171.1 s` instead of `122 min` (~`43×` speedup), and disarmed its own timer.

*(A read-only `/proc` + cgroup profiler in [`utilization/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/utilization/README.md) also explained why 12 Python threads under `CPUQuota=1200%` averaged `3.91` active cores: `56.7%` of samples sat in `futex_do_wait`, `19.6%` waited on subprocess pipes, and `8.1%` contended on cache locks under `ThreadPoolExecutor.map` head-of-line blocking.)*

---

## 4. Day 14, `diameter = 10`, and `"10" < "2"`

On September 22, 2026, `regime-v1` finished all discovery, validation, control, and reference simulations. Report replay passed; final feature verification aborted with `ValueError: feature replay differs`.

[`experiments/verification/diagnose.py`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/verification/diagnose.py) isolated the first mismatch among `3,083` scored topologies: `01232684…`, a 128-node graph of **diameter 10** ([`verification/README.md`](https://github.com/Reasonable-Solutions/spraypoint-at-home/blob/main/experiments/verification/README.md)). Every eigenvalue, residual, and rational betweenness count matched to the bit; the sole diff was `distance_histogram`:

- In memory, `structural_features()` built `distance_histogram` as `dict[int, int]`: `{1: 192, 2: 540, ..., 9: 84, 10: 12}`.
- On write, `json.dumps(obj, sort_keys=True)` sorted integer keys numerically (`1, 2, ..., 9, 10`) and emitted JSON string keys.
- On reload, `json.loads()` returned `dict[str, int]`, which canonical re-serialization sorted lexicographically (`"1", "10", "2", ..., "9"`).

For diameters `1..=9`, numeric and ASCII orders coincide, so every smoke test up to $n = 64$ passed. Auditing all `3,083` archived graph scores (`audit.py`) confirmed that `261` graphs had diameter $\ge 10$ and differed exclusively by string-vs.-int key order, with zero numerical discrepancies. A 5-line verification adapter (`feature-json-v1`, normalizing freshly computed histogram keys to `str` before canonical byte comparison and recording the amendment inside `verification.json.gz`) completed verification across all `2,926,835` artifacts.

With `regime-v1` sealed, our offline models made a direct dataplane prediction: on a regular expander, a single pinned TCP socket per pair loses under SprayPoint, whereas splitting or migrating flows across paths unlocks large permutation and elephant gains while `all-pairs` remains a negative control. [Part 8](08-ordered-chaos-at-home.md) tests that prediction on unmodified Linux router FIBs with a 638-line host `tc` eBPF shim and Linux MPTCP.

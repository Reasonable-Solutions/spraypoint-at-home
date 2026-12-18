"""Offline MoE LLM KV-cache & expert-weight cache trace calculator for `Chernoff-MM`.

Evaluates two-counter `Chernoff-Sketch` (`sum_d`, `sum_d2`) and its causal walk-forward
convex-hedging safeguard `Chernoff-AutoBlend` against:
  - `Uniform-1/K` (equal-weight K-replica consistent hashing / standard EPLB splitting)
  - `Cap-Prop`    (capacity-proportional K-replica consistent hashing)
  - `LP-MinMax`   (expected-rate traffic-engineering / token-rate LP)
  - `MILP-Det`    (exact `{0, 1}` single-replica pinning via HiGHS)

across two open production-grade MoE LLM caching & routing datasets (no GPUs required):
  1. Mooncake / Kimi MoE Production Prefix KV-Cache Traces (USENIX FAST '25 Best Paper,
     `kvcache-ai/Mooncake`, 35,639 chronological requests with 512-token prefix `hash_ids`):
       - Suite 1: `toolagent_trace.jsonl` (23,608 multi-turn agent/tool requests, 55.3% KV reuse)
       - Suite 2: `conversation_trace.jsonl` (12,031 blind-session chat requests, 36.6% KV reuse)
  2. Qwen3.6-35B-A3B (`Sage-A1.5`, 40 layers x 256 routed experts, top-8) Expert Routing Traces
     (`carlosfelipe/moe-anywhere-routing-traces`, Apache-2.0, 760,720 layer-token rows =
     6,085,760 routed expert activations across 10 task domains):
       - Suite 3: Tiered GPU HBM Expert-Weight Offloading Cache (`MoE-Infinity` / `--moe-cache-mib`
         regime, avg 64/256 experts/layer cached in GPU HBM across 10 concurrent task domains)
       - Suites 4a/4b: Layer-20 Wide-EP Redundant Hot-Expert (`EPLB`) `All-to-All` Token Dispatch
         (homogeneous 16-GPU EP pod and heterogeneous 16-GPU pool)

Usage:
  nix develop -c python3 analysis/chernoff_moe_llm_trace.py --download
  nix develop -c python3 analysis/chernoff_moe_llm_trace.py
"""

from __future__ import annotations

import argparse
from collections import OrderedDict
import json
from pathlib import Path
import time
import urllib.request

import numpy as np

from chernoff_benchmarks import solve_milp_assignment, solve_minmax_lp
from chernoff_cdn_trace import (
    build_burst_sketches,
    build_k_replica_mask,
    splitmix64_uniform,
)
from chernoff_mm import (
    blend_bipartite_weights,
    exact_chernoff_bound_bipartite,
    solve_bipartite_chernoff,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TRACE_DIR = REPO_ROOT / "target" / "moe-llm-traces"

PUBLIC_MOE_TRACES = {
    "mooncake-conversation.jsonl": (
        "https://raw.githubusercontent.com/kvcache-ai/Mooncake/main/"
        "FAST25-release/traces/conversation_trace.jsonl"
    ),
    "mooncake-toolagent.jsonl": (
        "https://raw.githubusercontent.com/kvcache-ai/Mooncake/main/"
        "FAST25-release/traces/toolagent_trace.jsonl"
    ),
    "e1-sage-a1.5.parquet": (
        "https://huggingface.co/datasets/carlosfelipe/moe-anywhere-routing-traces/"
        "resolve/main/e1-sage-a1.5.parquet"
    ),
}

POLICIES = (
    "Uniform-1/K",
    "Cap-Prop",
    "LP-MinMax",
    "MILP-Det",
    "Chernoff-Sketch",
    "Chernoff-AutoBlend",
)


def download_moe_traces(trace_dir: Path) -> None:
    """Download public Mooncake KV-cache JSONLs and Qwen3.6-35B-A3B MoE Parquet trace."""
    trace_dir.mkdir(parents=True, exist_ok=True)
    for filename, url in PUBLIC_MOE_TRACES.items():
        dst = trace_dir / filename
        if not dst.exists():
            req = urllib.request.Request(url, headers={"User-Agent": "chernoff-mm-bench/1.0"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                dst.write_bytes(resp.read())


def compute_server_cache_slots(
    caps: np.ndarray,
    uniq_items: int,
    cache_frac: float,
    *,
    cluster_total_cache: bool,
) -> list[int]:
    """Compute per-GPU HBM LRU cache slot capacities scaled to each GPU's hardware tier."""
    n_srv = len(caps)
    if cluster_total_cache:
        tot_slots = max(n_srv * 8, int(round(cache_frac * uniq_items)))
        return [max(4, int(round(tot_slots * float(c) / float(caps.sum())))) for c in caps]
    mean_c = float(caps.mean())
    return [
        max(8, int(round(cache_frac * uniq_items * (float(c) / mean_c)))) for c in caps
    ]


def eval_hbm_lru_and_miss_work(
    cache_item_lists: list[list[int]],
    raw_demands: np.ndarray,
    servers: np.ndarray,
    srv_slots: list[int],
    *,
    unit_item_cost: float | None = None,
    min_miss_work: float = 0.032,
) -> tuple[float, np.ndarray]:
    """Simulate chronological per-GPU HBM LRU cache misses and residual miss-induced work."""
    caches = [OrderedDict() for _ in range(len(srv_slots))]
    tot_items = 0
    miss_items = 0
    miss_work = np.zeros(len(cache_item_lists), dtype=np.float64)

    for idx, (items, raw_d, s_id) in enumerate(
        zip(cache_item_lists, raw_demands.tolist(), servers.tolist())
    ):
        od = caches[s_id]
        cap_s = srv_slots[s_id]
        tot_items += len(items)
        misses = 0
        for it in items:
            if it in od:
                od.move_to_end(it)
            else:
                misses += 1
                while len(od) >= cap_s and od:
                    od.popitem(last=False)
                od[it] = None
        miss_items += misses
        if unit_item_cost is not None:
            miss_work[idx] = max(misses * unit_item_cost, min_miss_work)
        else:
            miss_work[idx] = raw_d * (misses / max(len(items), 1))

    return miss_items / max(tot_items, 1), miss_work


def evaluate_moe_cache_stream(
    buckets: np.ndarray,
    sticky_keys: np.ndarray,
    demands: np.ndarray,
    caps: np.ndarray,
    *,
    cache_item_lists: list[list[int]] | None = None,
    mask: np.ndarray | None = None,
    n_buckets: int = 64,
    k_rep: int = 3,
    n_epochs: int = 8,
    bursts_per_epoch: int = 20,
    burst_horizon_scaling: bool = True,
    cache_frac: float = 0.30,
    cluster_total_cache: bool = True,
    unit_item_cost: float | None = None,
    salts: tuple[int, ...] = (11, 22, 33, 44),
) -> dict[str, dict[str, float]]:
    """Run causal out-of-sample epoch-t -> epoch-(t+1) evaluation across all six policies."""
    n_srv = len(caps)
    if mask is None:
        mask = build_k_replica_mask(n_buckets, n_srv, k_rep, seed=101)
    else:
        n_buckets = mask.shape[0]
    cost = (1.0 / caps)[None, :] * np.ones((n_buckets, 1))
    ep_edges = np.linspace(0, len(demands), n_epochs + 1, dtype=int)

    req_peaks: dict[str, list[float]] = {p: [] for p in POLICIES}
    key_peaks: dict[str, list[float]] = {p: [] for p in POLICIES}
    analytic_b: dict[str, list[float]] = {p: [] for p in POLICIES}
    chosen_lambdas: list[float] = []

    x_unif = mask.astype(float)
    x_unif /= x_unif.sum(axis=1, keepdims=True)
    x_cap = mask.astype(float) * caps[None, :]
    x_cap /= x_cap.sum(axis=1, keepdims=True)

    scale = (1.0 / bursts_per_epoch) if burst_horizon_scaling else 1.0
    prev_x_ch: np.ndarray | None = None
    last_weights: dict[str, np.ndarray] = {}

    for ep in range(n_epochs - 1):
        i0, i1 = int(ep_edges[ep]), int(ep_edges[ep + 1])
        j0, j1 = int(ep_edges[ep + 1]), int(ep_edges[ep + 2])

        b_tr = buckets[i0:i1]
        s_tr = demands[i0:i1]
        sum_d = np.bincount(b_tr, weights=s_tr, minlength=n_buckets).astype(float)
        sum_d2 = np.bincount(b_tr, weights=s_tr * s_tr, minlength=n_buckets).astype(
            float
        )
        sketches = build_burst_sketches(sum_d, sum_d2, burst_scale=scale)

        m_cost = np.array([sk.sum_d for sk in sketches])[:, None] * cost
        x_lp = solve_minmax_lp(m_cost, mask)
        if x_lp is None:
            x_lp = x_cap.copy()
        x_milp, _ = solve_milp_assignment(
            m_cost, mask, np.ones(n_buckets, dtype=bool), time_limit=1.0
        )
        if x_milp is None:
            x_milp = x_lp.copy()
        x_ch = solve_bipartite_chernoff(cost, mask, sketches)["x"]

        if prev_x_ch is None:
            lam_star = 0.25
        else:
            tr_edges = np.linspace(i0, i1, bursts_per_epoch + 1, dtype=int)
            u_tr = splitmix64_uniform(np.arange(i0, i1, dtype=np.int64), 77)
            best_score = float("inf")
            lam_star = 0.0
            for lam in np.linspace(0.0, 1.0, 21):
                x_cand = blend_bipartite_weights(prev_x_ch, x_cap, float(lam))
                cdf = np.cumsum(x_cand, axis=1)
                cdf[:, -1] = 1.0 + 1e-9
                srv = np.argmax(u_tr[:, None] < cdf[b_tr], axis=1)
                peaks = []
                for bi in range(bursts_per_epoch):
                    a0 = int(tr_edges[bi] - i0)
                    a1 = int(tr_edges[bi + 1] - i0)
                    if a1 <= a0:
                        continue
                    lp_s = max(float(s_tr[a0:a1].sum() / caps.sum()), 1e-9)
                    ld = (
                        np.bincount(srv[a0:a1], weights=s_tr[a0:a1], minlength=n_srv)
                        / caps
                    )
                    peaks.append(float(ld.max()) / lp_s)
                arr = np.asarray(peaks, dtype=float)
                score = 0.5 * float(arr.mean()) + 0.5 * float(np.percentile(arr, 95))
                if score < best_score - 1e-9:
                    best_score = score
                    lam_star = float(lam)

        chosen_lambdas.append(lam_star)
        prev_x_ch = x_ch
        x_auto = blend_bipartite_weights(x_ch, x_cap, lam_star)

        w_map = {
            "Uniform-1/K": x_unif,
            "Cap-Prop": x_cap,
            "LP-MinMax": x_lp,
            "MILP-Det": x_milp,
            "Chernoff-Sketch": x_ch,
            "Chernoff-AutoBlend": x_auto,
        }
        if ep == n_epochs - 2:
            last_weights = w_map

        burst_edges = np.linspace(j0, j1, bursts_per_epoch + 1, dtype=int)
        req_ids = np.arange(j0, j1, dtype=np.int64)
        b_te = buckets[j0:j1]
        s_te = demands[j0:j1]
        for salt in salts:
            u_req = splitmix64_uniform(req_ids, salt)
            u_key = splitmix64_uniform(sticky_keys[j0:j1], salt)
            for p, xm in w_map.items():
                cdf = np.cumsum(xm, axis=1)
                cdf[:, -1] = 1.0 + 1e-9
                rc = cdf[b_te]
                sr_req = np.argmax(u_req[:, None] < rc, axis=1)
                sr_key = np.argmax(u_key[:, None] < rc, axis=1)
                for bi in range(bursts_per_epoch):
                    a0 = int(burst_edges[bi] - j0)
                    a1 = int(burst_edges[bi + 1] - j0)
                    if a1 <= a0:
                        continue
                    lp_s = max(float(s_te[a0:a1].sum() / caps.sum()), 1e-9)
                    ld_r = (
                        np.bincount(sr_req[a0:a1], weights=s_te[a0:a1], minlength=n_srv)
                        / caps
                    )
                    ld_k = (
                        np.bincount(sr_key[a0:a1], weights=s_te[a0:a1], minlength=n_srv)
                        / caps
                    )
                    req_peaks[p].append(float(ld_r.max()) / lp_s)
                    key_peaks[p].append(float(ld_k.max()) / lp_s)

        mb0, mb1 = int(burst_edges[0]), int(burst_edges[1])
        te_items: list[list[float]] = [[] for _ in range(n_buckets)]
        for bb, ss in zip(buckets[mb0:mb1].tolist(), demands[mb0:mb1].tolist()):
            te_items[bb].append(float(ss))
        lp_ref = max(float(demands[mb0:mb1].sum() / caps.sum()), 1e-9)
        for p, xm in w_map.items():
            bv, _ = exact_chernoff_bound_bipartite(xm, cost, te_items, mask)
            analytic_b[p].append(bv / lp_ref)

    j0, j1 = int(ep_edges[-2]), int(ep_edges[-1])
    u_req0 = splitmix64_uniform(np.arange(j0, j1, dtype=np.int64), salts[0])
    u_key0 = splitmix64_uniform(sticky_keys[j0:j1], salts[0])
    c_edges = np.linspace(0, j1 - j0, bursts_per_epoch + 1, dtype=int)

    srv_slots: list[int] = []
    if cache_item_lists is not None:
        uniq_items = len({it for sub in cache_item_lists[j0:j1] for it in sub})
        srv_slots = compute_server_cache_slots(
            caps, uniq_items, cache_frac, cluster_total_cache=cluster_total_cache
        )

    out: dict[str, dict[str, float]] = {}
    for p in POLICIES:
        xm = last_weights[p]
        cdf = np.cumsum(xm, axis=1)
        cdf[:, -1] = 1.0 + 1e-9
        sr_req = np.argmax(u_req0[:, None] < cdf[buckets[j0:j1]], axis=1)
        sr_key = np.argmax(u_key0[:, None] < cdf[buckets[j0:j1]], axis=1)

        mr_req, mr_key, mp_req, mp_key = 0.0, 0.0, 0.0, 0.0
        if cache_item_lists is not None:
            for mode_idx, srv_arr in enumerate((sr_req, sr_key)):
                miss_ratio, miss_work = eval_hbm_lru_and_miss_work(
                    cache_item_lists[j0:j1],
                    demands[j0:j1],
                    srv_arr,
                    srv_slots,
                    unit_item_cost=unit_item_cost,
                )
                pks = []
                for bi in range(bursts_per_epoch):
                    a0, a1 = int(c_edges[bi]), int(c_edges[bi + 1])
                    if a1 <= a0:
                        continue
                    lp_s = max(float(demands[j0 + a0 : j0 + a1].sum() / caps.sum()), 1e-9)
                    ld = (
                        np.bincount(
                            srv_arr[a0:a1], weights=miss_work[a0:a1], minlength=n_srv
                        )
                        / caps
                    )
                    pks.append(float(ld.max()) / lp_s)
                stall_p95 = float(np.percentile(pks, 95))
                if mode_idx == 0:
                    mr_req, mp_req = miss_ratio, stall_p95
                else:
                    mr_key, mp_key = miss_ratio, stall_p95

        rp = np.asarray(req_peaks[p], dtype=float)
        kp = np.asarray(key_peaks[p], dtype=float)
        out[p] = {
            "analytic_bound": float(np.mean(analytic_b[p])),
            "req_peak_mean": float(rp.mean()),
            "req_peak_p95": float(np.percentile(rp, 95)),
            "key_peak_mean": float(kp.mean()),
            "key_peak_p95": float(np.percentile(kp, 95)),
            "hbm_miss_req": float(mr_req),
            "hbm_miss_sticky": float(mr_key),
            "miss_stall_req_p95": float(mp_req),
            "miss_stall_sticky_p95": float(mp_key),
            "blend_lambda_mean": (
                float(np.mean(chosen_lambdas))
                if p == "Chernoff-AutoBlend"
                else (1.0 if p == "Cap-Prop" else 0.0)
            ),
        }
    return out


def load_mooncake_trace(path: Path) -> list[dict]:
    with path.open() as f:
        rows = [json.loads(line) for line in f if line.strip()]
    rows.sort(key=lambda r: r["timestamp"])
    return rows


def build_mooncake_streams(
    rows: list[dict], *, n_buckets: int = 64, template_prefix_aware: bool = True
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[list[int]]]:
    """Extract ring buckets, session-sticky root keys, prefill kTok demands, and 512-tok blocks."""
    h0 = np.array(
        [r["hash_ids"][0] if r["hash_ids"] else 0 for r in rows], dtype=np.int64
    )
    h1 = np.array(
        [
            r["hash_ids"][1]
            if len(r["hash_ids"]) > 1
            else (r["hash_ids"][0] if r["hash_ids"] else i)
            for i, r in enumerate(rows)
        ],
        dtype=np.int64,
    )
    if template_prefix_aware:
        n_sub = max(2, n_buckets // 4)
        base = (splitmix64_uniform(h0, 0xABCDE) * n_buckets).astype(np.int64)
        sub = (splitmix64_uniform(h1, 0x55555) * n_sub).astype(np.int64)
        buckets = (base + sub) % n_buckets
    else:
        buckets = np.clip(
            (splitmix64_uniform(h1, 0x12345) * n_buckets).astype(np.int64),
            0,
            n_buckets - 1,
        )
    demands_ktok = np.array(
        [max(float(r["input_length"]), 1.0) / 1e3 for r in rows], dtype=np.float64
    )
    block_lists = [list(r["hash_ids"]) for r in rows]
    return buckets, h1, demands_ktok, block_lists


def load_qwen_moe_streams(path: Path):
    """Load Qwen3.6-35B-A3B (`Sage-A1.5`) 40x256 top-8 MoE Parquet trace into cache & EPLB streams."""
    import pyarrow.parquet as pq

    tbl = pq.read_table(path)
    pids = np.asarray(tbl["prompt_id"].to_pylist(), dtype=np.int64)
    tasks = tbl["task"].to_pylist()
    exps = np.asarray(tbl["experts"].to_pylist(), dtype=np.int64)
    weights = np.asarray(tbl["weights"].to_pylist(), dtype=np.float64)

    n_tok = len(pids) // 40
    tok_pids = pids[0::40]
    tok_tasks = tasks[0::40]
    layer_offsets = (np.arange(40, dtype=np.int64) * 256)[:, None]
    tok_exp_ids = (exps.reshape(n_tok, 40, 8) + layer_offsets[None, :, :]).reshape(
        n_tok, 320
    )
    tok_exps_3d = exps.reshape(n_tok, 40, 8)
    tok_weights = weights.reshape(n_tok, 40, 8)

    heavy_tasks = {"code", "math", "reasoning", "tools"}
    task_to_id = {t: idx for idx, t in enumerate(sorted(set(tok_tasks)))}
    by_pid: dict[int, list[int]] = {}
    for ti in range(n_tok):
        by_pid.setdefault(int(tok_pids[ti]), []).append(ti)

    # Interleave steps concurrently across all 10 task domains so all domains remain active across epochs
    heavy_by_step: dict[int, list[tuple[int, int, list[int]]]] = {}
    light_by_step: dict[int, list[tuple[int, int, list[int]]]] = {}
    for p in sorted(by_pid):
        seq = by_pid[p]
        t_name = tok_tasks[seq[0]]
        tid = task_to_id[t_name]
        step = 16 if t_name in heavy_tasks else 1
        for s_idx, off in enumerate(range(0, len(seq), step)):
            ev = (tid, p, seq[off : off + step])
            if t_name in heavy_tasks:
                heavy_by_step.setdefault(s_idx, []).append(ev)
            else:
                light_by_step.setdefault(s_idx, []).append(ev)

    heavy_events = [ev for k in sorted(heavy_by_step) for ev in heavy_by_step[k]]
    light_events = [ev for k in sorted(light_by_step) for ev in light_by_step[k]]

    merged_events: list[tuple[int, int, list[int]]] = []
    hi, li = 0, 0
    nh, nl = len(heavy_events), len(light_events)
    for step_i in range(nh + nl):
        if hi < nh and (li >= nl or hi * (nh + nl) <= step_i * nh):
            merged_events.append(heavy_events[hi])
            hi += 1
        else:
            merged_events.append(light_events[li])
            li += 1

    # Suite 3: Multi-domain GPU HBM expert-weight offloading stream
    off_b, off_key, off_dem, off_items = [], [], [], []
    for tid, p, sl in merged_events:
        off_b.append((tid * 6 + (p % 6)) % 64)
        off_key.append(p)
        off_dem.append(float(len(sl)))
        off_items.append(list(dict.fromkeys(tok_exp_ids[sl].ravel().tolist())))

    # Suite 4: Layer-20 Wide-EP redundant hot-expert (`EPLB`) dispatch stream
    l20_cnt = np.bincount(tok_exps_3d[:, 20, :].ravel(), minlength=256)
    top16 = np.argsort(l20_cnt)[::-1][:16]
    exp_slot = {int(e): idx for idx, e in enumerate(top16)}

    eplb_b, eplb_key, eplb_dem = [], [], []
    for tid, p, sl in merged_events:
        src_tier = (tid % 2) + (2 if len(sl) > 1 else 0)
        slot_w: dict[int, float] = {}
        for tok_i in sl:
            for k_idx in range(8):
                eid = int(tok_exps_3d[tok_i, 20, k_idx])
                s_id = exp_slot.get(eid)
                if s_id is not None:
                    slot_w[s_id] = slot_w.get(s_id, 0.0) + float(
                        tok_weights[tok_i, 20, k_idx]
                    )
        for s_id, w_sum in slot_w.items():
            eplb_b.append(s_id * 4 + src_tier)
            eplb_key.append(p * 16 + s_id)
            eplb_dem.append(w_sum)

    return (
        (
            np.asarray(off_b, dtype=np.int64),
            np.asarray(off_key, dtype=np.int64),
            np.asarray(off_dem, dtype=np.float64),
            off_items,
        ),
        (
            np.asarray(eplb_b, dtype=np.int64),
            np.asarray(eplb_key, dtype=np.int64),
            np.asarray(eplb_dem, dtype=np.float64),
        ),
    )


def print_moe_table(
    title: str, res: dict[str, dict[str, float]], *, show_cache: bool = True
) -> None:
    print(f"\n=== {title} ===")
    if show_cache:
        print(
            f"{'Policy':<18} | {'Analytic B*':>11} | {'Req-Hash mean/p95':>17} | "
            f"{'Sticky mean/p95':>17} | {'HBM Miss(Req/Stk)':>18} | {'MissStall p95':>15}"
        )
        print("-" * 111)
        for p, m in res.items():
            print(
                f"{p:<18} | {m['analytic_bound']:11.3f} | "
                f"{m['req_peak_mean']:7.3f} / {m['req_peak_p95']:7.3f} | "
                f"{m['key_peak_mean']:7.3f} / {m['key_peak_p95']:7.3f} | "
                f"{m['hbm_miss_req'] * 100:8.2f}%/{m['hbm_miss_sticky'] * 100:7.2f}% | "
                f"{m['miss_stall_req_p95']:6.3f} / {m['miss_stall_sticky_p95']:6.3f}"
            )
    else:
        print(
            f"{'Policy':<18} | {'Analytic B*':>11} | {'Batch-Hash mean/p95':>19} | "
            f"{'Stream-Sticky mean/p95':>22}"
        )
        print("-" * 79)
        for p, m in res.items():
            print(
                f"{p:<18} | {m['analytic_bound']:11.3f} | "
                f"{m['req_peak_mean']:8.3f} / {m['req_peak_p95']:8.3f} | "
                f"{m['key_peak_mean']:9.3f} / {m['key_peak_p95']:10.3f}"
            )
    print(
        f"  (causal walk-forward mean lambda* = {res['Chernoff-AutoBlend']['blend_lambda_mean']:.2f})"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--trace-dir",
        type=Path,
        default=DEFAULT_TRACE_DIR,
        help="Directory storing downloaded public Mooncake & Qwen3.6 MoE traces",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Download public Mooncake FAST'25 & Qwen3.6-35B-A3B MoE traces if missing",
    )
    args = parser.parse_args()

    if args.download:
        download_moe_traces(args.trace_dir)

    missing = [f for f in PUBLIC_MOE_TRACES if not (args.trace_dir / f).exists()]
    if missing:
        raise SystemExit(
            f"Missing MoE trace files {missing} in {args.trace_dir}; re-run with --download."
        )

    t0 = time.time()
    caps_het = np.array([4.0] * 4 + [2.5] * 6 + [1.0] * 6, dtype=float)

    # 1. Mooncake / Kimi Production ToolAgent Prefix KV-Cache (23,608 requests)
    tool_rows = load_mooncake_trace(args.trace_dir / "mooncake-toolagent.jsonl")
    tb, tk, td, ti = build_mooncake_streams(tool_rows, template_prefix_aware=True)
    r_tool = evaluate_moe_cache_stream(
        tb,
        tk,
        td,
        caps_het,
        cache_item_lists=ti,
        cache_frac=0.30,
        cluster_total_cache=True,
        unit_item_cost=0.512,
    )
    print_moe_table(
        "1. Mooncake Kimi ToolAgent Prefix KV-Cache (23,608 reqs, raw h0+h1, Het 16-GPU, K=3)",
        r_tool,
    )

    # 2. Mooncake / Kimi Production Conversation Blind-Session KV-Cache (12,031 requests)
    conv_rows = load_mooncake_trace(args.trace_dir / "mooncake-conversation.jsonl")
    cb, ck, cd, ci = build_mooncake_streams(conv_rows, template_prefix_aware=False)
    r_conv = evaluate_moe_cache_stream(
        cb,
        ck,
        cd,
        caps_het,
        cache_item_lists=ci,
        cache_frac=0.30,
        cluster_total_cache=True,
        unit_item_cost=0.512,
    )
    print_moe_table(
        "2. Mooncake Kimi Conversation Blind-Session KV-Cache (12,031 reqs, blind h1, Het 16-GPU, K=3)",
        r_conv,
    )

    # 3 & 4. Qwen3.6-35B-A3B (`Sage-A1.5`, 40x256 top-8) HBM Expert-Weight Cache & Wide-EP EPLB
    (ob, ok, od, oi), (eb, ek, ed) = load_qwen_moe_streams(
        args.trace_dir / "e1-sage-a1.5.parquet"
    )
    r_off = evaluate_moe_cache_stream(
        ob,
        ok,
        od,
        caps_het,
        cache_item_lists=oi,
        bursts_per_epoch=25,
        cache_frac=0.25,
        cluster_total_cache=False,
    )
    print_moe_table(
        f"3. Qwen3.6-35B-A3B Tiered GPU HBM Expert-Weight Cache ({len(od)} steps, 6.09M exp ops, Het 16-GPU)",
        r_off,
    )

    eplb_mask = np.repeat(build_k_replica_mask(16, 16, 3, seed=202), 4, axis=0)
    r_eplb_hom = evaluate_moe_cache_stream(
        eb,
        ek,
        ed,
        np.ones(16, dtype=float),
        mask=eplb_mask,
        bursts_per_epoch=25,
    )
    print_moe_table(
        f"4a. Qwen3.6-35B-A3B Layer-20 Wide-EP EPLB ({len(ed)} hot-exp dispatches, Homog 16-GPU, K=3)",
        r_eplb_hom,
        show_cache=False,
    )

    caps_ep_het = np.array([2.0] * 4 + [1.5] * 6 + [1.0] * 6, dtype=float)
    r_eplb_het = evaluate_moe_cache_stream(
        eb,
        ek,
        ed,
        caps_ep_het,
        mask=eplb_mask,
        bursts_per_epoch=25,
    )
    print_moe_table(
        f"4b. Qwen3.6-35B-A3B Layer-20 Wide-EP EPLB ({len(ed)} hot-exp dispatches, Het 16-GPU, K=3)",
        r_eplb_het,
        show_cache=False,
    )

    print(
        f"\nCompleted offline MoE LLM KV-cache & expert-cache calculation in {time.time() - t0:.1f}s."
    )


if __name__ == "__main__":
    main()

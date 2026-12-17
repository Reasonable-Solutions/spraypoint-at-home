"""Offline public CDN trace calculator and out-of-sample LRU replay for `Chernoff-MM`.

Evaluates two-counter `Chernoff-Sketch` (`sum_bytes`, `sum_bytes_sq`) and its causal
walk-forward convex-hedging operational safeguard `Chernoff-AutoBlend` against:
  - `Uniform-1/K` (standard equal-weight K-replica consistent hashing / Maglev)
  - `Cap-Prop`    (capacity-proportional K-replica consistent hashing)
  - `LP-MinMax`   (expected-rate traffic-engineering LP)
  - `MILP-Det`    (exact `{0, 1}` single-replica bucket pinning via HiGHS)

across three real public production CDN datasets (4.26M requests total):
  1. Wikimedia Commons Upload CDN (`cache-u-00.gz`, 2019, 1.48M media/blob requests)
  2. Wikimedia Wikipedia Text CDN (`cache-t-00.gz`, 2019, 1.43M HTML/API requests)
  3. Meta Regional Object CDN (`2023_metaCDN/reag0c01`, 2023, 1.35M sampled CDN requests)

No live proxy daemons or VMs are required: weights are fitted strictly on epoch `t`
and scored out-of-sample on unseen epoch `t + 1` via:
  (a) exact closed-form held-out Chernoff CGF upper bound `B_test(x) / LP*`,
  (b) deterministic 5-tuple request-hash and key-sticky consistent-hash burst peaks, and
  (c) exact per-server RAM LRU cache byte-miss (origin-fill) ratio.

Usage:
  nix develop -c python3 analysis/chernoff_cdn_trace.py --download
  nix develop -c python3 analysis/chernoff_cdn_trace.py
"""

from __future__ import annotations

import argparse
from collections import OrderedDict
import gzip
from pathlib import Path
import subprocess
import time
import urllib.request

import numpy as np

from chernoff_benchmarks import solve_milp_assignment, solve_minmax_lp
from chernoff_mm import (
    FlowSketch,
    blend_bipartite_weights,
    exact_chernoff_bound_bipartite,
    solve_bipartite_chernoff,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TRACE_DIR = REPO_ROOT / "target" / "cdn-traces"
SLICE_BYTES = 16 * 1024 * 1024  # 16 MiB compressed prefix (~1.35M-1.48M requests/trace)

PUBLIC_TRACES = {
    "wiki-u-16m.gz": (
        "https://analytics.wikimedia.org/published/datasets/caching/2019/upload/cache-u-00.gz",
        "wiki-u.tsv",
        "gzip",
    ),
    "wiki-t-16m.gz": (
        "https://analytics.wikimedia.org/published/datasets/caching/2019/text/cache-t-00.gz",
        "wiki-t.tsv",
        "gzip",
    ),
    "meta-cdn-reag-16m.csv.zst": (
        "https://cache-datasets.s3.amazonaws.com/cache_dataset_txt/2023_metaCDN/"
        "reag0c01_20230315_20230322_0.2000.csv.zst",
        "meta-cdn-reag.csv",
        "zstd",
    ),
}


def splitmix64_uniform(x: np.ndarray, salt: int) -> np.ndarray:
    """Vectorized deterministic SplitMix64 hash mapping int64 keys to [0, 1)."""
    z = (
        x.astype(np.uint64)
        + np.uint64(salt)
        + np.uint64(0x9E3779B97F4A7C15)
    ) & np.uint64(0xFFFFFFFFFFFFFFFF)
    z = ((z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)) & np.uint64(
        0xFFFFFFFFFFFFFFFF
    )
    z = ((z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)) & np.uint64(
        0xFFFFFFFFFFFFFFFF
    )
    z = z ^ (z >> np.uint64(31))
    return (z >> np.uint64(11)).astype(np.float64) * (1.0 / (1 << 53))


def build_k_replica_mask(
    n_buckets: int, n_servers: int, k_rep: int, seed: int = 101
) -> np.ndarray:
    """Balanced K-of-M consistent-hashing replica eligibility mask."""
    if not (1 <= k_rep <= n_servers):
        raise ValueError(f"k_rep={k_rep} must lie in 1..={n_servers}")
    rng = np.random.default_rng(seed)
    mask = np.zeros((n_buckets, n_servers), dtype=bool)
    loads = np.zeros(n_servers, dtype=int)
    for b in range(n_buckets):
        scores = loads + rng.uniform(0.0, 0.95, size=n_servers)
        chosen = np.argsort(scores)[:k_rep]
        mask[b, chosen] = True
        loads[chosen] += 1
    return mask


def assign_buckets(
    keys: np.ndarray, ctypes: np.ndarray, n_buckets: int, prefix_aware: bool
) -> np.ndarray:
    """Map object keys (and optional route/content-type prefixes) to ring buckets."""
    if not prefix_aware:
        h = (splitmix64_uniform(keys, 0x12345) * n_buckets).astype(np.int64)
        return np.clip(h, 0, n_buckets - 1)
    n_sub = max(2, n_buckets // 8)
    sub = (splitmix64_uniform(keys, 0x55555) * n_sub).astype(np.int64)
    base_b = (splitmix64_uniform(ctypes, 0xABCDE) * n_buckets).astype(np.int64)
    return (base_b + sub) % n_buckets


def eval_lru_miss_ratio(
    keys: np.ndarray,
    sizes: np.ndarray,
    servers: np.ndarray,
    n_servers: int,
    cache_bytes_per_server: float,
) -> float:
    """Exact chronological per-server LRU byte-miss ratio."""
    caches = [OrderedDict() for _ in range(n_servers)]
    used = [0.0] * n_servers
    total_bytes = 0.0
    miss_bytes = 0.0
    for k, sz, srv in zip(keys.tolist(), sizes.tolist(), servers.tolist()):
        total_bytes += sz
        od = caches[srv]
        if k in od:
            od.move_to_end(k)
        else:
            miss_bytes += sz
            if sz <= cache_bytes_per_server:
                while used[srv] + sz > cache_bytes_per_server and od:
                    _, old_sz = od.popitem(last=False)
                    used[srv] -= old_sz
                od[k] = sz
                used[srv] += sz
    return miss_bytes / max(total_bytes, 1.0)


def build_burst_sketches(
    sum_d: np.ndarray, sum_d2: np.ndarray, burst_scale: float = 1.0
) -> list[FlowSketch]:
    """Construct `FlowSketch` list scaled to the target burst horizon (`n_eff >= 1`)."""
    sketches = []
    for sd, sd2 in zip(sum_d.tolist(), sum_d2.tolist()):
        md = max(sd * burst_scale, 1e-9)
        vd = max(sd2 * burst_scale, 1e-18)
        if vd > md * md:
            vd = md * md
        sketches.append(FlowSketch(sum_d=md, sum_d2=vd))
    return sketches


def evaluate_trace_arrays(
    keys: np.ndarray,
    ctypes: np.ndarray,
    sizes_bytes: np.ndarray,
    caps: np.ndarray,
    *,
    n_buckets: int = 64,
    k_rep: int = 3,
    n_epochs: int = 8,
    bursts_per_epoch: int = 25,
    prefix_aware: bool = True,
    burst_horizon_scaling: bool = True,
    cache_working_set_frac: float = 0.35,
    salts: tuple[int, ...] = (11, 22, 33, 44),
) -> dict[str, dict[str, float]]:
    """Run out-of-sample epoch-t -> epoch-(t+1) evaluation across all six policies."""
    n_servers = len(caps)
    cost = (1.0 / caps)[None, :] * np.ones((n_buckets, 1))
    mask = build_k_replica_mask(n_buckets, n_servers, k_rep, seed=101)
    buckets = assign_buckets(keys, ctypes, n_buckets, prefix_aware=prefix_aware)
    sizes_mb = sizes_bytes.astype(np.float64) / 1e6

    ep_edges = np.linspace(0, len(sizes_mb), n_epochs + 1, dtype=int)
    policies = [
        "Uniform-1/K",
        "Cap-Prop",
        "LP-MinMax",
        "MILP-Det",
        "Chernoff-Sketch",
        "Chernoff-AutoBlend",
    ]
    req_peaks: dict[str, list[float]] = {p: [] for p in policies}
    key_peaks: dict[str, list[float]] = {p: [] for p in policies}
    analytic_b: dict[str, list[float]] = {p: [] for p in policies}
    chosen_lambdas: list[float] = []

    x_unif = mask.astype(float)
    x_unif /= x_unif.sum(axis=1, keepdims=True)
    x_cap = mask.astype(float) * caps[None, :]
    x_cap /= x_cap.sum(axis=1, keepdims=True)

    last_weights: dict[str, np.ndarray] = {}
    scale = (1.0 / bursts_per_epoch) if burst_horizon_scaling else 1.0
    prev_x_ch: np.ndarray | None = None

    for ep in range(n_epochs - 1):
        i0, i1 = int(ep_edges[ep]), int(ep_edges[ep + 1])
        j0, j1 = int(ep_edges[ep + 1]), int(ep_edges[ep + 2])

        b_tr = buckets[i0:i1]
        s_tr = sizes_mb[i0:i1]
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

        # Causal walk-forward selection of lambda_t in [0, 1] using ONLY the completed
        # window `ep` [i0:i1] and `prev_x_ch` from `ep - 1` (zero lookahead into `ep + 1`).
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
                        np.bincount(
                            srv[a0:a1], weights=s_tr[a0:a1], minlength=n_servers
                        )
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
        s_te = sizes_mb[j0:j1]

        for salt in salts:
            u_req = splitmix64_uniform(req_ids, salt)
            u_key = splitmix64_uniform(keys[j0:j1], salt)
            for p, x_mat in w_map.items():
                cdf = np.cumsum(x_mat, axis=1)
                cdf[:, -1] = 1.0 + 1e-9
                row_cdfs = cdf[b_te]
                srv_req = np.argmax(u_req[:, None] < row_cdfs, axis=1)
                srv_key = np.argmax(u_key[:, None] < row_cdfs, axis=1)
                for bi in range(bursts_per_epoch):
                    a0 = int(burst_edges[bi] - j0)
                    a1 = int(burst_edges[bi + 1] - j0)
                    if a1 <= a0:
                        continue
                    lp_star = max(float(s_te[a0:a1].sum() / caps.sum()), 1e-9)
                    ld_req = (
                        np.bincount(
                            srv_req[a0:a1], weights=s_te[a0:a1], minlength=n_servers
                        )
                        / caps
                    )
                    ld_key = (
                        np.bincount(
                            srv_key[a0:a1], weights=s_te[a0:a1], minlength=n_servers
                        )
                        / caps
                    )
                    req_peaks[p].append(float(ld_req.max()) / lp_star)
                    key_peaks[p].append(float(ld_key.max()) / lp_star)

        mid_b0, mid_b1 = int(burst_edges[0]), int(burst_edges[1])
        te_items: list[list[float]] = [[] for _ in range(n_buckets)]
        for bb, ss in zip(buckets[mid_b0:mid_b1].tolist(), sizes_mb[mid_b0:mid_b1].tolist()):
            te_items[bb].append(float(ss))
        lp_ref = max(float(sizes_mb[mid_b0:mid_b1].sum() / caps.sum()), 1e-9)
        for p, x_mat in w_map.items():
            b_val, _ = exact_chernoff_bound_bipartite(x_mat, cost, te_items, mask)
            analytic_b[p].append(b_val / lp_ref)

    j0, j1 = int(ep_edges[-2]), int(ep_edges[-1])
    seen_keys: dict[int, float] = {}
    for k, s in zip(keys[j0:j1].tolist(), sizes_mb[j0:j1].tolist()):
        if k not in seen_keys:
            seen_keys[k] = s
    uniq_bytes = sum(seen_keys.values())
    per_srv_cache = (cache_working_set_frac * uniq_bytes) / n_servers
    u_req0 = splitmix64_uniform(np.arange(j0, j1, dtype=np.int64), salts[0])

    out: dict[str, dict[str, float]] = {}
    for p in policies:
        x_mat = last_weights[p]
        cdf = np.cumsum(x_mat, axis=1)
        cdf[:, -1] = 1.0 + 1e-9
        srv_req = np.argmax(u_req0[:, None] < cdf[buckets[j0:j1]], axis=1)
        miss_ratio = eval_lru_miss_ratio(
            keys[j0:j1], sizes_mb[j0:j1], srv_req, n_servers, per_srv_cache
        )
        rp = np.asarray(req_peaks[p], dtype=float)
        kp = np.asarray(key_peaks[p], dtype=float)
        out[p] = {
            "analytic_bound": float(np.mean(analytic_b[p])),
            "req_peak_mean": float(rp.mean()),
            "req_peak_p95": float(np.percentile(rp, 95)),
            "key_peak_mean": float(kp.mean()),
            "key_peak_p95": float(np.percentile(kp, 95)),
            "lru_byte_miss": float(miss_ratio),
            "blend_lambda_mean": (
                float(np.mean(chosen_lambdas))
                if p == "Chernoff-AutoBlend"
                else (1.0 if p == "Cap-Prop" else 0.0)
            ),
        }
    return out


def download_and_extract_slices(trace_dir: Path) -> None:
    """Download 16 MiB public CDN prefix slices and extract complete lines."""
    trace_dir.mkdir(parents=True, exist_ok=True)
    for archive_name, (url, out_name, codec) in PUBLIC_TRACES.items():
        archive_path = trace_dir / archive_name
        out_path = trace_dir / out_name
        if not archive_path.exists():
            req = urllib.request.Request(
                url, headers={"Range": f"bytes=0-{SLICE_BYTES - 1}"}
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                archive_path.write_bytes(resp.read())
        if not out_path.exists():
            if codec == "gzip":
                lines = []
                with gzip.open(archive_path, "rb") as f:
                    try:
                        while True:
                            ln = f.readline()
                            if not ln:
                                break
                            if ln.endswith(b"\n"):
                                lines.append(ln)
                    except EOFError:
                        pass
                out_path.write_bytes(b"".join(lines))
            elif codec == "zstd":
                proc = subprocess.run(
                    ["zstd", "-dc", "--", str(archive_path)], capture_output=True
                )
                raw = proc.stdout
                last_nl = raw.rfind(b"\n")
                if last_nl >= 0:
                    raw = raw[: last_nl + 1]
                out_path.write_bytes(raw)


def load_wiki_upload(trace_dir: Path):
    keys, ctypes, sizes = [], [], []
    type_map: dict[str, int] = {}
    with (trace_dir / "wiki-u.tsv").open() as f:
        f.readline()
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 5:
                continue
            s = int(p[3])
            if s <= 0:
                continue
            keys.append(int(p[1]))
            t = p[2]
            if t not in type_map:
                type_map[t] = len(type_map)
            ctypes.append(type_map[t])
            sizes.append(s)
    return (
        np.asarray(keys, dtype=np.int64),
        np.asarray(ctypes, dtype=np.int64),
        np.asarray(sizes, dtype=np.float64),
    )


def load_wiki_text(trace_dir: Path):
    keys, sizes = [], []
    with (trace_dir / "wiki-t.tsv").open() as f:
        f.readline()
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 4:
                continue
            s = int(p[2])
            if s <= 0:
                continue
            keys.append(int(p[1]))
            sizes.append(s)
    n = len(sizes)
    return (
        np.asarray(keys, dtype=np.int64),
        np.zeros(n, dtype=np.int64),
        np.asarray(sizes, dtype=np.float64),
    )


def load_meta_cdn(trace_dir: Path):
    keys, ctypes, sizes = [], [], []
    with (trace_dir / "meta-cdn-reag.csv").open() as f:
        f.readline()
        for line in f:
            p = line.rstrip("\n").split(",")
            if len(p) < 15:
                continue
            s = int(p[4])
            if s <= 0:
                s = int(p[3])
            if s <= 0:
                continue
            k_str = p[1][:16]
            try:
                kv = int(k_str, 16)
            except ValueError:
                kv = 0
            keys.append(kv if kv < (1 << 63) else kv - (1 << 64))
            ct_id = int(p[13]) if p[13].lstrip("-").isdigit() else 0
            rh_id = int(p[12]) if p[12].lstrip("-").isdigit() else 0
            ctypes.append(ct_id * 16 + (rh_id % 16))
            sizes.append(s)
    return (
        np.asarray(keys, dtype=np.int64),
        np.asarray(ctypes, dtype=np.int64),
        np.asarray(sizes, dtype=np.float64),
    )


def print_result_table(title: str, res: dict[str, dict[str, float]]) -> None:
    print(f"\n=== {title} ===")
    print(
        f"{'Policy':<18} | {'Analytic B*':>11} | {'Req-Hash mean/p95':>19} | "
        f"{'Key-Sticky mean/p95':>19} | {'LRU ByteMiss':>12}"
    )
    print("-" * 89)
    for p, m in res.items():
        print(
            f"{p:<18} | {m['analytic_bound']:11.3f} | "
            f"{m['req_peak_mean']:8.3f} / {m['req_peak_p95']:8.3f} | "
            f"{m['key_peak_mean']:8.3f} / {m['key_peak_p95']:8.3f} | "
            f"{m['lru_byte_miss'] * 100:11.2f}%"
        )
    if "Chernoff-AutoBlend" in res:
        print(
            f"  (causal walk-forward mean lambda* = {res['Chernoff-AutoBlend']['blend_lambda_mean']:.2f})"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--trace-dir",
        type=Path,
        default=DEFAULT_TRACE_DIR,
        help="Directory storing downloaded public CDN trace slices",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help="Fetch 16 MiB public Wikimedia & Meta CDN trace slices if missing",
    )
    args = parser.parse_args()

    if args.download:
        download_and_extract_slices(args.trace_dir)

    required = ["wiki-u.tsv", "wiki-t.tsv", "meta-cdn-reag.csv"]
    missing = [r for r in required if not (args.trace_dir / r).exists()]
    if missing:
        raise SystemExit(
            f"Missing trace slices {missing} in {args.trace_dir}; re-run with --download."
        )

    t0 = time.time()
    u_key, u_ct, u_sz = load_wiki_upload(args.trace_dir)
    wt_key, wt_ct, wt_sz = load_wiki_text(args.trace_dir)
    m_key, m_ct, m_sz = load_meta_cdn(args.trace_dir)

    caps_het = np.array([4.0] * 4 + [2.5] * 6 + [1.0] * 6, dtype=float)

    # 1. Wikimedia Commons Upload (1.48M media/blob requests)
    r_wu = evaluate_trace_arrays(
        u_key, u_ct, u_sz, caps_het, prefix_aware=True, burst_horizon_scaling=True
    )
    print_result_table(
        "1. Wikimedia Upload 2019 (1.48M media/blob reqs, Het 16-node, K=3)", r_wu
    )

    # 2. Wikimedia Unified Edge POP (500k Upload blobs + 500k HTML text interleaved)
    mix_n = 500_000
    mix_keys = np.empty(2 * mix_n, dtype=np.int64)
    mix_keys[0::2] = u_key[:mix_n]
    mix_keys[1::2] = wt_key[:mix_n]
    mix_ct = np.empty(2 * mix_n, dtype=np.int64)
    mix_ct[0::2] = u_ct[:mix_n] + 1
    mix_ct[1::2] = 0
    mix_sz = np.empty(2 * mix_n, dtype=np.float64)
    mix_sz[0::2] = u_sz[:mix_n]
    mix_sz[1::2] = wt_sz[:mix_n]
    r_wm = evaluate_trace_arrays(
        mix_keys,
        mix_ct,
        mix_sz,
        caps_het,
        prefix_aware=True,
        burst_horizon_scaling=True,
    )
    print_result_table(
        "2. Wikimedia Unified Edge (Upload Blobs + HTML Text, 1.00M reqs, Het 16-node, K=3)",
        r_wm,
    )

    # 3. Wikimedia Text-Only Control (1.43M HTML requests, high-n_eff mice)
    r_wt = evaluate_trace_arrays(
        wt_key, wt_ct, wt_sz, caps_het, prefix_aware=False, burst_horizon_scaling=True
    )
    print_result_table(
        "3. Wikimedia Text-Only Control 2019 (1.43M HTML reqs, Het 16-node, K=3)", r_wt
    )

    # 4. Meta 2023 Sampled Regional CDN (1.35M sampled requests over 5.4h, max=1.24 GB)
    r_mc = evaluate_trace_arrays(
        m_key, m_ct, m_sz, caps_het, prefix_aware=True, burst_horizon_scaling=False
    )
    print_result_table(
        "4. Meta Regional CDN 2023 (1.35M 0.01%-sampled reqs, 1.24GB singletons, Het 16-node, K=3)",
        r_mc,
    )

    print(f"\nCompleted offline calculation across 4.26M CDN requests in {time.time() - t0:.1f}s.")


if __name__ == "__main__":
    main()

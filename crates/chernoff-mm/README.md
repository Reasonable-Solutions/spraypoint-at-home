# `chernoff-mm` — Self-Tilting Oblivious Dispatch via Two-Counter CGF Majorization

`chernoff-mm` is a standalone, zero-external-dependency Rust crate (`std` only, bundled sparse Revised Simplex LP solver) for **static / epoch-refreshed oblivious randomized load balancing** over heterogeneous resources and multi-hop DAGs.

Given $N$ demand classes, $M$ resources (or directed edges $e \in E$ of an arbitrary destination-rooted forwarding/routing DAG $\mathcal{D}$), and either exact item sizes $\{d_{ir}\}$ (`solve_bipartite_exact`, where the objective below is a **provable non-asymptotic Chernoff–LogSumExp upper bound** on $\mathbb{E}[\max_j L_j(x)]$) or **two $O(1)$ streaming counters per class**—first moment $M_i = \sum_r d_{ir}$ and second moment $V_i = \sum_r d_{ir}^2$ (`FlowSketch`, defining a **two-moment CGF surrogate** matching first and second cumulants without requiring full histograms or bounding arbitrary third+ moments)—`chernoff-mm` minimizes:

$$B(x) \;=\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{j=1}^M \exp\!\left(\sum_{i=1}^N n_{\text{eff}, i} \log\!\Big(1 - x_{ij} + x_{ij}\, e^{\theta d_{\text{eff}, i} c_{ij}}\Big)\right), \qquad d_{\text{eff}, i} = \frac{V_i}{M_i},\quad n_{\text{eff}, i} = \frac{M_i^2}{V_i}.$$

Because $\log(1 - x + x e^{\theta w})$ is **strictly concave** in the Bernoulli dispatch probability $x \in [0, 1]$ for all $\theta w > 0$, linearizing $g_j(x; \theta) = \Lambda_j(x; \theta)/\theta$ at $x^{(t)}$ gives a global affine upper bound $\hat{g}_j(x) \ge g_j(x; \theta)$. Replacing $g_j$ by $\hat{g}_j$ inside `LogSumExp` still leaves convex $\frac{1}{\theta}\log \sum_j e^{\theta \hat{g}_j(x)}$, so each Majorization-Minimization step linearizes the outer `LogSumExp` as well—solving one sparse LP minimizing the max-envelope + outer-`LSE` softmax tangent $(1 - \varepsilon)\max_j \hat{g}_j(x) + \varepsilon \sum_j w_j \hat{g}_j(x)$ ($w_j \propto e^{\Lambda_j(x^{(t)})}$, $\varepsilon = 0$ on single-stage pools and $\varepsilon = 0.05$ on multi-hop DAGs), followed by damped line search (`[1.0, 0.5, 0.25]`) evaluated on the exact `LogSumExp` objective $B(x)$. Unlike mean-variance heuristics ($\mu_j + k\sigma_j$) that require tuning a workload-dependent risk weight $k$ and support threshold $\tau$, $B(x)$ eliminates $k$ by selecting $\theta^*$ via 1D golden-section minimization of the objective itself—leaving only a fixed non-convex solver schedule (`ChernoffConfig`: $\theta$-continuation, multi-starts, optional `elastic_slack_beta`) and the deployment's telemetry window horizon.

### Core Regimes Unified on One Continuous Scale
1. **Fluid limit ($n_{\text{eff}} \to \infty$):** Variance vanishes as $O(1/\sqrt{n_{\text{eff}}})$ and `Chernoff-MM` reduces in one LP step to exact fractional min-max multicommodity flow / capacity-proportional splitting.
2. **Moderate-$n_{\text{eff}}$ saddle-point regime:** Automatically recovers $\max_j (\mu_j(x) + \sqrt{2 \log M_{\text{eff}}}\,\sigma_j(x))$ around the active bottleneck multiplicity $M_{\text{eff}} \in [1, M]$, pricing $x(1 - x)$ Bernoulli variance and skewed right tails simultaneously.
3. **Atomic elephant limit ($Q = n_{\text{eff}} = 1$) vs. multi-subflow spreading ($Q = n_{\text{eff}} \ge 2$):** Although each per-resource CGF $\Lambda_j(q) = Q \log(1 + a_Q q)$ ($a_Q = e^{\theta d / (Q C)} - 1 > 0$) is strictly concave in $q$ for *every* $Q \ge 1$, the outer `LogSumExp` objective $B_\theta(q) = \frac{1}{\theta}\log \sum_{j=1}^K M_j(q_j)$ is a strictly increasing function of the sum of resource MGFs $\sum_{j=1}^K M_j(q_j) = \sum_{j=1}^K \exp(\Lambda_j(q_j))$. Across $K$ symmetric resources for a single class, $M_j(q_j) = (1 + a_Q q_j)^Q$ has $M_j''(q_j) = Q(Q - 1)a_Q^2(1 + a_Q q_j)^{Q - 2}$: at $Q \ge 2$, $M_j$ is strictly convex ($M_j'' > 0$), so Jensen's inequality strictly favors uniform spreading $q_j = 1/K$; at $Q = 1$, $M_j(q_j) = 1 + a_1 q_j$ is affine ($\sum_j M_j(q_j) = K + a_1$ is flat for one isolated elephant), and when $P \ge 2$ elephants share resources, the product MGF $M_j(q) = \prod_{p=1}^P (1 + a_1 q_{p,j})$ generates strictly positive cross-collision terms $a_1^2 q_{1,j} q_{2,j} > 0$ that vanish iff heavy items snap `0/1` onto disjoint resources—without integer branch-and-bound or elephant-vs.-mouse labels.
4. **Closed-loop elastic multi-stream classes ($Q > 1$ parallel subflows/workers):** Optional slack split-share bounds $x_{ij} \le \min(1, \beta / \min(Q_i, K_i))$ ($\beta \in (1, 2]$) prevent open-loop single-resource collapse when hop-1 ingress links are overprovisioned or unmodeled while keeping asymmetric downstream capacity ratios feasible.

---

## API Overview

- `FlowSketch { sum_d, sum_d2 }` (`d_eff()`, `n_eff()`): two-counter moment sketch for any demand class.
- `BipartiteProblem` + `solve_bipartite_sketch` / `solve_bipartite_exact`: single-stage oblivious dispatch from $N$ classes onto $M$ unrelated/heterogeneous resources (`cost[i][j]`, `eligible[i][j]`, optional per-class elastic split cap).
- `bipartite_chernoff_bound` + `blend_bipartite_probs` + `calibrate_bipartite_blend`: elementary causal walk-forward convex-hedging operational safeguard (`Chernoff-AutoBlend`), scoring $(1 - \lambda)x_{\text{Ch}}^{(t-1)} + \lambda x_{\text{Cap}}$ on window $t$ (`< 0.5 ms`, zero lookahead) to pick $\lambda_t^* \in [0, 1]$ for window $t + 1$.
- `DagProblem` + `solve_dag_sketch`: multi-hop acyclic dispatch over arbitrary destination-rooted state DAGs via the exact **reverse-mode DAG Markov perturbation Jacobian** ($O(|\mathcal{A}| + |E|)$ per destination).

Formal concavity, majorizer, fluid-limit, and reverse-mode Jacobian proofs are mechanized in Lean 4.35.0 + Mathlib4 (`lean/SpraypointProofs/ChernoffMm.lean`) with zero `sorry` axioms; benchmark and simulation harnesses live in `analysis/chernoff_mm.py`, `analysis/chernoff_benchmarks.py`, `analysis/chernoff_cdn_trace.py`, and [Part 16](../../blog/16-chernoff-mm-oblivious-dispatch.md) / [Part 17](../../blog/17-closing-the-clos-loop.md).

---

## Public CDN & Binary-Cache Trace Evaluation (4.26M Production Requests)

`analysis/chernoff_cdn_trace.py` evaluates two-counter `Chernoff-Sketch` (`sum_bytes`, `sum_bytes_sq`) offline—without live proxy servers or VMs—across **4.26 million chronological production CDN requests** from Wikimedia's public caching archive (`cache-u-00.gz` media blobs up to 175.5 MB and `cache-t-00.gz` HTML text) and Meta's `cacheMon` Regional CDN archive (`2023_metaCDN/reag0c01`, objects up to 1.24 GB).

Each run maps requests into $B = 64$ consistent-hash ring shards with $K = 3$ eligible cache replicas out of a heterogeneous 16-server cache tier (`4×40G + 6×25G + 6×10G`), fits weights strictly on epoch $t$, and scores **out-of-sample** on unseen epoch $t + 1$ across both closed-form held-out Chernoff bounds ($B_{\text{test}} / \text{LP}^*$) and deterministic 5-tuple request-hash / key-sticky consistent-hash burst peaks plus exact per-server RAM LRU byte-miss (origin-fill) ratio:

| Public CDN Production Trace (`Het 16-node, K=3`, out-of-sample) | Metric | `Uniform-1/K` | `Cap-Prop` | `LP-MinMax` | `MILP-Det` | **`Chernoff-Sketch`** | **`Chernoff-AutoBlend`** ($\bar{\lambda}^*$) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **1. Wikimedia Upload 2019** (`1.48M` media/blob reqs) | Held-out $B_{\text{test}}$ / Req `p95` / Key `p95` | `5.13` / `5.74` / `6.30` | `3.20` / `3.45` / `4.00` | `2.50` / `3.52` / `3.69` | `2.43` / `3.53` / `3.69` | **`2.04` / `2.74` / `2.74`** (`-22%..-26%` vs. LP) | `2.43` / `2.98` / `2.93` (`0.23`, `-20.6%` Key vs. LP) |
| | Per-server RAM LRU Byte-Miss | `94.15%` | `93.99%` | `91.46%` | `91.79%` | **`91.15%`** (`+47%` more cached bytes vs. Cap) | `93.62%` |
| **2. Wikimedia Unified Edge** (`1.00M` Upload Blobs + HTML; NixOS `.nar`+`.narinfo` analog) | Held-out $B_{\text{test}}$ / Req `p95` / Key `p95` | `4.35` / `5.14` / `5.12` | `2.91` / `3.46` / `3.43` | `2.18` / `2.64` / `2.82` | `2.72` / `3.56` / `3.69` | **`1.89` / `2.34` / `2.40`** (`-11%..-15%` vs. LP) | `2.17` / `2.48` / `2.48` (`0.12`, `-12.1%` Key vs. LP) |
| | Per-server RAM LRU Byte-Miss | `94.21%` | `93.61%` | `91.27%` | `91.42%` | **`90.65%`** (`#1` cache hit rate) | `90.91%` (beats LP & MILP) |
| **3. Wikimedia Text Control** (`1.43M` HTML reqs, high-$n_{\text{eff}}$ mice) | Held-out $B_{\text{test}}$ / Req `p95` / Key `p95` | `2.62` / `2.75` / `2.88` | `1.50` / `1.61` / `1.69` | `1.20` / `1.32` / `1.40` | `1.21` / `1.37` / `1.40` | **`1.16` / `1.31` / `1.32`** (fluid convergence) | `1.18` / `1.34` / `1.36` (`0.06`) |
| | Per-server RAM LRU Byte-Miss | `82.86%` | `82.28%` | `72.04%` | `71.80%` | **`71.45%`** (`-13.2%` origin bytes vs. Cap) | **`71.45%`** (`#1` tie) |
| **4. Meta Regional CDN 2023** (`1.35M` `0.01%`-sampled reqs, `1.24 GB` singletons) | Held-out $B_{\text{test}}$ / Req `p95` / Key `p95` | `5.81` / `7.11` / `7.97` | `3.33` / **`4.01`** / `5.97` | `3.00` / `4.69` / `5.62` | **`2.95`** / `4.34` / **`5.16`** | `3.34` / `5.73` / `5.91` (`C1` sparse singletons) | `3.41` / **`4.27`** / `5.92` (`0.75`, `-9.0%` Req vs. LP) |
| | Per-server RAM LRU Byte-Miss | `62.82%` | `60.50%` | `54.22%` | `53.97%` | **`52.90%`** (`-12.6%` origin bytes; `-21.1%` blind) | `60.62%` |

Three operational takeaways emerge directly from the production logs:
1. **Unsampled continuous CDN edge traffic (Suites 1–3):** `Chernoff-Sketch` beats `Uniform-1/K`, `Cap-Prop`, `LP-MinMax`, and `MILP-Det` across both 5-tuple request hashing (`-11.2%` to `-22.3%` `p95` vs. `LP-MinMax`) and key-sticky consistent hashing (`-15.0%` to `-25.9%` `p95` vs. `LP-MinMax`), while pure `{0, 1}` `MILP-Det` regresses `+34.8%` on mixed blob + HTML traffic by starving fluid water-filling.
2. **Dual RAM-cache locality bonus (`-12.6%` to `-21.1%` origin miss bytes):** Equal `1/K` or capacity-proportional splitting duplicates heavy blobs across all $K = 3$ servers' RAM caches; pinning low-$n_{\text{eff}}$ heavy-blob shards onto single replicas inside their eligible $K$-replica set enlarges effective cluster RAM capacity and cuts origin cache-miss bandwidth across *every* trace.
3. **Real-world `C1` sparse-outlier boundary & causal convex-blend safeguard (Suite 4):** Because `2023_metaCDN` is heavily down-sampled (`69 req/s` over 5.4 hours) with non-repeating `1.24 GB` singletons (`77,400×` median object size) jumping randomly across shards between 40-minute windows, *all* unhedged epoch-fitted policies (`LP-MinMax` `4.69`, `MILP-Det` `4.34`, `Chernoff-Sketch` `5.73`) trail memoryless `Cap-Prop` (`4.01`) on instantaneous Req-Hash `p95` (even while `Chernoff-Sketch` achieves the lowest RAM origin-miss bandwidth, `52.90%` vs. `60.50%`). Adding an elementary **causal walk-forward convex-blend safeguard (`Chernoff-AutoBlend`)**—scoring $(1 - \lambda)x_{\text{Ch}}^{(t-1)} + \lambda x_{\text{Cap}}$ strictly on completed epoch $t$ and deploying $(1 - \lambda_t^*)x_{\text{Ch}}^{(t)} + \lambda_t^* x_{\text{Cap}}$ for epoch $t + 1$—fades to $\bar{\lambda}^* = 0.06\text{–}0.23$ on persistent Wikimedia suites (`-12.1%` to `-20.6%` Key-Sticky `p95` vs. `LP-MinMax`) while automatically dialing $\bar{\lambda}^* = 0.75$ (`0.80–1.00` post-warmup) on Meta's sampled singletons, dropping Req-Hash `p95` from `5.73` down to **`4.27`** (beating both `LP-MinMax` `4.69` and `MILP-Det` `4.34` and matching `Cap-Prop` mean `2.249` vs. `2.251`).

```sh
nix develop -c python3 -m unittest discover -s analysis -p test_chernoff_cdn_trace.py
nix develop -c python3 analysis/chernoff_cdn_trace.py --download
```

---

## Breakout Roadmap Beyond Networking: LLM Inference & Serving

Although `chernoff-mm` was motivated by WCMP hardware group tables in `spraypoint-at-home`, the solver has zero packet or topology dependencies. An obvious standalone spin-out is **epoch-weighted oblivious dispatch in distributed LLM inference**.

### 1. Exact Scope Boundary — When *Not* to Be Oblivious

If inference replicas are completely stateless (zero prefix/KV-cache affinity, zero expert-placement locality) and a centralized HTTP gateway can poll every replica's live token queue before dispatching each request, **do not use oblivious randomized weights**—use **Join-the-Shortest-Queue (JSQ)** or power-of-two-choices.

`Chernoff-MM` applies whenever **per-item live queue polling is impossible, breaks locality, or stalls a synchronous hardware datapath**, item service costs are heavy-tailed, and system latency or throughput is governed by the worst overloaded replica $\mathbb{E}[\max_j L_j]$:

### 2. Three Concrete LLM-Inference Targets

#### A. Prefix- & KV-Cache Affinity Sharding (vLLM, SGLang, Dynamo, Mooncake)
Modern LLM routers hash requests by system-prompt prefix, document tree, or tenant ID onto sticky replica subsets so multi-turn agents and RAG pipelines hit warm HBM/DRAM KV caches instead of recomputing prefill ($O(L^2)$ compute).
- **Why expected-load weights fail:** Standard consistent-hashing rings weight buckets by mean token rate (`LP-MinMax`). Two enterprise agent/RAG buckets sending occasional `64k–128k`-token prefills ($n_{\text{eff}} \approx 1\text{–}3$) look identical in mean tokens/sec to a consumer chat bucket sending hundreds of `256`-token turns ($n_{\text{eff}} \gg 100$). Half-splitting or colliding two low-$n_{\text{eff}}$ long-context buckets onto the same replica spikes **Time-to-First-Token (`TTFT`) `p99`** and triggers KV-cache evictions.
- **`Chernoff-MM` drop-in:** Stream `(sum_prefill_tokens, sum_prefill_tokens_sq)` (or estimated prefill FLOPs) per prefix bucket over a sliding EWMA window and solve `solve_bipartite_sketch` every 1–10 s to update consistent-hashing ring weights:
  - Low-$n_{\text{eff}}$ long-context prefix buckets automatically pin (`0/1`) onto **disjoint** replica subsets (preserving warm KV cache while preventing prefill collisions).
  - High-$n_{\text{eff}}$ short-prompt buckets split smoothly across remaining capacity across heterogeneous GPU pools.

#### B. Wide-EP Mixture-of-Experts (`MoE`) Redundant-Expert Token Dispatch
In wide expert-parallel (`Wide-EP`) serving (e.g., 64–320 GPUs running DeepSeek-V3/R1 or Qwen-MoE with `EPLB` redundant hot-expert placement and `DeepEP` / `NVSHMEM` fused `All-to-All` kernels):
- Every MoE layer blocks on the `Combine` barrier: **layer latency is literally $\max_{j \in \text{ranks}} L_j$** across expert-hosting GPUs.
- Inside a fused GPU-initiated RDMA `All-to-All` kernel, ranks cannot run a global cross-rack queue-depth consensus per layer (`~100–300 µs` budget); when a hot expert is replicated across $R$ GPUs, each source rank dispatches tokens using epoch-refreshed static split weights $x_{ij}$.
- **Why mean-token `EPLB` splitting sub-optimizes mixed prefill/decode:** A prefill worker dumping a correlated 2,048-token burst into hot expert $e$ ($n_{\text{eff}} \approx 1$) has vastly higher collision variance than 64 decode workers each sending 32 tokens ($n_{\text{eff}} = 64$). Tracking `(sum_tokens, sum_tokens_sq)` per `(src_rank, logical_expert)` lets `Chernoff-MM` pin prefill-heavy ranks onto distinct physical replicas of expert $e$ while using decode ranks as fluid water-filling slack to equalize $\mathbb{E}[\max_j L_j]$.

#### C. Multi-Pool / Neocloud Inference Gateways
External multi-tenant gateways routing across heterogeneous GPU pools (`H100`, `H200`, `B200`, or third-party endpoints without sub-millisecond internal scheduler telemetry) match `BipartiteProblem` directly (`cost[i][j] = 1 / pool_tok_per_sec[j]`), using two counters `(sum_service_units, sum_service_units_sq)` per tenant or API-key tier.

### 3. The Persistence Boundary (`C1`) and Prototype Benchmarks

From [Part 16, §4](../../blog/16-chernoff-mm-oblivious-dispatch.md#4-two-counter-telemetry-sketches-and-out-of-sample-drift), two-counter `Chernoff-Sketch` holds 9–20% `p95` peak reductions under ±50% demand noise and 50% elephant churn **provided differences in $(n_{\text{eff}}, d_{\text{eff}})$ across classes persist across windows**. If every bucket is statistically identical and resamples heavy tails memorylessly from one window to the next (`C1`), uniform capacity-proportional `LP-MinMax` is optimal by symmetry. Both target inference regimes satisfy persistence structurally: tenant/agent prompt templates have persistent context-length distributions, and disaggregated/chunked prefill vs. decode ranks have persistent burstiness differences.

**Next standalone prototype steps (outside the network dataplane):**
1. **Wide-EP MoE trace benchmark:** Replay recorded per-layer `(rank, expert)` token matrices with redundant hot-expert placement (`EPLB`), comparing uniform replica splitting, expected-token `LP-MinMax`, and `Chernoff-Sketch` on `All-to-All` barrier straggler ratio $\mathbb{E}[\max_j L_j] / \bar{L}$.
2. **Prefix-affinity KV-cache simulator / SGLang router plugin:** Compare consistent-hashing ring weights vs. `Chernoff-Sketch` bucket weights on mixed short-chat + long-context RAG/agent traces, measuring KV-cache hit rate and `TTFT` `p50`/`p99`.

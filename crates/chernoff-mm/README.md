# `chernoff-mm` — Self-Tilting Oblivious Dispatch via Two-Counter CGF Majorization

`chernoff-mm` is a standalone, zero-external-dependency Rust crate (`std` only, bundled sparse Revised Simplex LP solver) for **static / epoch-refreshed oblivious randomized load balancing** over heterogeneous resources and multi-hop DAGs.

Given $N$ demand classes, $M$ resources (or directed edges $e \in E$ of an arbitrary forwarding/routing DAG $\mathcal{D}$), and only **two $O(1)$ streaming counters per class**—first moment $M_i = \sum_r d_{ir}$ and second moment $V_i = \sum_r d_{ir}^2$—`chernoff-mm` computes oblivious split probabilities $x \in \Delta$ minimizing the non-asymptotic Chernoff–LogSumExp upper bound on expected peak resource load $\mathbb{E}[\max_j L_j(x)]$:

$$B(x) \;=\; \min_{\theta > 0} \frac{1}{\theta} \log \sum_{j=1}^M \exp\!\left(\sum_{i=1}^N n_{\text{eff}, i} \log\!\Big(1 - x_{ij} + x_{ij}\, e^{\theta d_{\text{eff}, i} c_{ij}}\Big)\right), \qquad d_{\text{eff}, i} = \frac{V_i}{M_i},\quad n_{\text{eff}, i} = \frac{M_i^2}{V_i}.$$

Because $\log(1 - x + x e^{\theta w})$ is **strictly concave** in the Bernoulli dispatch probability $x \in [0, 1]$ for all $\theta w > 0$, linearizing $\Lambda_j(x; \theta)/\theta$ at $x^{(t)}$ yields a global affine upper bound (Majorization-Minimization / CCCP) solved by one sparse LP per step. Unlike mean-variance heuristics ($\mu_j + k\sigma_j$) that require tuning a workload-dependent risk weight $k$ and support threshold $\tau$, the objective $B(x)$ eliminates $k$ by selecting $\theta^*$ via 1D golden-section minimization of the bound itself—leaving only a fixed non-convex solver schedule (`ChernoffConfig`: $\theta$-continuation, multi-starts, optional `elastic_slack_beta`) and the deployment's telemetry window horizon.

### Core Regimes Unified on One Continuous Scale
1. **Fluid limit ($n_{\text{eff}} \to \infty$):** Variance vanishes as $O(1/\sqrt{n_{\text{eff}}})$ and `Chernoff-MM` reduces in one LP step to exact fractional min-max multicommodity flow / capacity-proportional splitting.
2. **Moderate-$n_{\text{eff}}$ saddle-point regime:** Automatically recovers $\max_j (\mu_j(x) + \sqrt{2 \log M_{\text{eff}}}\,\sigma_j(x))$ around the active bottleneck multiplicity $M_{\text{eff}} \in [1, M]$, pricing $x(1 - x)$ Bernoulli variance and skewed right tails simultaneously.
3. **Atomic elephant limit ($n_{\text{eff}} = 1$):** Interior splits incur strict concave variance penalty while corners $x \in \{0, 1\}$ are exact, snapping indivisible heavy items onto disjoint resources without integer branch-and-bound or elephant-vs.-mouse class labels.
4. **Closed-loop elastic multi-stream classes ($Q > 1$ parallel subflows/workers):** Optional slack split-share bounds $x_{ij} \le \min(1, \beta / \min(Q_i, K_i))$ ($\beta \in (1, 2]$) prevent open-loop single-resource collapse when $Q_i$ elastic streams can expand across parallel bottlenecks while keeping asymmetric capacity ratios feasible.

---

## API Overview

- `FlowSketch { sum_d, sum_d2 }` (`d_eff()`, `n_eff()`): two-counter moment sketch for any demand class.
- `BipartiteProblem` + `solve_bipartite_sketch` / `solve_bipartite_exact`: single-stage oblivious dispatch from $N$ classes onto $M$ unrelated/heterogeneous resources (`cost[i][j]`, `eligible[i][j]`, optional per-class elastic split cap).
- `DagProblem` + `solve_dag_sketch`: multi-hop acyclic dispatch over arbitrary destination-rooted state DAGs via the exact **reverse-mode DAG Markov perturbation Jacobian** ($O(|\mathcal{A}| + |E|)$ per destination).

Formal concavity, majorizer, fluid-limit, and reverse-mode Jacobian proofs are mechanized in Lean 4.35.0 + Mathlib4 (`lean/SpraypointProofs/ChernoffMm.lean`) with zero `sorry` axioms; benchmark and simulation harnesses live in `analysis/chernoff_mm.py`, `analysis/chernoff_benchmarks.py`, and [Part 16](../../blog/16-chernoff-mm-oblivious-dispatch.md) / [Part 17](../../blog/17-closing-the-clos-loop.md).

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

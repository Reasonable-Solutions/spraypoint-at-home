# Findings highlights

Saved from the conversation on 2026-09-08. Supporting SQL, exact figures and
denominators are in [ClickHouse findings](clickhouse-findings.md) and
[query results](clickhouse-results.json).

The headline: **SprayPoint finds substantially more paths, but whether that helps depends on the traffic—and construction parameters matter a lot.**

- **More paths, higher cost.** For `(p,h,ℓ)=(2,2,1)`, successful all-pairs comparisons averaged **3.87 sampled paths per pair versus 1.31 for SPF/ECMP**. But they also averaged **52% more hops and 50% higher peak link utilization**.

- **Traffic pattern changes the picture.** With the same parameters, peak utilization was approximately **50% higher for all-pairs**, **10% higher for hub traffic**, and **7% higher for permutation traffic**. Some permutation cases beat ECMP.

- **Small-network construction is parameter-sensitive.** Across every connected 8-node graph and four seeds, with `h=1, ℓ=1`, increasing `p` from 1 to 2 raised construction success from **54.8% to 85.9%**. `ℓ=0` always constructed successfully—but that doesn’t guarantee good performance.

- **Expansion alone isn’t an answer.** We found graphs sharing size, edge count, degree bounds, diameter, connectivity, expansion and conductance where one constructed successfully on **0/4 seeds**, another on **4/4**. Those coarse scores miss something important.

- **Supported constructions passed the recorded routing checks**, including failure scenarios. Physically unreachable traffic was distinguished from routing failure.

My takeaway: **path diversity is real; useful traffic allocation is the next question.** These are preliminary results from our `bounded-small-v1` policy and selected performance panel—not conclusions about AWS or evidence that network size doesn’t matter.

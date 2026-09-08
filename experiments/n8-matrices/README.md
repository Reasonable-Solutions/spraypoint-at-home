# Fixed n8/d4 all-pairs and hub matrices

Uses the same graph slots, FIBs, routing seeds and realization schedules as the
granularity experiment. The archived Rust `allocation-case` entrypoint creates
the workloads; the archived flat-CPU interpreter executes them. No routing or
traffic-generator code is changed.

Predeclared grid: one all-pairs matrix and all eight bidirectional hub placements
× 1/4/16/64 equal flows per pair, total normalized demand eight. The all-pairs
matrix has 56 directed endpoint pairs; a hub has 14. Pair demand remains fixed
as flow count changes. Hub placements are exhaustive, not independent random
replicates. For each hub we use the first integer seed in 0..4095 selecting it
through the Rust generator, chosen without computing routing/performance.

```sh
nix develop -c python -m unittest discover -s experiments/n8-matrices
nix develop -c python experiments/n8-matrices/matrices.py run target/n8-matrices-v1 --limit 2
nix develop -c python experiments/n8-matrices/matrices.py run target/n8-matrices-v1
nix develop -c python experiments/n8-matrices/matrices.py verify target/n8-matrices-v1
```

The pilot checkpoints are reused. Use only one coordinator per output directory.
The runner saves its plan before route calculations, uses one CPU worker and
refuses changed sources/outputs. The old campaigns are read-only inputs. No NixOS
VM tests or GPU work are run. All source paths are relative to the repository;
exact replay requires the local regime archive and recorded binary versions.

The first SprayPoint batch is compared byte-for-byte (parsed exact records) with
the original interpreter: 36 workloads and 9,216 realizations. All 40 batches
must preserve archived forwarding digests and deliver all offered demand. Raw
compact records, requests, summaries and traffic-generator inputs are retained.
Verification replays arithmetic and hashes, not simulations. It covers 1,440
workload requests, 368,640 realizations and 1,152 SprayPoint/ECMP comparisons.

This is a descriptive follow-up on eight labeled slots representing three
shapes, not independent validation, an exhaustive six-shape n8/d4 census, or a
strict-paper result. Fixed bounded-small-v1 parameters (2,2,1) are not retuned
for all-pairs/hub traffic. Per-destination allocation weights stay unchanged.

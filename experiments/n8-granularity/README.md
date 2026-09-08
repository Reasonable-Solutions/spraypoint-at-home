# Bounded n8/d4 granularity follow-up

This runner adds a separate, checkpointed experiment without editing the frozen
regime campaign. It reuses its archived Rust calculator, validated flat-CPU
executor, eight intact validation-cohort graph slots, four routing seeds, four
permutation mappings and 128 draws of each realization mode.

Predeclared factorial: uniform versus pair80 demand × 1/4/16/64 equal flows per
pair. Routing is fixed at bounded-small-v1 (2,2,1), compared with SPF-ECMP. Every
request verifies that pair demand and mapping stay fixed across flow counts,
total normalized demand remains eight, and calculated FIB digests equal the
archived FIBs. No forwarding implementation is added here.

The archived overlap (uniform/4, pair80/4, pair80/16) must match exactly, including
per-draw load digests. The first SprayPoint batch also runs through the original
interpreter, requiring exact equality across all eight new treatment cells.
This checks flow counts 1 and 64 and the missing uniform/16 cell, too.

```sh
nix develop -c python -m unittest discover -s experiments/n8-granularity
nix develop -c python experiments/n8-granularity/run.py run \
  target/n8-granularity-v1 --limit 2
# Resume without limit; all completed routing batches are reused.
nix develop -c python experiments/n8-granularity/run.py run target/n8-granularity-v1
nix develop -c python experiments/n8-granularity/run.py verify target/n8-granularity-v1
```

One coordinator only. It uses one CPU worker, no VM/GPU, and writes only to its
output directory. The plan is saved before traffic calculations and includes
source/binary hashes. Sources must match to resume; changed outputs cannot
overwrite immutable checkpoints. Requests, raw compact records, per-draw
summaries and provenance remain under target. Verification replays arithmetic
and hashes, not routing/simulation. The complete grid contains 40 routing
batches, 1,280 workload requests and 327,680 realizations, plus one differential
batch through the original interpreter.

This is post-hoc investigation of three aliased shapes, not new held-out evidence.
Graph slots are equally weighted in descriptive means, not treated as independent
shapes. Flow IDs follow the existing Rust generator, so IDs are not nested across
different flow counts. Uniform and skewed demands share mappings at each count.
Failure states, all-pairs/hub traffic and within-pair elephants are out of scope
for this first bounded run. It changes no route weights or topology parameters.

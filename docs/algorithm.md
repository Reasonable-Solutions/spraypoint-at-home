# Algorithm contract, version 1

The source of truth is [RNG: Flat Datacenter Networks at Scale, arXiv:2604.15261v3,
21 May 2026](https://arxiv.org/html/2604.15261v3), section 5. Appendix F's simplified
large-graph model is not substituted for the general outer-ring rule in section 5.
The paper is a reference, not a runtime or build download.

## Construction

For each active destination router t, WP0 is its active neighbors. Each parent in
WP(i-1) chooses p neighbors outside t and all earlier waypoint levels. Selection
uses deterministic ranking; selections are unioned after the entire level is
processed. Multiple parents may select the same node in the new level.

IR contains neighbors of the final waypoint level not already assigned (excluding
t). OR contains remaining nodes in t's physical connected component. Disconnected
components receive explicit unreachable routes. Destinations attached to failed
routers or failed host interfaces also receive unreachable routes.

WP0 points directly to t. Higher waypoint nodes select up to h neighbors in the
previous level, regardless of which parent originally selected them. IR chooses up
to h neighbors in the final waypoint level. OR chooses up to h neighbors that
decrease unweighted multi-source BFS distance to IR. BFS runs on the component;
entering an earlier waypoint is allowed and then that waypoint's own rule applies.
Each destination graph is computed once for the whole simulated fabric.

Host ingress sprays across every active fabric neighbor for remote, reachable
destinations. Local destinations deliver immediately. Fabric ingress always uses
pointing state, including when returning to the source. ECMP selection is per flow;
this implementation does not spray each packet independently.

## Small and damaged graphs

Both small and paper-reference cases use the same calculator. `levels` may be
explicit. Otherwise choose the smallest integer l >= 1 with
`2 * design_degree^2 * p^l >= declared_router_count`, requiring p >= 2.
`design_degree` and the declared router count remain fixed when operational state
changes; failures do not silently retune the experiment. p=1 requires explicit
levels, as the paper's logarithm is undefined at that base.

The paper does not fully prescribe degenerate low-degree cases. Version 1 takes a
strict interpretation: fewer than p eligible waypoint candidates is Unsupported.
An empty IR is valid if OR is also empty; otherwise it is Unsupported. Insufficient
pointing fanout takes all eligible neighbors, consistent with Appendix F's
up-to-h convention. These are explicit implementation policies, not claims that
the paper proves impossibility for those graphs. The independent verifier rejects
any calculated cycle or invalid forwarding state as InvalidForwarding, a test
failure rather than an expected unsupported case.

The cube uses p=1, h=1, l=1 and seed 72555, with nodes connected when their three-bit
IDs differ in one bit. This seed passes all single-edge and single-node failures.
`find-cube-seed` searches seeds from zero and checks every such failure. A selected
seed demonstrates feasibility; the unfiltered tests provide the broader evidence.

## Determinism and validation

`mix` is SplitMix64's specified wrapping-add and finalizer. `hash(seed, fields)`
folds `mix(accumulator XOR (field + 1))`, with wrapping arithmetic. Waypoint ranking
uses fields `(destination, parent, candidate, level)`. Pointing selection uses
`(destination, router, candidate, domain)` where domains 2/3/4 denote waypoint/IR/OR.
Rank ties break by numeric node ID. Chosen nexthops are sorted before installation.

Flow selection hashes `(0x464c4f57, source_host, destination_host, flow_id, router,
context)` and takes the residue modulo total group weight. Context codes are
Spray=0 and Pointing=1. Seeds, IDs, and flow fields never depend on iteration order,
wall-clock time, process IDs, or environment variables.

Canonical JSON uses fixed schema declaration order, BTreeMap key order, sorted
semantic sets, compact encoding, and one final newline. Event order is semantic.
Integers have fixed-width serialized meanings; usize indices/counts are bounded
by input size. BLAKE3 hashes a UTF-8 domain, NUL separator, and canonical bytes.
Schema/hash changes require a version change and new golden vectors. Hashing streams
into BLAKE3 through a bounded buffer to avoid tiny hasher updates and materializing
another million-entry JSON tree. CLI JSON output uses the same buffered stream.

Execution indices are separate from serialized state. Destination construction and
verification use dense router IDs, component labels, and reusable scratch arrays.
Parent groups are copied from reusable scratch into compact shared slices one
destination at a time. Hosts attached to the same destination share those slices.
Router FIBs, operation-log groups, and unchanged observations share storage with
copy-on-write value semantics; editing one result cannot change another. Prefix
indices use sorted arrays with binary search at each populated prefix length. The run
retains physical graph data until physical status changes and prefix-to-route-key
indices until table membership or prefixes change. Actions and groups are always
read from current installed state, including when an index is reused. Unchanged
traffic/physical/installed state reuses the observation while still emitting each
event's snapshot. Successful calculations are reused while the supplied topology
is unchanged, and the forwarding digest is reused until installed state changes.
Per-router reconciliation diffs only that router. These optimizations preserve
schema-v1 bytes, hashes, events, and failure reporting.

The independent verifier checks real topology edges and delivery attachments, then
removes destination-rooted sinks from each pointing graph. All reachable nodes must
be removed: a retained cycle or branch is an error. This covers every nexthop choice,
independent of sampled flow IDs. The simulator detects repeated (router, context)
states, allowing the legitimate source revisit while identifying real loops.

## Portable backend boundary

ForwardingState contains per-router ingress bindings, two tables, prefixes, logical
nexthop groups, and delivery actions. Host IDs are stable route keys; entries carry
the actual IPv4 prefix to program. Interfaces and links have stable topology IDs;
the Linux adapter maps these to OS interfaces and gateway addresses through explicit bindings.

ForwardingBackend exposes read and apply operations. ReconcilePlan diffs observed
and desired state, creates groups before referencing them, updates/removes entries,
and removes unreferenced groups. Re-read and re-plan after partial failure. The
simulator records a complete plan within one event and installs the independently
validated desired router values through shared storage, optionally for one router; it
does not claim network-wide atomic updates or model control-plane propagation.
Linux's ECMP hash need not select the identical path: initial differential tests
should compare allowed paths, context behavior, installed groups, and connectivity.

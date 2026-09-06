# Scenario and measurement semantics

`scenarios/cube.json` is a complete schema-v1 example. IPv4 addresses and prefix
networks are unsigned 32-bit integers in network numeric order (10.0.0.1 =
167772161). Routers/interfaces/links/hosts have unique u32 IDs. A fabric link has
two interface IDs, positive capacity, integer latency, and a bidirectional up flag.
Capacity applies independently in each direction. Host interfaces use Spray;
fabric interfaces use Pointing. v1 accepts simple undirected graphs and disjoint
host prefixes, with one host attachment per interface.

Flows name source and destination host IDs, carry a positive integer demand rate,
and have a unique u64 flow_id. Different IDs are different flows, including between
the same endpoints. Flow definitions begin inactive. Every source/destination pair
may have many IDs; flow demand need not be equal. The benchmark uses permutation
and hub matrices; the cube uses all pairs with equal demand.

Events sort by (time, sequence), both u64. Duplicate keys are rejected. There is no
implicit phase priority: the scenario chooses the order explicitly. All events,
including those at the same timestamp, produce an observation of the active flows.
Each observation resolves whole flow paths instantaneously against the state at
that event; latency is summed as a measurement and does not advance virtual time.

- `link_state`, `router_state`, `interface_state`: change physical status.
- `topology_update`: replace the calculator's view. In v1 the replacement preserves
  wiring, IDs, capacities, and attachments, and changes operational flags only.
- `observe_topology`: harness shorthand for supplying the current physical view.
- `reconcile`: calculate and install; router=null means all routers, otherwise only
  that router. An unsuccessful calculation records an error and keeps installed
  state. Router-down clears that router's installed FIB; router-up requires a
  subsequent reconcile to restore it.
- `traffic_start` / `traffic_stop`: flow_ids=null means all flows; otherwise a set
  of existing flow IDs. Start/stop operations are idempotent.

Physical connectivity is an independent annotation, never used to choose a route.
Flows use the installed state and attempt the selected edge even when stale. They
stop before crossing a failed edge/router/interface. A down remote destination
does not magically suppress traffic at the source. Endpoint and component status
distinguish physical unreachability from routing failure; the failure reason and
traversed path remain available in both cases.

Every traversed directed link receives the flow's demand, even if the flow later
drops. Links not used have zero load. Dropped demand, delivered demand, and looped
demand partition offered demand. Utilization is demand/capacity; ratios can exceed
one because there is no congestion-control or queue model. Observations are
snapshots, not cumulative counters or integrated bytes. A loop trace ends at the
first repeated (router, context); its recorded load covers that finite prefix,
not the unbounded load of an endlessly circulating flow. Arithmetic overflow is
an explicit error.

`sampled_paths` and `sampled_first_hops` count delivered flow traces per host pair.
`exposed_first_hops` is the installed source-group size (which may be stale before
reconciliation). These are not edge-disjoint-path/min-cut estimates. Packet loss,
queues, throughput optimization, and the paper's LP oversubscription model are not
simulated. `compare` uses identical physical scenarios and traffic with separate
SprayPoint/SPF runs and makes no performance dominance assertion.

Results include final physical and supplied topology, desired/installed FIB,
per-event operations, per-flow outcomes, load distributions, sorted delivered hop
counts, diversity, calculation failures, and warnings. `reconciled` means installed
state matches a successful calculation of the current supplied view;
`topology_synchronized` separately means that view matches current physical state.
Result digest is printed outside the result body to avoid self-reference. Scenario
digest covers normalized input, including algorithm and all routing parameters.

The runtime has no clocks, threads, async machinery, sleeps, OS network calls, or
ambient RNG. Only CLI file I/O and test/benchmark harnesses interact with the OS.
Benchmarks use wall-clock timing outside the simulator. Property runners use fixed
seeds by default, disabled time limits, bounded shrinking, and complete JSON replay
artifacts. An explicit extra seed enables fresh exploration without changing runtime
determinism; see [property testing](testing.md).

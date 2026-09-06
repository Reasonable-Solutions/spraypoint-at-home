use proptest::prelude::*;
use proptest::strategy::Strategy as _;
use spraypoint_core::Strategy;
use spraypoint_core::*;
use spraypoint_sim::*;
use std::collections::BTreeSet;

#[derive(Clone, Debug)]
pub struct Input {
    pub n: u32,
    pub family: u8,
    pub seed: u64,
    pub sparse: bool,
    pub parents: Vec<u8>,
    pub extra: Vec<(u8, u8)>,
    pub attachments: Vec<u8>,
    pub flows: Vec<(u8, u8, u8)>,
    pub params: (u8, u8, u8, u8, bool),
    pub steps: Vec<(u8, u16, bool)>,
}

pub fn inputs() -> impl proptest::strategy::Strategy<Value = Input> {
    (
        prop_oneof![6 => 1u32..13, 3 => 13u32..33, 1 => 33u32..65],
        0u8..6,
        any::<u64>(),
        any::<bool>(),
        prop::collection::vec(any::<u8>(), 1..64),
        prop::collection::vec((any::<u8>(), any::<u8>()), 0..96),
        prop::collection::vec(any::<u8>(), 2..25),
        prop::collection::vec((any::<u8>(), any::<u8>(), 1u8..9), 0..25),
        (1u8..5, 1u8..5, 0u8..4, 1u8..9, any::<bool>()),
        prop::collection::vec((0u8..10, any::<u16>(), any::<bool>()), 0..65),
    )
        .prop_map(
            |(n, family, seed, sparse, parents, extra, attachments, flows, params, steps)| Input {
                n,
                family,
                seed,
                sparse,
                parents,
                extra,
                attachments,
                flows,
                params,
                steps,
            },
        )
}

pub fn edges(input: &Input) -> Vec<(Id, Id)> {
    let mut edges = BTreeSet::new();
    let mut insert = |a: Id, b: Id| {
        if a != b {
            edges.insert((a.min(b), a.max(b)));
        }
    };
    for u in 1..input.n {
        match input.family {
            0 => insert(
                u,
                input.parents[u as usize % input.parents.len()] as u32 % u,
            ),
            1 => insert(0, u),
            2 => insert(u - 1, u),
            3 => {} // Arbitrary graph: no connectivity scaffold.
            4 if u != input.n / 2 => {
                let start = if u < input.n / 2 { 0 } else { input.n / 2 };
                insert(
                    u,
                    start + input.parents[u as usize % input.parents.len()] as u32 % (u - start),
                );
            }
            5 => {
                for v in (u / 4 * 4)..u {
                    insert(v, u);
                }
            }
            _ => {}
        }
    }
    if input.family == 2 {
        insert(0, input.n - 1);
    }
    for &(a, b) in &input.extra {
        let (a, b) = (a as u32 % input.n, b as u32 % input.n);
        if input.family != 4 || (a < input.n / 2) == (b < input.n / 2) {
            insert(a, b);
        }
    }
    edges.into_iter().collect()
}

fn event(events: &mut Vec<Event>, action: EventAction) {
    let index = events.len() as u64;
    events.push(Event {
        time: index / 3,
        sequence: index % 3,
        action,
    });
}

pub fn scenario(input: &Input, spf: bool) -> Scenario {
    let (mut topology, _) = topology_from_edges(input.n, &edges(input));
    let mut hosts = Vec::new();
    for (index, &attachment) in input.attachments.iter().enumerate() {
        let id = index as Id;
        let router = attachment as Id % input.n;
        let interface = 100_000 + id;
        topology.interfaces.push(Interface {
            id: interface,
            router,
            context: Context::Spray,
            up: true,
        });
        let length = [24, 28, 32][(input.seed.wrapping_add(id as u64) % 3) as usize];
        let network = 0x0b000000 + id * 256;
        hosts.push(Host {
            id,
            router,
            interface,
            prefix: Prefix { network, length },
            address: network + u32::from(length != 32),
        });
    }
    for link in &mut topology.links {
        link.capacity = 1 + hash(input.seed, &[link.id as u64, 1]) % 1024;
        link.latency = hash(input.seed, &[link.id as u64, 2]) % 11;
    }
    if input.sparse {
        let router = |id: Id| {
            if id + 1 == input.n {
                u32::MAX
            } else {
                17 + id * 65537
            }
        };
        let interface = |id: Id| 1000 + id * 257;
        for r in &mut topology.routers {
            r.id = router(r.id);
        }
        for i in &mut topology.interfaces {
            i.id = interface(i.id);
            i.router = router(i.router);
        }
        for l in &mut topology.links {
            l.id = 7 + l.id * 4099;
            l.a = interface(l.a);
            l.b = interface(l.b);
        }
        let count = hosts.len();
        for (index, h) in hosts.iter_mut().enumerate() {
            h.id = if index + 1 == count {
                u32::MAX
            } else {
                500 + h.id * 37
            };
            h.router = router(h.router);
            h.interface = interface(h.interface);
        }
    }
    let flows: Vec<_> = input
        .flows
        .iter()
        .enumerate()
        .map(|(index, &(src, dst, demand))| Flow {
            src: hosts[src as usize % hosts.len()].id,
            dst: hosts[dst as usize % hosts.len()].id,
            demand: demand as u64,
            flow_id: if input.sparse && index + 1 == input.flows.len() {
                u64::MAX
            } else {
                index as u64 * 23 + 16
            },
        })
        .collect();
    let (p, h, levels, degree, automatic) = input.params;
    let strategy = if spf {
        Strategy::SpfEcmp
    } else {
        Strategy::Spraypoint {
            params: Params {
                p: if automatic { p.max(2) } else { p } as usize,
                h: h as usize,
                levels: if automatic {
                    None
                } else {
                    Some(1 + levels as usize % input.n as usize)
                },
                design_degree: degree as usize,
            },
        }
    };
    let mut physical = topology.clone();
    let mut history = vec![physical.clone()];
    let mut events = Vec::new();
    event(&mut events, EventAction::Reconcile { router: None });
    event(&mut events, EventAction::TrafficStart { flow_ids: None });
    for &(kind, selector, flag) in &input.steps {
        let index = selector as usize;
        let flow_ids = if flag {
            None
        } else {
            Some(
                flows
                    .get(index % flows.len().max(1))
                    .map(|f| vec![f.flow_id])
                    .unwrap_or_default(),
            )
        };
        let action = match kind {
            0 => {
                let len = physical.routers.len();
                let r = &mut physical.routers[index % len];
                r.up = flag;
                EventAction::RouterState {
                    router: r.id,
                    up: flag,
                }
            }
            1 if !physical.links.is_empty() => {
                let len = physical.links.len();
                let l = &mut physical.links[index % len];
                l.up = flag;
                EventAction::LinkState {
                    link: l.id,
                    up: flag,
                }
            }
            1 | 2 => {
                let len = physical.interfaces.len();
                let i = &mut physical.interfaces[index % len];
                i.up = flag;
                EventAction::InterfaceState {
                    interface: i.id,
                    up: flag,
                }
            }
            3 => EventAction::ObserveTopology,
            4 => EventAction::TopologyUpdate {
                topology: history[index % history.len()].clone(),
            },
            5 => EventAction::Reconcile { router: None },
            6 => EventAction::Reconcile {
                router: Some(physical.routers[index % physical.routers.len()].id),
            },
            7 => EventAction::TrafficStart { flow_ids },
            8 => EventAction::TrafficStop { flow_ids },
            9 => EventAction::TopologyUpdate {
                topology: topology.clone(),
            },
            _ => unreachable!(),
        };
        if kind <= 2 {
            history.push(physical.clone());
        }
        event(&mut events, action);
    }
    // Restore physical flags, then synchronize and reconcile. Intermediate
    // events above deliberately have no automatic observation or repair.
    for r in physical.routers.iter().filter(|r| !r.up) {
        event(
            &mut events,
            EventAction::RouterState {
                router: r.id,
                up: true,
            },
        );
    }
    for l in physical.links.iter().filter(|l| !l.up) {
        event(
            &mut events,
            EventAction::LinkState {
                link: l.id,
                up: true,
            },
        );
    }
    for i in physical.interfaces.iter().filter(|i| !i.up) {
        event(
            &mut events,
            EventAction::InterfaceState {
                interface: i.id,
                up: true,
            },
        );
    }
    event(&mut events, EventAction::ObserveTopology);
    event(&mut events, EventAction::Reconcile { router: None });
    event(&mut events, EventAction::TrafficStart { flow_ids: None });
    Scenario {
        version: 1,
        seed: input.seed,
        topology,
        hosts,
        flows,
        events,
        strategy,
    }
}

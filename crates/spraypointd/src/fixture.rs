use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use spraypoint_linux::*;
use spraypoint_sim::*;
use spraypointd::{read_json, write_json};
use std::{collections::BTreeMap, net::Ipv4Addr, path::Path};

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
enum Source {
    Generated {
        topology: String,
        routers: u32,
        degree: u32,
        seed: u64,
        p: usize,
        h: usize,
        levels: Option<usize>,
    },
    Scenario {
        path: String,
    },
}
fn default_true() -> bool {
    true
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Spec {
    source: Source,
    flows_per_pair: u32,
    #[serde(default = "default_true")]
    check_failures: bool,
}
#[derive(Serialize)]
struct RouterLayout {
    router: Id,
    namespace: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    host_namespace: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    host: Option<Id>,
    #[serde(skip_serializing_if = "Option::is_none")]
    host_address: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    router_address: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    prefix_length: Option<u8>,
    #[serde(skip_serializing_if = "Option::is_none")]
    host_interface: Option<String>,
    bindings: Bindings,
}
#[derive(Serialize)]
struct Endpoint {
    router: Id,
    interface: String,
    address: String,
}
#[derive(Serialize)]
struct LinkLayout {
    id: Id,
    a: Endpoint,
    b: Endpoint,
}
#[derive(Serialize)]
struct Manifest {
    version: u32,
    routers: Vec<RouterLayout>,
    links: Vec<LinkLayout>,
    flows_per_pair: u32,
    scenario_digest: String,
    require_source_revisit: bool,
}

fn scenario(spec: &Spec) -> Result<Scenario> {
    let mut s = match &spec.source {
        Source::Scenario { path } => read_json::<Scenario>(path)?,
        Source::Generated {
            topology,
            routers,
            degree,
            seed,
            p,
            h,
            levels,
        } => {
            let mut s = match topology.as_str() {
                "pair" if *routers == 2 && *degree == 1 => {
                    let mut s = cube_scenario(*seed, spec.flows_per_pair);
                    (s.topology, s.hosts) = topology_from_edges(2, &[(0, 1)]);
                    s
                }
                "cube" if *routers == 8 && *degree == 3 => {
                    cube_scenario(*seed, spec.flows_per_pair)
                }
                "regular" => generated_scenario(*routers, *degree, *seed, spec.flows_per_pair)?,
                "clos" => clos_scenario(*routers, *degree, *seed, spec.flows_per_pair)?,
                "fat-tree" => fat_tree_scenario(*routers, *seed, spec.flows_per_pair)?,
                _ => {
                    return Err(
                        "topology must be regular, clos, fat-tree, cube/8/3, or pair/2/1".into(),
                    );
                }
            };
            if matches!(topology.as_str(), "pair" | "clos" | "fat-tree") {
                s.strategy = Strategy::SpfEcmp;
            } else {
                s.strategy = Strategy::Spraypoint {
                    params: Params {
                        p: *p,
                        h: *h,
                        levels: *levels,
                        design_degree: *degree as usize,
                    },
                };
            }
            s
        }
    };
    if spec.flows_per_pair < 2 {
        return Err("at least two flows per pair are required for path-diversity testing".into());
    }
    s.flows = traffic_matrix(&s.hosts, spec.flows_per_pair, s.seed, "all-pairs")?;
    // The VM harness deliberately replaces source traffic/events with exhaustive experiments.
    s.events = vec![
        Event {
            time: 0,
            sequence: 0,
            action: EventAction::Reconcile { router: None },
        },
        Event {
            time: 0,
            sequence: 1,
            action: EventAction::TrafficStart { flow_ids: None },
        },
    ];
    s.normalized()
}
fn input(s: &Scenario) -> RoutingInput {
    RoutingInput {
        version: 1,
        seed: s.seed,
        strategy: s.strategy.clone(),
        topology: s.topology.clone(),
        hosts: s.hosts.clone(),
    }
}
fn layout(s: &Scenario, flows_per_pair: u32) -> Result<Manifest> {
    s.topology.validate(&s.hosts).map_err(|e| e.to_string())?;
    if s.topology
        .interfaces
        .iter()
        .any(|i| i.id as u64 >= ID_LIMIT)
    {
        return Err("interface IDs exceed reserved Linux range".into());
    }
    if s.topology.links.len() > 65536 {
        return Err("fabric exceeds /15 address allocation (65,536 links)".into());
    }
    let fabric = Prefix {
        network: 0xc6120000,
        length: 15,
    }; // 198.18.0.0/15
    for h in &s.hosts {
        if h.prefix.contains(fabric.network) || fabric.contains(h.prefix.network) {
            return Err("host prefix overlaps reserved fabric addresses".into());
        }
    }
    if s.topology.routers.iter().any(|r| !r.up)
        || s.topology.interfaces.iter().any(|i| !i.up)
        || s.topology.links.iter().any(|l| !l.up)
    {
        return Err("exhaustive VM fixture must start fully operational".into());
    }
    let interfaces: BTreeMap<_, _> = s.topology.interfaces.iter().map(|i| (i.id, i)).collect();
    let mut bindings: BTreeMap<Id, Bindings> = s
        .topology
        .routers
        .iter()
        .map(|r| {
            (
                r.id,
                Bindings {
                    router: r.id,
                    interfaces: BTreeMap::new(),
                },
            )
        })
        .collect();
    let mut links = vec![];
    for (ordinal, l) in s.topology.links.iter().enumerate() {
        let aa = fabric.network + ordinal as u32 * 2;
        let ab = aa + 1;
        let a = interfaces[&l.a];
        let b = interfaces[&l.b];
        if a.context != Context::Pointing || b.context != Context::Pointing {
            return Err("fabric ingress must use pointing context".into());
        }
        for (i, gw) in [(a, ab), (b, aa)] {
            bindings.get_mut(&i.router).unwrap().interfaces.insert(
                i.id,
                InterfaceBinding {
                    name: format!("i{}", i.id),
                    gateway: Some(gw),
                },
            );
        }
        links.push(LinkLayout {
            id: l.id,
            a: Endpoint {
                router: a.router,
                interface: format!("i{}", a.id),
                address: Ipv4Addr::from(aa).to_string(),
            },
            b: Endpoint {
                router: b.router,
                interface: format!("i{}", b.id),
                address: Ipv4Addr::from(ab).to_string(),
            },
        });
    }
    let mut routers = vec![];
    for r in &s.topology.routers {
        let hosts: Vec<_> = s.hosts.iter().filter(|h| h.router == r.id).collect();
        if hosts.len() > 1 {
            return Err("VM v1 supports at most one host prefix per router".into());
        }
        let mut binding = bindings.remove(&r.id).unwrap();
        let (host_namespace, host, host_address, router_address, prefix_length, host_interface) =
            if let Some(h) = hosts.first() {
                if h.prefix.length > 30 || interfaces[&h.interface].context != Context::Spray {
                    return Err(
                        "VM host attachments require a spray interface and prefix length <=30"
                            .into(),
                    );
                }
                let broadcast = h.prefix.network | (u32::MAX >> h.prefix.length);
                let address = (h.prefix.network + 1..=h.prefix.network + 2)
                    .find(|&a| a != h.address && a != broadcast && h.prefix.contains(a))
                    .ok_or("no router address in host prefix")?;
                if h.address == h.prefix.network || h.address == broadcast {
                    return Err("invalid host address for Ethernet attachment".into());
                }
                binding.interfaces.insert(
                    h.interface,
                    InterfaceBinding {
                        name: format!("i{}", h.interface),
                        gateway: None,
                    },
                );
                (
                    Some(format!("h{}", h.id)),
                    Some(h.id),
                    Some(Ipv4Addr::from(h.address).to_string()),
                    Some(Ipv4Addr::from(address).to_string()),
                    Some(h.prefix.length),
                    Some(format!("i{}", h.interface)),
                )
            } else {
                (None, None, None, None, None, None)
            };
        let expected = s
            .topology
            .interfaces
            .iter()
            .filter(|i| i.router == r.id)
            .count();
        if binding.interfaces.len() != expected || expected >= (RULE_END - RULE_BASE) as usize {
            return Err("unbound interface or exhausted rule range".into());
        }
        routers.push(RouterLayout {
            router: r.id,
            namespace: format!("r{}", r.id),
            host_namespace,
            host,
            host_address,
            router_address,
            prefix_length,
            host_interface,
            bindings: binding,
        });
    }
    Ok(Manifest {
        version: 1,
        routers,
        links,
        flows_per_pair,
        scenario_digest: digest("spraypoint-scenario-v1", s).map_err(|e| e.to_string())?,
        require_source_revisit: false,
    })
}
fn preflight(s: &Scenario, check_failures: bool) -> Result<()> {
    let base = input(s);
    for strategy in [s.strategy.clone(), Strategy::SpfEcmp] {
        let mut current = base.clone();
        current.strategy = strategy;
        let check = |i: &RoutingInput, label: &str| -> Result<()> {
            if let Err(e) = i.calculate() {
                eprintln!("preflight failure {label}: {e}");
                eprintln!(
                    "reproducing input: {}",
                    String::from_utf8(canonical(i).map_err(|e| e.to_string())?)
                        .map_err(|e| e.to_string())?
                );
                return Err(format!(
                    "unsupported/invalid exhaustive profile at {label}: {e}"
                ));
            }
            Ok(())
        };
        check(&current, "baseline")?;
        if !check_failures {
            continue;
        }
        for idx in 0..current.topology.links.len() {
            current.topology.links[idx].up = false;
            check(
                &current,
                &format!("link {} down", current.topology.links[idx].id),
            )?;
            current.topology.links[idx].up = true;
        }
        for idx in 0..current.topology.routers.len() {
            current.topology.routers[idx].up = false;
            check(
                &current,
                &format!("router {} down", current.topology.routers[idx].id),
            )?;
            current.topology.routers[idx].up = true;
        }
    }
    Ok(())
}
fn run() -> Result<()> {
    let args: Vec<_> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("build") if args.len() == 4 => {
            let spec: Spec = read_json(&args[2])?;
            let s = scenario(&spec)?;
            let mut manifest = layout(&s, spec.flows_per_pair)?;
            manifest.require_source_revisit = matches!(&spec.source,
                Source::Generated { topology, .. } if topology == "cube");
            preflight(&s, spec.check_failures)?;
            let out = Path::new(&args[3]); std::fs::create_dir_all(out).map_err(|e| e.to_string())?;
            write_json(out.join("scenario.json"), &s)?;
            write_json(out.join("input.json"), &input(&s))?;
            write_json(out.join("manifest.json"), &manifest)
        }
        Some("expected") if args.len() == 4 => {
            let i: RoutingInput = read_json(&args[2])?;
            write_json(&args[3], &i.calculate()?)
        }
        Some("learned-reference") if args.len()==4 => {
            use spraypoint_topology::*;
            let physical:RoutingInput=read_json(&args[2])?;
            let config:spraypointd::Config=read_json(&args[3])?;
            let source=config.holo.as_ref().ok_or("reference requires local source configuration")?;
            let router=config.bindings.router();
            let names:BTreeMap<_,_>=if source.interfaces.is_empty() {
                match &config.bindings {spraypointd::BackendBindings::Linux(b)=>b.interfaces.iter().map(|(&id,b)|(id,b.name.clone())).collect(),_=>return Err("missing control mapping".into())}
            } else {source.interfaces.clone()};
            let snapshot=StaticProvider{input:physical, router, interfaces:names}.snapshot()?;
            let realization=spraypointd::learned::Realization::new(&config.bindings,source)?;
            let (forwarding,_,input)=realization.realize(&snapshot,source)?;
            write_canonical(&serde_json::json!({"graph":snapshot.graph,"graph_digest":snapshot.graph.digest()?,"input_digest":digest("spraypoint-input-v1",&input).map_err(|e|e.to_string())?,"forwarding":forwarding,"forwarding_digest":digest("spraypoint-fib-v1",&forwarding).map_err(|e|e.to_string())?}),std::io::stdout()).map_err(|e|e.to_string())
        }
        #[cfg(target_os = "linux")]
        Some("learned-drift") if args.len() == 3 => {
            let host = spraypointd::learned::delete_remote_for_test(read_json(&args[2])?)?;
            write_canonical(&host, std::io::stdout()).map_err(|e| e.to_string())
        }
        Some("verify") if args.len() == 4 => {
            let i: RoutingInput = read_json(&args[2])?;
            let state: ForwardingState = read_json(&args[3])?;
            validate_forwarding(&i.topology, &i.hosts, &state)?;
            if state != i.calculate()? { return Err("observed FIB differs from calculator".into()); }
            Ok(())
        }
        #[cfg(target_os = "linux")]
        Some("kernel-test") if args.len() == 3 => {
            let config: spraypointd::Config = read_json(&args[2])?;
            let i: RoutingInput = read_json(&config.input_file)?;
            let router = config.bindings.router();
            let desired = local_state(&mut i.calculate()?, router);
            let weighted_states = match i.strategy.spraypoint_params() {
                Some((params, _)) => {
                    let mut out = vec![];
                    for weights in [
                        SprayWeights::HopDecay {
                            max_weight: 16,
                            decay: 4,
                        },
                        SprayWeights::NormalizedHopDecay {
                            max_weight: 252,
                            decay: 4,
                            prune_subquantum: false,
                        },
                        SprayWeights::NormalizedHopDecay {
                            max_weight: 252,
                            decay: 16,
                            prune_subquantum: false,
                        },
                        SprayWeights::NormalizedHopDecay {
                            max_weight: 252,
                            decay: 16,
                            prune_subquantum: true,
                        },
                        SprayWeights::AdaptiveHopDecay {
                            max_weight: 252,
                            min_decay: 2,
                            base_decay: 8,
                            max_decay: 16,
                            prune_subquantum: false,
                        },
                        SprayWeights::AdaptiveHopDecay {
                            max_weight: 252,
                            min_decay: 2,
                            base_decay: 8,
                            max_decay: 16,
                            prune_subquantum: true,
                        },
                    ] {
                        let mut iw = i.clone();
                        iw.strategy = Strategy::SpraypointWeighted { params, weights };
                        out.push(local_state(&mut iw.calculate()?, router));
                    }
                    out
                }
                None => vec![],
            };
            let expected_ifaces = match &config.bindings {
                spraypointd::BackendBindings::Linux(b) => b.interfaces.len(),
                spraypointd::BackendBindings::Vpp(b) => b.interfaces.len(),
            };
            let mut backend = LinuxBackend::new(config.bindings.linux()?, i)?;
            let counters = backend.interface_counters()?;
            if counters.len() != expected_ifaces {
                return Err("interface_counters missed bound interfaces".into());
            }
            backend.preflight(&desired)?;
            let plan = ReconcilePlan::between(&ForwardingState::default(), &desired);
            for cut in 0..=plan.operations.len() {
                backend.apply(&ForwardingOperation::DeleteRouter { router })?;
                for op in &plan.operations[..cut] { backend.apply(op)?; }
                backend.reconcile(&desired)?;
                if backend.read()? != desired || backend.reconcile(&desired)? != 0 {
                    return Err(format!("partial-plan recovery failed after {cut} operations"));
                }
            }
            for w_desired in &weighted_states {
                backend.preflight(w_desired)?;
                backend.reconcile(w_desired)?;
                if backend.read()? != *w_desired || backend.reconcile(w_desired)? != 0 {
                    return Err("weighted NHA_GROUP read-back or idempotence failed".into());
                }
            }
            if !weighted_states.is_empty() {
                backend.reconcile(&desired)?;
                if backend.read()? != desired || backend.reconcile(&desired)? != 0 {
                    return Err("weighted-to-uniform NHA_GROUP transition failed".into());
                }
            }
            println!("kernel operation-prefix recovery cases: {}", plan.operations.len() + 1);
            Ok(())
        }
        #[cfg(all(target_os = "linux", feature = "vpp"))]
        Some("vpp-test" | "vpp-drift" | "vpp-hash-drift") if args.len() == 3 => {
            let config: spraypointd::Config = read_json(&args[2])?;
            let i: RoutingInput = read_json(&config.input_file)?;
            let spraypointd::BackendBindings::Vpp(bindings) = config.bindings else {
                return Err("vpp-test needs VPP bindings".into());
            };
            let router = bindings.router;
            let api_socket = bindings.api_socket.clone();
            let desired = local_state(&mut i.calculate()?, router);
            let mut backend = spraypoint_vpp::VppBackend::new(
                spraypoint_vpp::NativeApi::new(&bindings.api_socket)?, bindings, i)?;
            backend.preflight(&desired)?;
            if args[1] == "vpp-hash-drift" {
                use spraypoint_vpp::{wire::{Api, Operation, Row}, SPRAY_TABLE, POINT_TABLE, GROUP_TABLE};
                let api = spraypoint_vpp::NativeApi::new(&api_socket)?;
                for id in [SPRAY_TABLE, POINT_TABLE, GROUP_TABLE] {
                    api.call(Operation::Hash, &Row { id, address: 3, ..Row::default() }, true)?;
                }
                api.call(Operation::RouterId, &Row::id(router.wrapping_add(2)), true)?;
                if backend.read()? != desired || backend.guards_match(&desired)? {
                    return Err("hash drift must preserve the logical FIB but fail convergence guards".into());
                }
                return Ok(());
            }
            if args[1] == "vpp-drift" {
                let host = *desired.routers[&router].spray.iter()
                    .find(|(_, e)| matches!(e.action, Action::Group { .. }))
                    .ok_or("drift test needs a remote destination")?.0;
                backend.apply(&ForwardingOperation::DeleteEntry {
                    router, context: Context::Spray, host,
                })?;
                if backend.read()? == desired { return Err("drift injection did not change VPP state".into()); }
                return Ok(());
            }
            let plan = ReconcilePlan::between(&ForwardingState::default(), &desired);
            for cut in 0..=plan.operations.len() {
                backend.apply(&ForwardingOperation::DeleteRouter { router })?;
                for op in &plan.operations[..cut] { backend.apply(op)?; }
                backend.reconcile(&desired)?;
                if backend.read()? != desired || backend.reconcile(&desired)? != 0 {
                    return Err(format!("VPP partial-plan recovery failed after {cut} operations"));
                }
            }
            println!("VPP operation-prefix recovery cases: {}", plan.operations.len() + 1);
            Ok(())
        }
        _ => Err("usage: spraypoint-fixture build SPEC OUTPUT_DIR | expected INPUT OUTPUT | verify INPUT OBSERVED_FIB | learned-reference PHYSICAL_INPUT LOCAL_CONFIG | learned-drift CONFIG | vpp-test CONFIG | vpp-drift CONFIG | vpp-hash-drift CONFIG".into()),
    }
}
fn main() {
    if let Err(e) = run() {
        eprintln!("{e}");
        std::process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn larger_layouts_have_unique_addresses_and_complete_bindings() {
        for (n, d) in [(8, 3), (16, 4), (100, 6), (1000, 64)] {
            let s = generated_with_traffic(n, d, 42, 2, "permutation").unwrap();
            let m = layout(&s, 2).unwrap();
            assert_eq!(m.routers.len(), n as usize);
            assert_eq!(m.links.len(), (n * d / 2) as usize);
            let addresses: std::collections::BTreeSet<_> = m
                .links
                .iter()
                .flat_map(|l| [&l.a.address, &l.b.address])
                .collect();
            assert_eq!(addresses.len(), m.links.len() * 2);
            assert_eq!(
                canonical(&m).unwrap(),
                canonical(&layout(&s, 2).unwrap()).unwrap()
            );
        }
    }
    #[test]
    fn exhaustive_cube_and_rejected_parameters() {
        let s = cube_scenario(72555, 2);
        preflight(&s, true).unwrap();
        let mut bad = s;
        bad.strategy = Strategy::Spraypoint {
            params: Params {
                p: 99,
                h: 1,
                levels: Some(1),
                design_degree: 3,
            },
        };
        assert!(preflight(&bad, true).is_err());
    }
    #[test]
    fn documented_larger_profile_supports_every_single_failure() {
        let spec =
            serde_json::from_str(include_str!("../../../nix/tests/profiles/regular-16.json"))
                .unwrap();
        preflight(&scenario(&spec).unwrap(), true).unwrap();
    }
    #[test]
    fn vpp_pair_and_degree_six_profiles_preflight() {
        for (topology, routers, degree, seed) in [("pair", 2, 1, 1), ("regular", 16, 6, 1)] {
            let spec: Spec = serde_json::from_value(serde_json::json!({
                "source": {"kind":"generated", "topology":topology,
                    "routers":routers,"degree":degree,"seed":seed,"p":1,"h":1,"levels":1},
                "flows_per_pair":2
            }))
            .unwrap();
            let s = scenario(&spec).unwrap();
            if routers == 2 {
                assert_eq!(s.strategy, Strategy::SpfEcmp);
            }
            preflight(&s, true).unwrap();
        }
    }
    #[test]
    fn clos_and_fat_tree_layouts_separate_hosts_from_transit_spines() {
        let clos = clos_scenario(16, 4, 1, 2).unwrap();
        let m = layout(&clos, 2).unwrap();
        assert_eq!(m.routers.len(), 20);
        assert_eq!(m.links.len(), 64);
        assert_eq!(
            m.routers
                .iter()
                .filter(|r| r.host_namespace.is_some())
                .count(),
            16
        );
        preflight(&clos, false).unwrap();

        let ft = fat_tree_scenario(4, 1, 2).unwrap();
        let mf = layout(&ft, 2).unwrap();
        assert_eq!(mf.routers.len(), 20);
        assert_eq!(mf.links.len(), 32);
        assert_eq!(
            mf.routers
                .iter()
                .filter(|r| r.host_namespace.is_some())
                .count(),
            8
        );
        preflight(&ft, false).unwrap();
    }

    #[test]
    fn campaign_12_mega_scale_and_pruned_high_radix_profiles_preflight() {
        for (routers, degree, p, h, levels) in [
            (24u32, 12u32, 2usize, 2usize, 1usize),
            (64, 6, 2, 2, 1),
            (64, 8, 2, 2, 1),
            (64, 16, 2, 2, 1),
            (128, 6, 2, 2, 2),
            (128, 8, 2, 2, 1),
            (128, 16, 2, 2, 1),
            (128, 32, 2, 2, 1),
            (256, 6, 2, 2, 2),
            (256, 8, 2, 2, 2),
            (256, 16, 2, 2, 1),
        ] {
            let spec: Spec = serde_json::from_value(serde_json::json!({
                "source": {
                    "kind": "generated",
                    "topology": "regular",
                    "routers": routers,
                    "degree": degree,
                    "seed": 1,
                    "p": p,
                    "h": h,
                    "levels": levels
                },
                "flows_per_pair": 2,
                "check_failures": false
            }))
            .unwrap();
            let s = scenario(&spec).unwrap();
            preflight(&s, false).unwrap();

            // Verify pruned NormalizedHopDecay across [2..16] preserves PutGroup-only RCU swaps.
            let mut inp_2 = input(&s);
            let params = Params {
                p,
                h,
                levels: Some(levels),
                design_degree: degree as usize,
            };
            inp_2.strategy = Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::NormalizedHopDecay {
                    max_weight: 252,
                    decay: 2,
                    prune_subquantum: true,
                },
            };
            let mut inp_16 = inp_2.clone();
            inp_16.strategy = Strategy::SpraypointWeighted {
                params,
                weights: SprayWeights::NormalizedHopDecay {
                    max_weight: 252,
                    decay: 16,
                    prune_subquantum: true,
                },
            };
            let fib_2 = inp_2.calculate().unwrap();
            let fib_16 = inp_16.calculate().unwrap();
            let plan = ReconcilePlan::for_router(&fib_2, &fib_16, 0);
            assert!(
                plan.operations
                    .iter()
                    .all(|op| matches!(op, ForwardingOperation::PutGroup { .. })),
                "pruned decay transition emitted non-PutGroup ops on {routers}/{degree}: {:?}",
                plan.operations
            );
        }

        for (topo, r, d) in [("clos", 64u32, 8u32), ("clos", 128, 16), ("fat-tree", 8, 0)] {
            let spec: Spec = serde_json::from_value(serde_json::json!({
                "source": {
                    "kind": "generated",
                    "topology": topo,
                    "routers": r,
                    "degree": d,
                    "seed": 1,
                    "p": 2,
                    "h": 2,
                    "levels": 1
                },
                "flows_per_pair": 2,
                "check_failures": false
            }))
            .unwrap();
            let s = scenario(&spec).unwrap();
            preflight(&s, false).unwrap();
        }
    }

    #[test]
    fn campaign_13_isocost_8_to_16_profiles_preflight() {
        // Exact iso-cable / iso-transceiver / iso-port pairs across 8-host and 16-host tiers:
        // - 8 hosts, 16 links: regular(8,4) [8 sw, 16 lnk] vs clos(8,2) [10 sw, 16 lnk]
        // - 8 hosts, 24 links: regular(8,6) [8 sw, 24 lnk] vs clos(8,3) [11 sw, 24 lnk]
        // - 8 hosts, 32 links: fat-tree k=4 [20 sw, 32 lnk, 8 hosts]
        // - 16 hosts, 32 links: regular(16,4) [16 sw, 32 lnk] vs clos(16,2) [18 sw, 32 lnk]
        // - 16 hosts, 48 links: regular(16,6) [16 sw, 48 lnk] vs clos(16,3) [19 sw, 48 lnk]
        // - 16 hosts, 64 links: regular(16,8) [16 sw, 64 lnk] vs clos(16,4) [20 sw, 64 lnk]
        for (topo, routers, degree, p, h, exp_sw, exp_lnk, exp_hosts) in [
            (
                "regular", 8u32, 4u32, 1usize, 1usize, 8usize, 16usize, 8usize,
            ),
            ("clos", 8, 2, 1, 1, 10, 16, 8),
            ("regular", 8, 6, 1, 1, 8, 24, 8),
            ("clos", 8, 3, 1, 1, 11, 24, 8),
            ("fat-tree", 4, 0, 1, 1, 20, 32, 8),
            ("regular", 16, 4, 1, 2, 16, 32, 16),
            ("clos", 16, 2, 1, 1, 18, 32, 16),
            ("regular", 16, 6, 2, 2, 16, 48, 16),
            ("clos", 16, 3, 1, 1, 19, 48, 16),
            ("regular", 16, 8, 2, 2, 16, 64, 16),
            ("clos", 16, 4, 1, 1, 20, 64, 16),
        ] {
            let spec: Spec = serde_json::from_value(serde_json::json!({
                "source": {
                    "kind": "generated",
                    "topology": topo,
                    "routers": routers,
                    "degree": degree,
                    "seed": 1,
                    "p": p,
                    "h": h,
                    "levels": 1
                },
                "flows_per_pair": 2,
                "check_failures": false
            }))
            .unwrap();
            let s = scenario(&spec).unwrap();
            let mf = layout(&s, 2).unwrap();
            assert_eq!(
                mf.routers.len(),
                exp_sw,
                "{topo} {routers}/{degree} switches"
            );
            assert_eq!(mf.links.len(), exp_lnk, "{topo} {routers}/{degree} links");
            assert_eq!(
                mf.routers
                    .iter()
                    .filter(|r| r.host_namespace.is_some())
                    .count(),
                exp_hosts,
                "{topo} {routers}/{degree} hosts"
            );
            preflight(&s, false).unwrap();
        }
    }
}

use spraypoint_core::*;
use spraypoint_vpp::{
    wire::*, Bindings, InterfaceBinding, VppBackend, GROUP_TABLE, POINT_TABLE, SPRAY_TABLE,
};
use std::{cell::RefCell, collections::BTreeMap, rc::Rc};

#[derive(Default)]
struct Device {
    tables: BTreeMap<u32, Row>,
    routes: BTreeMap<(u32, u32, u32), Row>,
    interfaces: Vec<Row>,
    ingress: BTreeMap<u32, u32>,
    addresses: BTreeMap<u32, Vec<Row>>,
    hashes: BTreeMap<u32, u32>,
    router_id: u32,
    fail_write: Option<usize>,
    fail_after_write: bool,
    writes: usize,
}
#[derive(Clone, Default)]
struct Fake(Rc<RefCell<Device>>);
impl Api for Fake {
    fn call(&self, op: Operation, r: &Row, add: bool) -> Result<Vec<Row>, String> {
        let mut d = self.0.borrow_mut();
        let query = match op {
            Operation::GetHash => Some(vec![Row {
                id: r.id,
                address: *d.hashes.get(&r.id).ok_or("missing hash table")?,
                length: d.router_id,
                ..Row::default()
            }]),
            Operation::Sources => Some(vec![Row::named(17, "attached_export")?]),
            Operation::Tables => Some(d.tables.values().cloned().collect()),
            Operation::Interfaces => Some(d.interfaces.clone()),
            Operation::Routes => Some(
                d.routes
                    .values()
                    .filter(|a| a.id == r.id)
                    .cloned()
                    .collect(),
            ),
            Operation::GetTable => Some(vec![Row::id(d.ingress.get(&r.id).copied().unwrap_or(0))]),
            Operation::Addresses => Some(d.addresses.get(&r.id).cloned().unwrap_or_default()),
            _ => None,
        };
        if let Some(rows) = query {
            return Ok(rows);
        }
        d.writes += 1;
        if d.fail_write == Some(d.writes) && !d.fail_after_write {
            return Err("injected API write failure".into());
        }
        match op {
            Operation::Table if add => {
                d.tables.insert(r.id, r.clone());
                d.hashes.entry(r.id).or_insert(0x9f);
            }
            Operation::Table => {
                d.tables.remove(&r.id);
                d.hashes.remove(&r.id);
            }
            Operation::Route if add => {
                if !d.tables.contains_key(&r.id) {
                    return Err("missing table".into());
                }
                d.routes.insert((r.id, r.address, r.length), r.clone());
            }
            Operation::Route => {
                d.routes.remove(&(r.id, r.address, r.length));
            }
            Operation::Bind => {
                if d.addresses.get(&r.id).is_some_and(|a| !a.is_empty()) {
                    return Err("address present during table change".into());
                }
                d.ingress.insert(r.id, r.address);
            }
            Operation::Address if add => {
                d.addresses.entry(r.id).or_default().push(r.clone());
            }
            Operation::Address => {
                d.addresses
                    .entry(r.id)
                    .or_default()
                    .retain(|a| a.address != r.address);
            }
            Operation::Hash => {
                d.hashes.insert(r.id, r.address);
            }
            Operation::RouterId => {
                d.router_id = r.id;
            }
            Operation::Flags => {}
            _ => unreachable!(),
        }
        if d.fail_write == Some(d.writes) && d.fail_after_write {
            return Err("injected lost API reply after successful write".into());
        }
        Ok(vec![])
    }
}
fn setup() -> (Fake, Bindings, RoutingInput, ForwardingState) {
    let s = spraypoint_sim::cube_scenario(72555, 2);
    let input = RoutingInput {
        version: 1,
        seed: s.seed,
        strategy: s.strategy,
        topology: s.topology,
        hosts: s.hosts,
    };
    let want = local_state(&mut input.calculate().unwrap(), 0);
    let fake = Fake::default();
    let interfaces = input
        .topology
        .interfaces
        .iter()
        .filter(|i| i.router == 0)
        .enumerate()
        .map(|(n, i)| {
            let mac = [2, 0, 0, 0, 0, n as u8 + 1];
            fake.0.borrow_mut().interfaces.push(Row {
                id: n as u32 + 1,
                mac,
                ..Row::default()
            });
            let host = input.hosts.iter().find(|h| h.interface == i.id);
            (
                i.id,
                InterfaceBinding {
                    mac,
                    address: host.map_or(0xc6120000 + 2 * n as u32, |h| h.prefix.network + 254),
                    prefix_length: host.map_or(31, |h| h.prefix.length),
                    gateway: (i.context == Context::Pointing).then_some(0xc6120001 + 2 * n as u32),
                },
            )
        })
        .collect();
    let bindings = Bindings {
        router: 0,
        api_socket: "/unused".into(),
        interfaces,
    };
    (fake, bindings, input, want)
}

#[test]
fn discovered_hosts_keep_existing_carriers_stable_and_restartable() {
    let (fake, bindings, input, want) = setup();
    let full = ForwardingCatalog::from_input(&input, 0).unwrap();
    let mut partial = full.clone();
    partial.hosts.retain(|h| h.id != 3);
    let mut reduced = want.clone();
    let mut f = (*reduced.routers[&0]).clone();
    f.spray.remove(&3);
    f.pointing.remove(&3);
    f.groups.remove(&4);
    reduced.routers.insert(0, f.into());
    let mut backend = VppBackend::from_catalog(fake.clone(), bindings.clone(), partial).unwrap();
    backend.reconcile(&reduced).unwrap();
    let before = fake.0.borrow().routes.clone();
    backend.extend_catalog(&full).unwrap();
    assert_eq!(fake.0.borrow().routes, before);
    backend.reconcile(&want).unwrap();
    assert_eq!(backend.reconcile(&want).unwrap(), 0);
    let mut restarted = VppBackend::from_catalog(fake.clone(), bindings, full).unwrap();
    assert_eq!(restarted.read().unwrap(), want);
    assert_eq!(restarted.reconcile(&want).unwrap(), 0);
    restarted.reconcile(&reduced).unwrap();
    assert_eq!(restarted.read().unwrap(), reduced);
    restarted.reconcile(&want).unwrap();
    assert_eq!(restarted.read().unwrap(), want);
}
#[test]
fn every_operation_prefix_recovers_from_actual_device_state() {
    let (_, _, _, want) = setup();
    let plan = ReconcilePlan::between(&ForwardingState::default(), &want);
    for cut in 0..=plan.operations.len() {
        let (fake, bindings, input, _) = setup();
        let mut b = VppBackend::new(fake.clone(), bindings.clone(), input.clone()).unwrap();
        for op in &plan.operations[..cut] {
            b.apply(op).unwrap();
        }
        drop(b);
        let mut b = VppBackend::new(fake, bindings, input).unwrap();
        b.reconcile(&want).unwrap();
        assert_eq!(b.read().unwrap(), want);
        assert_eq!(b.reconcile(&want).unwrap(), 0);
    }
}
#[test]
fn drift_restart_failure_and_restoration() {
    let (fake, bindings, input, want) = setup();
    let mut b = VppBackend::new(fake.clone(), bindings.clone(), input.clone()).unwrap();
    b.reconcile(&want).unwrap();
    let route = fake
        .0
        .borrow()
        .routes
        .keys()
        .find(|r| r.0 == GROUP_TABLE)
        .copied()
        .unwrap();
    fake.0.borrow_mut().routes.remove(&route);
    assert_ne!(b.read().unwrap(), want);
    b.reconcile(&want).unwrap();
    for edge in 0..input.topology.links.len() {
        let mut failed = input.clone();
        failed.topology.links[edge].up = false;
        let desired = local_state(&mut failed.calculate().unwrap(), 0);
        b.reconcile(&desired).unwrap();
        b.reconcile(&want).unwrap();
    }
    b.reconcile(&ForwardingState::default()).unwrap();
    assert!(fake.0.borrow().tables.is_empty());
    b.reconcile(&want).unwrap();
    // A VPP restart loses native state and may assign different interface indexes.
    {
        let mut d = fake.0.borrow_mut();
        d.tables.clear();
        d.routes.clear();
        d.ingress.clear();
        d.addresses.clear();
        d.hashes.clear();
        d.router_id = 0;
        for i in &mut d.interfaces {
            i.id += 100;
        }
    }
    b.reconcile(&want).unwrap();
    assert_eq!(b.read().unwrap(), want);
}

#[test]
fn vpp_generated_connected_routes_are_not_logical_fib_drift() {
    let (fake, bindings, input, want) = setup();
    let mut b = VppBackend::new(fake.clone(), bindings.clone(), input.clone()).unwrap();
    b.reconcile(&want).unwrap();
    let mut d = fake.0.borrow_mut();
    for (n, (&id, binding)) in bindings.interfaces.iter().enumerate() {
        let index = n as u32 + 1;
        let table = if binding.gateway.is_some() {
            POINT_TABLE
        } else {
            SPRAY_TABLE
        };
        let local = Path {
            kind: 1,
            ..Path::normal(index, binding.address)
        };
        let row = Row::route(table, binding.address, 32, &[local]).unwrap();
        d.routes.insert((table, binding.address, 32), row.clone());
        if let Some(gateway) = binding.gateway {
            let prefix = Row::route(table, binding.address, 31, &[Path::normal(index, 0)]).unwrap();
            d.routes.insert((table, binding.address & !1, 31), prefix);
            let peer = Row::route(table, gateway, 32, &[Path::normal(index, gateway)]).unwrap();
            d.routes.insert((table, gateway, 32), peer);
        } else {
            let host = input.hosts.iter().find(|h| h.interface == id).unwrap();
            // VPP preserves host bits on interface-created prefix dumps.
            d.routes
                .get_mut(&(table, host.prefix.network, 24))
                .unwrap()
                .address = binding.address;
            let mut imported = row;
            imported.id = POINT_TABLE;
            d.routes
                .insert((POINT_TABLE, binding.address, 32), imported);
            for t in [SPRAY_TABLE, POINT_TABLE] {
                let mut neighbor =
                    Row::route(t, host.address, 32, &[Path::normal(index, host.address)]).unwrap();
                if t == POINT_TABLE {
                    neighbor.paths[0] = Path::normal(u32::MAX, 0);
                    neighbor.source = 17;
                }
                d.routes.insert((t, host.address, 32), neighbor);
                for address in [host.prefix.network, host.prefix.network + 255] {
                    let drop = Row::route(
                        t,
                        address,
                        32,
                        &[Path {
                            kind: 2,
                            ..Path::normal(u32::MAX, 0)
                        }],
                    )
                    .unwrap();
                    d.routes.insert((t, address, 32), drop);
                }
            }
        }
    }
    drop(d);
    assert_eq!(b.read().unwrap(), want);
    assert_eq!(b.reconcile(&want).unwrap(), 0);
    let host = &input.hosts[0];
    fake.0
        .borrow_mut()
        .routes
        .get_mut(&(POINT_TABLE, host.address, 32))
        .unwrap()
        .source = 8;
    assert!(
        b.read().is_err(),
        "an API route must not masquerade as an opaque VPP import"
    );
}
#[test]
fn foreign_resources_and_invalid_desired_state_are_not_modified() {
    let (fake, bindings, input, want) = setup();
    fake.0
        .borrow_mut()
        .tables
        .insert(10000, Row::named(10000, "foreign").unwrap());
    assert!(VppBackend::new(fake.clone(), bindings.clone(), input.clone()).is_err());
    assert_eq!(fake.0.borrow().writes, 0);
    fake.0.borrow_mut().tables.clear();
    let mut b = VppBackend::new(fake.clone(), bindings, input).unwrap();
    let mut bad = want;
    let f = bad.routers.get_mut(&0).unwrap();
    let mut hops = f.groups[&0].to_vec();
    hops[0].weight = 2;
    f.groups.insert(0, hops.into());
    assert!(b.reconcile(&bad).is_err());
    assert_eq!(fake.0.borrow().writes, 0);
}
#[test]
fn c_bridge_layout_is_explicit() {
    assert_eq!(std::mem::size_of::<Path>(), 24);
    assert_eq!(std::mem::size_of::<Row>(), 16 + 64 + 8 + 255 * 24);
    assert!(Row::route(1, 0, 33, &[Path::default()]).is_err());
    assert!(Row::route(1, 0, 0, &vec![Path::default(); 256]).is_err());
}

#[test]
fn overlapping_fabric_and_host_subnets_are_rejected_before_writes() {
    // Containment in either direction, equal prefixes, the exact remote host
    // address, and a different address within that host's prefix are all unsafe.
    for host_router in [0, 1] {
        for length in [0, 16, 24, 30, 31] {
            for offset in [1, 128] {
                let (fake, mut bindings, input, _) = setup();
                let host = input
                    .hosts
                    .iter()
                    .find(|h| h.router == host_router)
                    .unwrap();
                let binding = bindings
                    .interfaces
                    .values_mut()
                    .find(|b| b.gateway.is_some())
                    .unwrap();
                binding.address = host.prefix.network + offset;
                binding.prefix_length = length;
                binding.gateway = Some(binding.address ^ 1);
                let error = VppBackend::new(fake.clone(), bindings, input)
                    .err()
                    .unwrap();
                assert!(error.contains("overlaps host prefix"), "{error}");
                assert_eq!(fake.0.borrow().writes, 0);
            }
        }
    }
}

#[test]
fn overlapping_local_fabric_subnets_are_rejected_but_adjacent_links_work() {
    let (fake, mut bindings, input, _) = setup();
    let ids: Vec<_> = bindings
        .interfaces
        .iter()
        .filter(|(_, b)| b.gateway.is_some())
        .map(|(&id, _)| id)
        .collect();
    let address = bindings.interfaces[&ids[0]].address;
    bindings.interfaces.get_mut(&ids[1]).unwrap().address = address ^ 1;
    bindings.interfaces.get_mut(&ids[1]).unwrap().gateway = Some(address);
    let error = VppBackend::new(fake.clone(), bindings, input)
        .err()
        .unwrap();
    assert!(error.contains("overlapping subnets"), "{error}");
    assert_eq!(fake.0.borrow().writes, 0);
    let (fake, bindings, input, want) = setup();
    VppBackend::new(fake, bindings, input)
        .unwrap()
        .reconcile(&want)
        .unwrap();
}

#[test]
fn live_hash_and_router_id_drift_are_detected_repaired_and_idempotent() {
    let (fake, bindings, input, want) = setup();
    let mut backend = VppBackend::new(fake.clone(), bindings.clone(), input.clone()).unwrap();
    backend.reconcile(&want).unwrap();
    for table in [SPRAY_TABLE, POINT_TABLE, GROUP_TABLE] {
        fake.0.borrow_mut().hashes.insert(table, 3);
        assert_eq!(backend.read().unwrap(), want); // Logical FIB alone is insufficient.
        assert!(!backend.guards_match(&want).unwrap());
        assert_eq!(backend.reconcile(&want).unwrap(), 1);
        assert_eq!(fake.0.borrow().hashes[&table], 31);
        assert!(backend.guards_match(&want).unwrap());
        assert_eq!(backend.reconcile(&want).unwrap(), 0);
    }
    fake.0.borrow_mut().router_id = 12345;
    assert!(!backend.guards_match(&want).unwrap());
    // A new backend must use device state, not a remembered successful setter.
    drop(backend);
    let mut backend = VppBackend::new(fake.clone(), bindings, input).unwrap();
    assert_eq!(backend.reconcile(&want).unwrap(), 1);
    assert_eq!(fake.0.borrow().router_id, 1);
    assert!(backend.guards_match(&want).unwrap());
    assert_eq!(backend.reconcile(&want).unwrap(), 0);
}

#[test]
fn every_individual_api_write_failure_recovers_including_inside_table_setup() {
    let (fake, bindings, input, want) = setup();
    VppBackend::new(fake.clone(), bindings, input)
        .unwrap()
        .reconcile(&want)
        .unwrap();
    let writes = fake.0.borrow().writes;
    for (cut, after) in (1..=writes).flat_map(|cut| [(cut, false), (cut, true)]) {
        let (fake, bindings, input, want) = setup();
        fake.0.borrow_mut().fail_write = Some(cut);
        fake.0.borrow_mut().fail_after_write = after;
        let mut backend = VppBackend::new(fake.clone(), bindings.clone(), input.clone()).unwrap();
        assert!(backend.reconcile(&want).is_err(), "write {cut}");
        drop(backend);
        fake.0.borrow_mut().fail_write = None;
        let mut backend = VppBackend::new(fake, bindings, input).unwrap();
        backend.reconcile(&want).unwrap();
        assert_eq!(backend.read().unwrap(), want);
        assert!(backend.guards_match(&want).unwrap());
        assert_eq!(backend.reconcile(&want).unwrap(), 0);
    }
}

#[test]
fn unavailable_or_malformed_hash_readback_never_claims_convergence() {
    struct FaultyHash(Fake, Result<Vec<Row>, String>);
    impl Api for FaultyHash {
        fn call(&self, op: Operation, row: &Row, add: bool) -> Result<Vec<Row>, String> {
            if op == Operation::GetHash {
                self.1.clone()
            } else {
                self.0.call(op, row, add)
            }
        }
    }
    for reply in [
        Err("getter unavailable".into()),
        Ok(vec![]),
        Ok(vec![Row::id(7)]),
        Ok(vec![Row::id(SPRAY_TABLE); 2]),
    ] {
        let (fake, bindings, input, want) = setup();
        VppBackend::new(fake.clone(), bindings.clone(), input.clone())
            .unwrap()
            .reconcile(&want)
            .unwrap();
        let mut backend =
            VppBackend::new(FaultyHash(fake.clone(), reply), bindings, input).unwrap();
        let before = fake.0.borrow().writes;
        assert!(backend.guards_match(&want).is_err());
        assert!(backend.reconcile(&want).is_err());
        assert_eq!(fake.0.borrow().writes, before);
    }
}

#[test]
fn put_entry_and_delete_group_enforce_group_references_without_full_read() {
    let (fake, bindings, input, want) = setup();
    let mut backend = VppBackend::new(fake.clone(), bindings, input).unwrap();
    let host = want.routers[&0]
        .spray
        .iter()
        .find_map(|(&h, e)| matches!(e.action, Action::Group { .. }).then_some((h, e.clone())))
        .unwrap();
    let Action::Group { id: group_id } = host.1.action else {
        unreachable!()
    };
    backend
        .apply(&ForwardingOperation::EnsureRouter { router: 0 })
        .unwrap();
    assert!(backend
        .apply(&ForwardingOperation::PutEntry {
            router: 0,
            context: Context::Spray,
            host: host.0,
            entry: host.1.clone(),
        })
        .is_err());
    backend.reconcile(&want).unwrap();
    assert!(backend
        .apply(&ForwardingOperation::DeleteGroup {
            router: 0,
            id: group_id,
        })
        .is_err());
}

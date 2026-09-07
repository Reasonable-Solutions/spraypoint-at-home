use spraypoint_core::*;
use spraypoint_topology::*;
use spraypointd::{
    learned::{Realization, SourceConfig},
    BackendBindings,
};

fn setup() -> (BackendBindings, SourceConfig, Snapshot) {
    let raw = serde_json::from_str(include_str!(
        "../../holo-topology/tests/fixtures/holo-0.9-state.json"
    ))
    .unwrap();
    let local = serde_json::from_str(include_str!(
        "../../holo-topology/tests/fixtures/holo-0.9-local.json"
    ))
    .unwrap();
    let source = SourceConfig {
        endpoint: "http://127.0.0.1:10161".into(),
        local,
        seed: 72555,
        strategy: Strategy::SpfEcmp,
        interfaces: Default::default(),
        poll_ms: 250,
    };
    let snapshot = holo_topology::decode(&raw, &source.local).unwrap();
    let bindings = BackendBindings::Linux(spraypoint_linux::Bindings {
        router: 0,
        interfaces: [
            (
                0,
                spraypoint_linux::InterfaceBinding {
                    name: "i0".into(),
                    gateway: None,
                },
            ),
            (
                2,
                spraypoint_linux::InterfaceBinding {
                    name: "i2".into(),
                    gateway: Some(0xc6120001),
                },
            ),
        ]
        .into(),
    });
    (bindings, source, snapshot)
}
#[test]
fn local_provisioning_then_discovery_withdrawal_and_restart() {
    let (bindings, source, snapshot) = setup();
    let mut real = Realization::new(&bindings, &source).unwrap();
    let safe = real.local_only();
    assert_eq!(safe.routers[&0].ingress.len(), 2);
    assert_eq!(safe.routers[&0].spray.len(), 1);
    assert!(safe.routers[&0].groups.is_empty());
    let (forwarding, catalog, input) = real.realize(&snapshot, &source).unwrap();
    assert_eq!(input.topology.routers.len(), 2);
    assert_eq!(forwarding.routers[&0].groups[&2][0].interface, 2);
    real.catalog.extend(&catalog).unwrap();
    assert_eq!(real.local_only(), safe); // decoding metadata never becomes routes
    let mut restarted = Realization::new(&bindings, &source).unwrap();
    restarted.catalog.extend(&real.catalog).unwrap();
    assert_eq!(restarted.realize(&snapshot, &source).unwrap().0, forwarding);
    let mut rebound = catalog;
    rebound.nexthops.get_mut(&2).unwrap().neighbor = 3;
    let old = real.catalog.clone();
    assert!(real.catalog.extend(&rebound).is_err());
    assert_eq!(real.catalog, old);
}
#[test]
fn wrong_binding_or_automatic_levels_rejected() {
    let (bindings, mut source, _) = setup();
    source.local.fabric.insert("i2".into(), 0xc612ffff);
    assert!(Realization::new(&bindings, &source).is_err());
    source.strategy = Strategy::Spraypoint {
        params: Params {
            p: 2,
            h: 1,
            levels: None,
            design_degree: 3,
        },
    };
    assert!(Realization::new(&bindings, &source).is_err());
}

use spraypoint_core::*;

fn square() -> (Topology, Vec<Host>) {
    let routers = (0..4).map(|id| Router { id, up: true }).collect();
    let mut interfaces: Vec<_> = (0..4)
        .map(|id| Interface {
            id,
            router: id,
            context: Context::Spray,
            up: true,
        })
        .collect();
    let hosts = (0..4)
        .map(|id| Host {
            id,
            router: id,
            interface: id,
            prefix: Prefix {
                network: id * 256,
                length: 24,
            },
            address: id * 256 + 1,
        })
        .collect();
    let mut links = vec![];
    for id in 0..4 {
        let a = 4 + id * 2;
        let b = a + 1;
        interfaces.push(Interface {
            id: a,
            router: id,
            context: Context::Pointing,
            up: true,
        });
        interfaces.push(Interface {
            id: b,
            router: (id + 1) % 4,
            context: Context::Pointing,
            up: true,
        });
        links.push(Link {
            id,
            a,
            b,
            capacity: 100,
            latency: 1,
            up: true,
        });
    }
    (
        Topology {
            routers,
            interfaces,
            links,
        },
        hosts,
    )
}

#[test]
fn fixed_hash_and_canonical_vectors() {
    assert_eq!(mix(0), 0xe220a8397b1dcdaf);
    assert_eq!(mix(1), 0x910a2dec89025cc1);
    assert_eq!(hash(0, &[0]), mix(1));
    assert_eq!(
        canonical(&serde_json::json!({"z":1,"a":[2,1]})).unwrap(),
        b"{\"a\":[2,1],\"z\":1}\n"
    );
    assert_ne!(digest("a", &0).unwrap(), digest("b", &0).unwrap());
}
#[test]
fn level_formula_and_input_validation() {
    let p = Params {
        p: 4,
        h: 2,
        levels: None,
        design_degree: 64,
    };
    assert_eq!(p.level_count(1000).unwrap(), 1);
    assert_eq!(
        Params {
            p: 2,
            design_degree: 4,
            ..p
        }
        .level_count(1000)
        .unwrap(),
        5
    );
    assert!(Params { p: 1, ..p }.level_count(8).is_err());
    let (mut t, h) = square();
    t.routers.push(t.routers[0].clone());
    assert!(t.validate(&h).is_err());
    let (t, mut h) = square();
    h[1].prefix = h[0].prefix;
    assert!(t.validate(&h).is_err());
}
#[test]
fn empty_inner_is_valid_when_all_nodes_are_waypoints() {
    let (t, h) = square();
    let c = calculate_spraypoint(
        &t,
        &h,
        0,
        Params {
            p: 1,
            h: 2,
            levels: Some(1),
            design_degree: 2,
        },
    )
    .unwrap();
    assert!(c
        .levels
        .iter()
        .all(|l| l.inner.is_empty() && l.outer.is_empty()));
    validate_forwarding(&t, &h, &c.forwarding).unwrap();
}
#[test]
fn spf_has_both_equal_paths_and_survives_partitions() {
    let (mut t, h) = square();
    let s = calculate_spf_ecmp(&t, &h).unwrap().forwarding;
    let f = &s.routers[&0];
    let Action::Group { id } = f.pointing[&2].action else {
        panic!()
    };
    assert_eq!(f.groups[&id].len(), 2);
    t.links[0].up = false;
    t.links[2].up = false;
    let s = calculate_spf_ecmp(&t, &h).unwrap().forwarding;
    assert_eq!(s.routers[&0].pointing[&1].action, Action::Unreachable);
    validate_forwarding(&t, &h, &s).unwrap();
}
#[test]
fn independent_verifier_rejects_a_cycle_and_invalid_edge() {
    let (t, h) = square();
    let mut s = calculate_spf_ecmp(&t, &h).unwrap().forwarding;
    let a = t.graph().adj[&0]
        .iter()
        .find(|h| h.neighbor == 1)
        .unwrap()
        .clone();
    let b = t.graph().adj[&1]
        .iter()
        .find(|h| h.neighbor == 0)
        .unwrap()
        .clone();
    s.routers.get_mut(&0).unwrap().groups.insert(3, vec![a]);
    s.routers.get_mut(&1).unwrap().groups.insert(3, vec![b]);
    assert!(validate_forwarding(&t, &h, &s)
        .unwrap_err()
        .contains("cycle"));
    s.routers.get_mut(&0).unwrap().groups.get_mut(&3).unwrap()[0].link = 99;
    assert!(validate_forwarding(&t, &h, &s)
        .unwrap_err()
        .contains("invalid nexthop"));
}
#[test]
fn reconciliation_is_idempotent_and_recoverable_after_any_operation() {
    let (mut t, h) = square();
    let original = calculate_spf_ecmp(&t, &h).unwrap().forwarding;
    t.links[0].up = false;
    let desired = calculate_spf_ecmp(&t, &h).unwrap().forwarding;
    let plan = ReconcilePlan::between(&original, &desired);
    for stop in 0..=plan.operations.len() {
        let mut actual = original.clone();
        for op in &plan.operations[..stop] {
            actual.apply(op).unwrap();
        }
        ReconcilePlan::between(&actual, &desired)
            .apply(&mut actual)
            .unwrap();
        assert_eq!(actual, desired);
        assert!(ReconcilePlan::between(&actual, &desired)
            .operations
            .is_empty());
    }
    let mut actual = desired;
    ReconcilePlan::between(&actual, &original)
        .apply(&mut actual)
        .unwrap();
    assert_eq!(actual, original);
}

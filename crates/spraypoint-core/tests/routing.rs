use proptest::prelude::*;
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
fn canonical_stream_and_digest_match_bytes_across_buffer_boundaries() {
    let value = vec!["escaped \" string\n and unicode: åäö"; 10000];
    let bytes = canonical(&value).unwrap();
    let mut streamed = vec![];
    write_canonical(&value, &mut streamed).unwrap();
    assert_eq!(streamed, bytes);
    let mut hasher = blake3::Hasher::new();
    hasher.update(b"stream-test\0");
    hasher.update(&bytes);
    assert_eq!(
        digest("stream-test", &value).unwrap(),
        hasher.finalize().to_hex().to_string()
    );

    struct FlushError;
    impl std::io::Write for FlushError {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            Ok(bytes.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Err(std::io::Error::other("flush failed"))
        }
    }
    assert!(write_canonical(&value, FlushError).unwrap_err().is_io());
}

proptest! {
    #![proptest_config(ProptestConfig { rng_seed: proptest::test_runner::RngSeed::Fixed(42), ..ProptestConfig::default() })]
    #[test]
    fn indexed_prefixes_match_linear_lookup(
        prefixes in prop::collection::vec((any::<u32>(), 0u8..40), 0..100),
        address in any::<u32>(),
    ) {
        let mut fib = RouterFib::default();
        for (host, (network, length)) in prefixes.into_iter().enumerate() {
            fib.spray.insert(host as Id, Entry {
                prefix: Prefix { network, length },
                action: Action::Deliver { host: host as Id, interface: 0 },
            });
        }
        let index = PrefixIndex::new(&fib.spray);
        let routes = PrefixRoutes::new(&fib.spray);
        prop_assert_eq!(index.lookup(address), fib.lookup(Context::Spray, address));
        prop_assert_eq!(routes.lookup(address).and_then(|id| fib.spray.get(&id)), fib.lookup(Context::Spray, address));
        for entry in fib.spray.values() {
            prop_assert_eq!(index.lookup(entry.prefix.network), fib.lookup(Context::Spray, entry.prefix.network));
            prop_assert_eq!(routes.lookup(entry.prefix.network).and_then(|id| fib.spray.get(&id)), fib.lookup(Context::Spray, entry.prefix.network));
        }
    }
}

#[test]
fn indexed_prefix_boundaries_and_equal_length_ties() {
    let mut fib = RouterFib::default();
    for (host, network, length) in [
        (1, 0, 0),
        (2, 0x0a000000, 8),
        (3, 0x0affffff, 8),
        (4, 0x0a000001, 32),
        (5, u32::MAX, 32),
        (6, 0x0a000001, 33),
    ] {
        fib.pointing.insert(
            host,
            Entry {
                prefix: Prefix { network, length },
                action: Action::Group { id: host as u64 },
            },
        );
    }
    let index = PrefixIndex::new(&fib.pointing);
    for address in [
        0,
        0x09ffffff,
        0x0a000000,
        0x0a000001,
        0x0affffff,
        0x0b000000,
        u32::MAX,
    ] {
        assert_eq!(
            index.lookup(address),
            fib.lookup(Context::Pointing, address)
        );
    }
    assert_eq!(
        index.lookup(0x0a123456).unwrap().action,
        Action::Group { id: 3 }
    );
}

#[test]
fn single_router_plan_matches_full_target_diff() {
    let (topology, hosts) = square();
    let state = calculate_spf_ecmp(&topology, &hosts).unwrap().forwarding;
    for actual in [&ForwardingState::default(), &state] {
        for desired in [&ForwardingState::default(), &state] {
            for router in [0, 1, 2, 3, u32::MAX] {
                let mut target = actual.clone();
                match desired.routers.get(&router) {
                    Some(fib) => {
                        target.routers.insert(router, fib.clone());
                    }
                    None => {
                        target.routers.remove(&router);
                    }
                }
                assert_eq!(
                    ReconcilePlan::for_router(actual, desired, router),
                    ReconcilePlan::between(actual, &target)
                );
            }
        }
    }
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
    s.routers
        .get_mut(&0)
        .unwrap()
        .groups
        .insert(3, vec![a].into());
    s.routers
        .get_mut(&1)
        .unwrap()
        .groups
        .insert(3, vec![b].into());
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

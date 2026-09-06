use spraypoint_core::*;
use spraypoint_sim::*;

#[test]
fn multiple_attachments_sparse_ids_and_input_order_preserve_routes() {
    let mut s = cube_scenario(72555, 1);
    // Add hosts in an order different from both router and host-ID order.
    for (id, router, up) in [(101, 0, true), (50, 0, false), (99, 7, true)] {
        let interface = 10000 + id;
        s.topology.interfaces.push(Interface {
            id: interface,
            router,
            context: Context::Spray,
            up,
        });
        s.hosts.push(Host {
            id,
            router,
            interface,
            prefix: Prefix {
                network: 0x0b000000 + id * 256,
                length: 24,
            },
            address: 0x0b000001 + id * 256,
        });
    }
    let sparse = |id: Id| if id == 7 { u32::MAX } else { id * 100003 + 17 };
    for router in &mut s.topology.routers {
        router.id = sparse(router.id);
    }
    for interface in &mut s.topology.interfaces {
        interface.router = sparse(interface.router);
    }
    for host in &mut s.hosts {
        host.router = sparse(host.router);
    }
    // Sparse ID hashes need not support this SprayPoint seed, but successful or
    // unsupported results must be independent of input order for both strategies.
    for strategy in [&s.strategy, &Strategy::SpfEcmp] {
        let expected = calculate(&s.topology, &s.hosts, s.seed, strategy);
        s.hosts.reverse();
        s.topology.routers.reverse();
        s.topology.interfaces.reverse();
        s.topology.links.reverse();
        assert_eq!(calculate(&s.topology, &s.hosts, s.seed, strategy), expected);
    }
    let graph = s.topology.graph();
    let result = calculate_spf_ecmp(&s.topology, &s.hosts).unwrap();
    for (&router, fib) in &result.forwarding.routers {
        assert_eq!(fib.pointing[&50].action, Action::Unreachable);
        for host in s.hosts.iter().filter(|h| graph.host_up(h)) {
            let distances = graph.distances([host.router]);
            if let Action::Group { id } = fib.pointing[&host.id].action {
                let expected: Vec<_> = graph.adj[&router]
                    .iter()
                    .filter(|hop| distances[&hop.neighbor] + 1 == distances[&router])
                    .cloned()
                    .collect();
                assert_eq!(*fib.groups[&id], expected);
            } else {
                assert_eq!(router, host.router);
            }
        }
    }
}

#[test]
fn shared_destination_groups_survive_failed_attachments() {
    let mut s = cube_scenario(72555, 1);
    for (id, up) in [(101, true), (50, false), (99, true)] {
        let interface = 10000 + id;
        s.topology.interfaces.push(Interface {
            id: interface,
            router: 0,
            context: Context::Spray,
            up,
        });
        s.hosts.push(Host {
            id,
            router: 0,
            interface,
            prefix: Prefix {
                network: 0x0b000000 + id * 256,
                length: 24,
            },
            address: 0x0b000001 + id * 256,
        });
    }
    for strategy in [&s.strategy, &Strategy::SpfEcmp] {
        let calculation = calculate(&s.topology, &s.hosts, s.seed, strategy).unwrap();
        for (&router, fib) in &calculation.forwarding.routers {
            assert_eq!(fib.pointing[&50].action, Action::Unreachable);
            if router != 0 {
                assert_eq!(fib.groups[&1], fib.groups[&102]);
                assert_eq!(fib.groups[&1], fib.groups[&100]);
            }
        }
        s.hosts.reverse();
        assert_eq!(
            calculate(&s.topology, &s.hosts, s.seed, strategy).unwrap(),
            calculation
        );
    }
}

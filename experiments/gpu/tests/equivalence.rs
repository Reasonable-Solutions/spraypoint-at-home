use spraypoint_core as core;
use spraypoint_experiments::{self as exp, realization, Routing};
use spraypoint_gpu_probe::{fixture, opencl::Gpu, Prepared};
use spraypoint_sim::Flow;

#[test]
fn flat_matches_existing_interpreter() {
    for seed in 0..4 {
        for routing in [Routing::SpfEcmp, Routing::SpfSingle, Routing::Spraypoint] {
            let mut r = fixture(8, 3, routing, seed, 5).unwrap();
            for f in &mut r.case.flows {
                f.demand = u64::MAX;
            }
            let p = Prepared::new(r).unwrap();
            p.verify(&p.cpu().unwrap()).unwrap();
            p.verify(&p.tracer().unwrap()).unwrap();
            assert!(p.reference[0].delivered_raw > u64::MAX as u128);
        }
    }
}
#[test]
fn weight_override_and_invalid_inputs() {
    let mut r = fixture(8, 3, Routing::SpfEcmp, 11, 8).unwrap();
    let mut state = exp::calculate(&r.case, &r.case.graph).unwrap().forwarding;
    for fib in state.routers.values_mut() {
        for group in fib.groups.values_mut() {
            let mut hs = group.to_vec();
            for (i, h) in hs.iter_mut().enumerate() {
                h.weight = if i == 0 { 1 } else { u32::MAX };
            }
            *group = hs.into();
        }
    }
    r.forwarding = Some(state);
    let p = Prepared::new(r.clone()).unwrap();
    p.verify(&p.cpu().unwrap()).unwrap();
    r.case.graph.edges[0].up = false;
    assert!(Prepared::new(r).is_err());
}
#[test]
fn flat_loop_is_explicit() {
    let mut p = Prepared::new(fixture(8, 3, Routing::SpfEcmp, 11, 1).unwrap()).unwrap();
    // Force every action to select a self-loop while preserving safe array bounds.
    for e in p.entries.chunks_exact_mut(4) {
        e.copy_from_slice(&[0, 1, 2, 1]);
    }
    p.hops = vec![0, 0, 1, 1];
    assert!(p.cpu().unwrap_err().contains("loop"));
}
#[test]
#[ignore = "requires an actual OpenCL GPU; run explicitly in the pinned GPU shell"]
fn gpu_tickets_match_hash_and_blake3() {
    let gpu = Gpu::new().unwrap();
    let mut input = vec![];
    let mut expected = vec![];
    let mut words = vec![];
    for i in 0..256u64 {
        for total in [1, 2, 3, 7, u32::MAX as u64, u64::MAX, (1u64 << 63) + 1] {
            for mode in 0..2 {
                let master = core::mix(i);
                let seed = core::mix(i + 1);
                let f = Flow {
                    src: (core::mix(i + 2) as u32),
                    dst: (core::mix(i + 3) as u32),
                    flow_id: core::mix(i + 4),
                    demand: 1,
                };
                let router = core::mix(i + 5) as u32;
                let context = if i % 2 == 0 {
                    core::Context::Spray
                } else {
                    core::Context::Pointing
                };
                input.extend([
                    mode,
                    master,
                    seed,
                    f.src as u64,
                    f.dst as u64,
                    f.flow_id,
                    router as u64,
                    context as u64,
                    total,
                    i,
                ]);
                expected.push(if mode == 0 {
                    core::hash(
                        seed,
                        &[
                            0x464c4f57,
                            f.src as u64,
                            f.dst as u64,
                            f.flow_id,
                            router as u64,
                            context as u64,
                        ],
                    ) % total
                } else {
                    realization::independent_ticket(master, seed, &f, router, context, total)
                });
                // Existing crate exposes tickets; total=MAX tests almost-full words. Also
                // check arbitrary counter words against an independent CPU implementation.
                words.push((master, seed, f, router, context, i));
            }
        }
    }
    let count = expected.len();
    let actual = gpu.run("tickets", &[&input], count, 2 * count).unwrap();
    assert_eq!(&actual[..count], expected);
    for (j, (master, seed, f, router, context, counter)) in words.into_iter().enumerate() {
        // Graph digest uses BLAKE3 too, but the exact domain message needs raw bytes.
        let mut bytes = b"spraypoint-independent-choice-v1\0".to_vec();
        for n in [
            master,
            seed,
            f.src as u64,
            f.dst as u64,
            f.flow_id,
            router as u64,
            context as u64,
            counter,
        ] {
            bytes.extend(n.to_le_bytes());
        }
        assert_eq!(bytes.len(), 97);
        let word = u64::from_le_bytes(blake3::hash(&bytes).as_bytes()[..8].try_into().unwrap());
        assert_eq!(actual[count + j], word);
    }
}
#[test]
#[ignore = "requires an actual OpenCL GPU; run explicitly in the pinned GPU shell"]
fn gpu_matches_exact_loads_and_detects_loop() {
    let gpu = Gpu::new().unwrap();
    for seed in 0..4 {
        for routing in [Routing::SpfEcmp, Routing::SpfSingle, Routing::Spraypoint] {
            let mut r = fixture(8, 3, routing, seed, 8).unwrap();
            for f in &mut r.case.flows {
                f.demand = u64::MAX;
            }
            let p = Prepared::new(r).unwrap();
            p.verify(&p.gpu(&gpu).unwrap()).unwrap();
            p.verify(&p.gpu(&gpu).unwrap()).unwrap();
        }
    }
    let mut p = Prepared::new(fixture(8, 3, Routing::SpfEcmp, 11, 1).unwrap()).unwrap();
    for e in p.entries.chunks_exact_mut(4) {
        e.copy_from_slice(&[0, 1, 2, 1]);
    }
    p.hops = vec![0, 0, 1, 1];
    assert!(p.gpu(&gpu).unwrap_err().contains("GPU status 2"));
}

#[test]
#[ignore = "requires an actual OpenCL GPU; run explicitly in the pinned GPU shell"]
fn gpu_failures_weights_ids_and_carry() {
    let gpu = Gpu::new().unwrap();
    let input = [u64::MAX, 0, 1, u64::MAX, u64::MAX, 1, 7, 9, 0];
    assert_eq!(
        gpu.run("carry_test", &[&input], 3, 9).unwrap(),
        [0, 1, 0, 0, 0, 1, 7, 9, 0]
    );
    for state in 0..3 {
        let mut r = fixture(16, 6, Routing::Spraypoint, 11, 8).unwrap();
        if state == 1 {
            r.case.graph.edges.remove(0);
        }
        if state == 2 {
            r.case.graph.nodes.retain(|n| n.id != 0);
            r.case.graph.edges.retain(|e| e.a != 0 && e.b != 0);
            r.case.endpoints.retain(|&h| h != 0);
            r.case.flows.retain(|f| f.src != 0 && f.dst != 0);
        }
        // Stable sparse IDs and uneven capacities must not become dense-index assumptions.
        for n in &mut r.case.graph.nodes {
            n.id = 100 + 7 * n.id;
        }
        for e in &mut r.case.graph.edges {
            e.id = 1000 + 11 * e.id;
            e.a = 100 + 7 * e.a;
            e.b = 100 + 7 * e.b;
            e.capacity = if e.id % 2 == 0 { 10 } else { 100 };
        }
        for h in &mut r.case.endpoints {
            *h = 100 + 7 * *h;
        }
        for f in &mut r.case.flows {
            f.src = 100 + 7 * f.src;
            f.dst = 100 + 7 * f.dst;
            f.demand = u64::MAX;
        }
        let mut fib = exp::calculate(&r.case, &r.case.graph).unwrap().forwarding;
        for router in fib.routers.values_mut() {
            for group in router.groups.values_mut() {
                let mut hops = group.to_vec();
                for (i, h) in hops.iter_mut().enumerate() {
                    h.weight = if i == 0 { 1 } else { u32::MAX };
                }
                *group = hops.into();
            }
        }
        r.forwarding = Some(fib);
        r.sampling.reverse();
        for s in &mut r.sampling {
            s.seeds.reverse();
        }
        r.case.flows.reverse();
        let p = Prepared::new(r).unwrap();
        p.verify(&p.cpu().unwrap()).unwrap();
        p.verify(&p.gpu(&gpu).unwrap()).unwrap();
    }
}

#[test]
#[ignore = "requires an actual OpenCL GPU; run explicitly in the pinned GPU shell"]
fn gpu_partial_dispatch_and_drop() {
    // 129*2*32=8256 lanes: one full dispatch and a short tail with nonzero offset.
    let mut p = Prepared::new(fixture(8, 3, Routing::Spraypoint, 11, 129).unwrap()).unwrap();
    let gpu = Gpu::new().unwrap();
    p.verify(&p.gpu(&gpu).unwrap()).unwrap();
    for e in p.entries.chunks_exact_mut(4) {
        e[2] = 0;
    }
    assert!(p.gpu(&gpu).unwrap_err().contains("GPU status 1"));
}

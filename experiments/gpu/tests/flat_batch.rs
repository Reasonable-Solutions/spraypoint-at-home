use spraypoint_experiments::{self as exp, realization::*, Routing};
use spraypoint_gpu_probe::{fixture, flat_batch};

fn bytes(batch: &BatchRequest, flat: bool) -> Result<Vec<u8>, String> {
    let mut out = vec![];
    let emit = |row| {
        out.extend(spraypoint_graph::json(&row)?);
        Ok(())
    };
    if flat {
        flat_batch::execute_batch(batch, emit)?;
    } else {
        execute_batch(batch, emit)?;
    }
    Ok(out)
}

#[test]
fn batches_match_bytes_with_normalization_large_demands_and_multiple_workloads() {
    for seed in 0..8 {
        for routing in [Routing::Spraypoint, Routing::SpfEcmp, Routing::SpfSingle] {
            let mut a = fixture(8, 3, routing, seed, 4).unwrap();
            a.sampling.reverse();
            for s in &mut a.sampling {
                s.seeds.reverse();
            }
            a.case.flows.reverse();
            for f in &mut a.case.flows {
                f.demand = u64::MAX;
            }
            let mut b = a.clone();
            b.case.flows.truncate(5);
            for compact in [false, true] {
                let batch = BatchRequest {
                    version: 1,
                    requests: vec![a.clone(), b.clone()],
                    compact,
                };
                assert_eq!(bytes(&batch, false).unwrap(), bytes(&batch, true).unwrap());
            }
        }
    }
}

#[test]
fn overrides_and_materialized_failures_match() {
    for failure in 0..3 {
        let mut r = fixture(8, 3, Routing::SpfEcmp, 11, 4).unwrap();
        if failure == 1 {
            r.case.graph.edges.remove(0);
        }
        if failure == 2 {
            r.case.graph.nodes.retain(|n| n.id != 3);
            r.case.graph.edges.retain(|e| e.a != 3 && e.b != 3);
            r.case.endpoints.retain(|id| *id != 3);
            r.case.flows.retain(|f| f.src != 3 && f.dst != 3);
        }
        let mut state = exp::calculate(&r.case, &r.case.graph).unwrap().forwarding;
        for fib in state.routers.values_mut() {
            for group in fib.groups.values_mut() {
                let mut hops = group.to_vec();
                for (i, h) in hops.iter_mut().enumerate() {
                    h.weight = if i == 0 { 1 } else { u32::MAX };
                }
                *group = hops.into();
            }
        }
        r.forwarding = Some(state);
        let batch = BatchRequest {
            version: 1,
            requests: vec![r],
            compact: true,
        };
        assert_eq!(bytes(&batch, false).unwrap(), bytes(&batch, true).unwrap());
    }
}

#[test]
fn unsupported_construction_and_invalid_batches_keep_reference_semantics() {
    let r = fixture(8, 3, Routing::Spraypoint, 11, 3).unwrap();
    let mut unsupported = r.clone();
    unsupported.case.params.p = 100;
    let batch = BatchRequest {
        version: 1,
        requests: vec![unsupported],
        compact: true,
    };
    assert_eq!(bytes(&batch, false), bytes(&batch, true));
    for kind in 0..6 {
        let mut b = BatchRequest {
            version: 1,
            requests: vec![r.clone()],
            compact: true,
        };
        match kind {
            0 => b.version = 2,
            1 => b.requests.clear(),
            2 => {
                let seed = b.requests[0].sampling[0].seeds[0];
                b.requests[0].sampling[0].seeds.push(seed);
            }
            3 => b.requests[0].case.graph.edges[0].up = false,
            4 => {
                b.requests.push(r.clone());
                b.requests[1].case.routing_seed += 1;
            }
            _ => b.requests[0].version = 2,
        }
        assert!(bytes(&b, false).is_err());
        assert_eq!(bytes(&b, false), bytes(&b, true));
    }
}

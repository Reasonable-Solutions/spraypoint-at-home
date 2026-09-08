use spraypoint_experiments::{allocation, realization::*, *};
use spraypoint_graph as graph;

fn request() -> Request {
    let a = allocation::Request {
        version: 1,
        graph: graph::regular(8, 3, 11).unwrap(),
        routing_seeds: vec![7],
        traffic_seeds: vec![9],
        flow_seeds: vec![3],
        flow_counts: vec![4],
        include_construction: false,
    };
    let t = allocation::schedule(&a)
        .unwrap()
        .into_iter()
        .find(|t| t.routing == Routing::SpfEcmp && t.traffic == "permutation")
        .unwrap();
    Request {
        version: 1,
        case: allocation::case(&a, &t).unwrap(),
        sampling: vec![
            Sampling {
                mode: Mode::Hash,
                master_seed: 0,
                seeds: vec![7, 8],
            },
            Sampling {
                mode: Mode::Independent,
                master_seed: 1,
                seeds: vec![9, 10],
            },
        ],
        forwarding: None,
    }
}

#[test]
fn scalar_batch_bytes_and_order_agree() {
    let a = request();
    let mut b = a.clone();
    b.case.flows.truncate(5);
    b.case.flows[0].demand = 100;
    let rs = vec![a, b];
    let mut scalar = vec![];
    for (i, r) in rs.iter().enumerate() {
        execute(r, |row| {
            scalar.push((i, graph::json(&row)?));
            Ok(())
        })
        .unwrap();
    }
    let mut batch = vec![];
    execute_many(&rs, |i, row| {
        batch.push((i, graph::json(&row)?));
        Ok(())
    })
    .unwrap();
    assert_eq!(scalar, batch);
    let mut reverse = vec![];
    execute_many(&rs.iter().cloned().rev().collect::<Vec<_>>(), |i, row| {
        reverse.push((1 - i, graph::json(&row)?));
        Ok(())
    })
    .unwrap();
    reverse.sort_by_key(|r| r.0);
    assert_eq!(scalar, reverse);
}

#[test]
fn compact_keeps_exact_large_totals_and_vector_digest() {
    let mut r = request();
    for f in &mut r.case.flows {
        f.demand = u64::MAX;
    }
    let mut full = vec![];
    execute(&r, |row| {
        full.push(row);
        Ok(())
    })
    .unwrap();
    let mut compact = vec![];
    execute_batch(
        &BatchRequest {
            version: 1,
            requests: vec![r],
            compact: true,
        },
        |row| {
            compact.push(row);
            Ok(())
        },
    )
    .unwrap();
    for (a, b) in full.iter().zip(compact) {
        if let (
            Record::Sample {
                loads,
                delivered_raw,
                hop_work_raw,
                ..
            },
            Projection::Compact {
                loads_digest,
                delivered_raw: d,
                hop_work_raw: w,
                ..
            },
        ) = (a, &b.record)
        {
            assert_eq!(loads_digest, &graph::digest(loads).unwrap());
            assert_eq!(delivered_raw, d);
            assert_eq!(hop_work_raw, w);
            assert!(*d > u64::MAX as u128);
        }
        // Streaming serialization must not round/truncate u128 via JSON Value.
        assert!(!graph::json(&b).unwrap().is_empty());
    }
}

#[test]
fn mismatched_calculations_rejected_before_output() {
    let a = request();
    let mut b = a.clone();
    b.case.routing_seed += 1;
    let mut emitted = false;
    assert!(execute_many(&[a, b], |_, _| {
        emitted = true;
        Ok(())
    })
    .is_err());
    assert!(!emitted);
}

#[test]
fn general_permutations_include_multiple_cycles_without_self_flows() {
    let mut multiple = false;
    for seed in 0..32 {
        let request = weighted::TrafficRequest {
            version: 1,
            graph: graph::regular(8, 3, 1).unwrap(),
            pattern: "permutation-derangement-v1".into(),
            traffic_seed: seed,
            pair_seed: Some(4),
            size_seed: 7,
            flow_ids: 4,
            sizes: weighted::Sizes::Equal,
        };
        let c = weighted::traffic(&request).unwrap();
        assert_eq!(
            graph::json(&c).unwrap(),
            graph::json(&weighted::traffic(&request).unwrap()).unwrap()
        );
        let pairs: std::collections::BTreeMap<_, _> =
            c.flows.iter().map(|f| (f.src, f.dst)).collect();
        assert_eq!(pairs.len(), 8);
        assert_eq!(
            pairs
                .values()
                .collect::<std::collections::BTreeSet<_>>()
                .len(),
            8
        );
        assert!(pairs.iter().all(|(a, b)| a != b));
        let mut seen = std::collections::BTreeSet::new();
        let mut current = 0;
        while seen.insert(current) {
            current = pairs[&current];
        }
        multiple |= seen.len() < 8;
    }
    assert!(multiple);
}

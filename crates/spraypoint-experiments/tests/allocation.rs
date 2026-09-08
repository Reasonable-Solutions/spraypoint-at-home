use spraypoint_experiments::{allocation::*, *};
use spraypoint_graph as graph;

fn request() -> Request {
    Request {
        version: 1,
        graph: graph::generate("routing-diamond", 4, 2, 0).unwrap().graph,
        routing_seeds: vec![42],
        traffic_seeds: vec![909, 910],
        flow_seeds: vec![271828, 271829],
        flow_counts: vec![1, 16],
        include_construction: false,
    }
}

fn observations(request: &Request) -> Vec<Observation> {
    let mut rows = vec![];
    execute(request, |row| {
        rows.push(row);
        Ok(())
    })
    .unwrap();
    rows
}

#[test]
fn cached_measurement_matches_independent_case_replay() {
    let request = request();
    let rows = observations(&request);
    assert_eq!(rows.len(), 4 * 5 * 2 * 2);
    assert_eq!(
        graph::json(&rows).unwrap(),
        graph::json(&observations(&request)).unwrap()
    );
    for row in rows {
        let case = case(&request, &row.treatment).unwrap();
        let full = run(&case).unwrap();
        assert_eq!(row.case_digest, full.case_digest);
        assert_eq!(row.graph_digest, full.graph_digest);
        assert_eq!(row.error, full.calculation.as_ref().err().cloned());
        if let Some(metrics) = row.metrics {
            let m = full.measurement.unwrap();
            assert_eq!(metrics.max_utilization, m.max_utilization);
            assert_eq!(metrics.delivered_demand, m.delivered_demand);
            assert_eq!(metrics.delivered_flows, m.delivered_flows);
            assert_eq!(
                metrics.mean_sampled_paths,
                m.pairs.iter().map(|p| p.sampled_paths).sum::<usize>() as f64
                    / m.pairs.len() as f64
            );
            assert_eq!(
                metrics.mean_permitted_paths,
                m.pairs
                    .iter()
                    .map(|p| p.permitted.path_count)
                    .sum::<usize>() as f64
                    / m.pairs.len() as f64
            );
            assert_eq!(
                row.forwarding_digest.unwrap(),
                spraypoint_core::digest("experiment-fib-v1", &full.calculation.unwrap().forwarding)
                    .unwrap()
            );
        }
    }
}

#[test]
fn traffic_and_hash_changes_do_not_recalculate_fib() {
    let rows = observations(&request());
    for row in &rows {
        for other in &rows {
            if row.treatment.routing == other.treatment.routing
                && row.treatment.h == other.treatment.h
            {
                assert_eq!(row.forwarding_digest, other.forwarding_digest);
                assert_eq!(row.error, other.error);
            }
            if row.treatment.traffic == other.treatment.traffic
                && row.treatment.traffic_seed == other.treatment.traffic_seed
                && row.treatment.flow_ids == other.treatment.flow_ids
            {
                assert_eq!(row.matrix_digest, other.matrix_digest);
            }
        }
    }
}

#[test]
fn optional_construction_matches_calculator_and_preserves_legacy_output() {
    let mut req = request();
    let legacy = observations(&req);
    assert!(legacy.iter().all(|r| r.construction.is_none()));
    assert!(!String::from_utf8(graph::json(&legacy).unwrap())
        .unwrap()
        .contains("\"construction\""));
    req.include_construction = true;
    let enriched = observations(&req);
    for (old, mut new) in legacy.into_iter().zip(enriched) {
        let calc = calculate(&case(&req, &new.treatment).unwrap(), &req.graph).unwrap();
        let construction = new.construction.take().unwrap();
        assert_eq!(
            construction.achieved_levels,
            calc.levels
                .iter()
                .map(|l| l.waypoints.len() - 1)
                .collect::<Vec<_>>()
        );
        assert_eq!(construction.warnings, calc.warnings);
        assert_eq!(graph::json(&old).unwrap(), graph::json(&new).unwrap());
    }
}

#[test]
fn invalid_schedules_rejected_and_unsupported_preserved() {
    let mut req = request();
    req.flow_seeds.push(req.flow_seeds[0]);
    assert!(schedule(&req).is_err());
    req = request();
    req.flow_counts = vec![0];
    assert!(schedule(&req).is_err());
    req = request();
    req.graph.edges.clear();
    assert!(schedule(&req).is_err());
    let witness: Case = serde_json::from_str(include_str!(
        "../../../docs/sweeps/small-v1/witnesses/low-case.json"
    ))
    .unwrap();
    req = request();
    req.graph = witness.graph;
    req.routing_seeds = vec![0, 1, 42, 72555];
    let rows = observations(&req);
    // Classification and measurements must match the independent existing API,
    // whether p=2 rescues this witness or not.
    for row in rows.iter().filter(|r| {
        r.treatment.flow_seed == 271828
            && r.treatment.flow_ids == 1
            && r.treatment.traffic == "all-pairs"
    }) {
        let full = run(&case(&req, &row.treatment).unwrap()).unwrap();
        assert_eq!(row.error, full.calculation.err());
        assert_eq!(row.metrics.is_some(), full.measurement.is_some());
    }
}

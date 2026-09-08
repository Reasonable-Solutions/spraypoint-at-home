use proptest::prelude::*;
use spraypoint_core::{ConstructionEvent, ConstructionPolicy};
use spraypoint_experiments::{calculate, trace, Case};

fn fixture(high: bool) -> Case {
    serde_json::from_str(if high {
        include_str!("../../../docs/sweeps/small-v1/witnesses/high-case.json")
    } else {
        include_str!("../../../docs/sweeps/small-v1/witnesses/low-case.json")
    })
    .unwrap()
}

#[test]
fn witness_original_results_and_fib_digests_are_unchanged() {
    let originals: Vec<spraypoint_experiments::campaign::Observation> = serde_json::from_str(
        include_str!("../../../docs/sweeps/small-v1/witnesses/original-observations.json"),
    )
    .unwrap();
    for original in originals {
        let mut case = fixture(original.status == "success");
        assert_eq!(case.graph.digest().unwrap(), original.graph_id);
        case.routing_seed = original.scheduled.seed;
        let traced = trace(&case).unwrap();
        assert_eq!(traced.trace.result, calculate(&case, &case.graph));
        match traced.trace.result {
            Ok(ref calculation) => assert_eq!(
                spraypoint_core::digest("experiment-fib-v1", &calculation.forwarding).unwrap(),
                original.forwarding_digest.unwrap()
            ),
            Err(ref error) => {
                assert_eq!(Some(error), original.error.as_ref());
                assert!(matches!(
                    traced.trace.events.last(),
                    Some(ConstructionEvent::Rejected { .. })
                ));
                assert!(traced.trace.events.iter().any(|event| matches!(event,
                    ConstructionEvent::Rings { inner, outer, .. } if inner.is_empty() && !outer.is_empty())));
            }
        }
        assert_eq!(
            spraypoint_graph::json(&traced).unwrap(),
            spraypoint_graph::json(&trace(&case).unwrap()).unwrap()
        );
    }
}

#[test]
fn trace_cli_is_byte_identical_across_processes() {
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../docs/sweeps/small-v1/witnesses/low-case.json");
    let execute = || {
        let result = std::process::Command::new(env!("CARGO_BIN_EXE_spraypoint-experiments"))
            .arg("trace")
            .arg(&path)
            .args(["--seed", "42"])
            .output()
            .unwrap();
        assert!(result.status.success());
        result.stdout
    };
    let first = execute();
    assert_eq!(first, execute());
    let result: spraypoint_experiments::ConstructionTrace = serde_json::from_slice(&first).unwrap();
    assert_eq!(result.case.routing_seed, 42);
    assert!(result.trace.result.is_err());
}

#[test]
fn low_witness_rejection_is_explained_by_two_local_choices() {
    for seed in 0..64 {
        for destination in 0..8 {
            let mut case = fixture(false);
            case.routing_seed = seed;
            case.endpoints = vec![destination];
            let result = trace(&case).unwrap();
            let bad_choice = match destination {
                6 => Some((7, 2)), // Omits leaf 0 from W1.
                7 => Some((6, 4)), // Omits the branch through 5 from W1.
                _ => None,
            };
            let trapped = bad_choice.is_some_and(|(parent, bad)| {
                result.trace.events.iter().any(|e| matches!(e,
                    ConstructionEvent::Selected { router, stage, ranked, .. }
                    if *router == parent && stage == "waypoint" && ranked.iter().any(|r| r.router == bad)))
            });
            assert_eq!(
                result.trace.result.is_err(),
                trapped,
                "seed={seed} destination={destination}"
            );
        }
    }
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(64))]
    #[test]
    fn observing_does_not_change_calculation(
        n in 2u32..12, seed in any::<u64>(), p in 1usize..5,
        h in 1usize..5, levels in 0usize..4, strict in any::<bool>(), failed in any::<bool>(),
    ) {
        let mut case = fixture(false);
        case.graph = spraypoint_graph::generate("connected-random", n, 3.min(n-1), seed).unwrap().graph;
        case.endpoints = (0..n).collect();
        case.routing_seed = seed;
        case.params.p = p; case.params.h = h; case.params.levels = Some(levels);
        case.policy = if strict { ConstructionPolicy::Strict } else { ConstructionPolicy::BoundedSmallV1 };
        if failed { case.failures.push(spraypoint_graph::Failure::Edge(case.graph.edges[0].id)); }
        let network = case.graph.fail(&case.failures).unwrap();
        let result = trace(&case).unwrap();
        prop_assert_eq!(&result.trace.result, &calculate(&case, &network));
        // Every selection must be exactly the lowest-ranked eligible candidates,
        // including deterministic hash/ID ties; trace ordering cannot change it.
        for window in result.trace.events.windows(2) {
            if let [ConstructionEvent::Candidates { destination, router, stage, level, limit, ranked },
                ConstructionEvent::Selected { destination: d, router: r, stage: s, level: l, ranked: selected }] = window {
                prop_assert_eq!((destination,router,stage,level), (d,r,s,l));
                prop_assert_eq!(selected, &ranked.iter().take(*limit).cloned().collect::<Vec<_>>());
            }
        }
    }
}

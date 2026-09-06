use spraypoint_core::*;
use spraypoint_sim::*;

#[test]
fn complete_results_roundtrip_through_bytes_reader_and_value() {
    let scenario = cube_scenario(72555, 4);
    for strategy in [scenario.strategy.clone(), Strategy::SpfEcmp] {
        let mut s = scenario.clone();
        s.strategy = strategy;
        let result = run(&s).unwrap();
        assert!(result.timeline.iter().flat_map(|s| &s.operations).any(|op| matches!(op, ForwardingOperation::SetIngress { ingress, .. } if !ingress.is_empty())));
        let bytes = canonical(&result).unwrap();
        for decoded in [
            serde_json::from_slice::<SimulationResult>(&bytes).unwrap(),
            serde_json::from_reader::<_, SimulationResult>(bytes.as_slice()).unwrap(),
            serde_json::from_value::<SimulationResult>(serde_json::to_value(&result).unwrap())
                .unwrap(),
        ] {
            assert_eq!(decoded, result);
            assert_eq!(canonical(&decoded).unwrap(), bytes);
            assert_eq!(decoded.digest().unwrap(), result.digest().unwrap());
        }
    }
}

#[test]
fn ingress_keys_cover_id_boundaries_and_reject_invalid_values() {
    let op = ForwardingOperation::SetIngress {
        router: 17,
        ingress: [(0, Context::Spray), (u32::MAX, Context::Pointing)].into(),
    };
    let bytes = canonical(&op).unwrap();
    assert_eq!(bytes, b"{\"kind\":\"set_ingress\",\"router\":17,\"ingress\":{\"0\":\"spray\",\"4294967295\":\"pointing\"}}\n");
    assert_eq!(
        serde_json::from_slice::<ForwardingOperation>(&bytes).unwrap(),
        op
    );
    // The tag can follow the buffered map as well as precede it.
    let reordered =
        r#"{"ingress":{"4294967295":"pointing","0":"spray"},"router":17,"kind":"set_ingress"}"#;
    assert_eq!(
        serde_json::from_str::<ForwardingOperation>(reordered).unwrap(),
        op
    );
    for key in ["-1", "4294967296", "1.5", "not-an-id", ""] {
        let value =
            serde_json::json!({"kind": "set_ingress", "router": 17, "ingress": {key: "spray"}});
        assert!(
            serde_json::from_value::<ForwardingOperation>(value).is_err(),
            "{key}"
        );
    }
    for ingress in [
        serde_json::json!({"0": "invalid"}),
        serde_json::json!([]),
        serde_json::Value::Null,
    ] {
        assert!(serde_json::from_value::<ForwardingOperation>(
            serde_json::json!({"kind": "set_ingress", "router": 17, "ingress": ingress})
        )
        .is_err());
    }
}

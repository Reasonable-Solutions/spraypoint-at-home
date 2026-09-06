#![cfg(feature = "rkyv-bench")]
use spraypoint_core::*;
use spraypoint_sim::*;

#[test]
fn real_fib_roundtrip_sharing_and_truncation() {
    let s = cube_scenario(72555, 4);
    let original = calculate(&s.topology, &s.hosts, s.seed, &s.strategy)
        .unwrap()
        .forwarding;
    let pair = (original.clone(), original.clone());
    let bytes = rkyv::to_bytes::<rkyv::rancor::Error>(&pair).unwrap();
    let mut decoded =
        rkyv::from_bytes::<(ForwardingState, ForwardingState), rkyv::rancor::Error>(&bytes)
            .unwrap();
    assert_eq!(decoded, pair);
    decoded
        .0
        .routers
        .get_mut(&0)
        .unwrap()
        .groups
        .get_mut(&0)
        .unwrap()[0]
        .weight += 1;
    assert_eq!(decoded.1, original);
    assert_ne!(decoded.0, original);
    for length in [0, 1, bytes.len() / 2, bytes.len() - 1] {
        assert!(rkyv::access::<
            rkyv::Archived<(ForwardingState, ForwardingState)>,
            rkyv::rancor::Error,
        >(&bytes[..length])
        .is_err());
    }
}

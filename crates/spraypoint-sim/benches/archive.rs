//! In-memory FIB comparison. Each sample allocates fresh output; destruction and
//! correctness checks are outside timings. Archive access includes validation.
use rkyv::{rancor::Error, Archived};
use spraypoint_core::*;
use spraypoint_sim::*;
use std::{hint::black_box, time::Instant};

fn measure<T>(routers: u32, repeat: usize, phase: &str, f: impl FnOnce() -> T) -> T {
    let start = Instant::now();
    let value = black_box(f());
    let micros = start.elapsed().as_micros();
    println!("{routers},{repeat},{phase},{micros}");
    value
}

// Exact route-key queries, not longest-prefix matching or complete flow tracing.
fn native_queries(state: &ForwardingState, queries: &[(Id, Id, bool)]) -> u64 {
    let mut sum = 0u64;
    for &(router, host, pointing) in queries {
        let fib = &state.routers[&router];
        let entry = &if pointing { &fib.pointing } else { &fib.spray }[&host];
        sum = sum.wrapping_add(entry.prefix.network as u64 + entry.prefix.length as u64);
        match entry.action {
            Action::Deliver { host, interface } => {
                sum = sum.wrapping_add(host as u64 + interface as u64)
            }
            Action::Group { id } => {
                sum = sum.wrapping_add(id);
                for hop in &fib.groups[&id] {
                    sum = sum.wrapping_add(
                        hop.neighbor as u64
                            + hop.interface as u64
                            + hop.link as u64
                            + hop.weight as u64,
                    );
                }
            }
            Action::Unreachable => sum = sum.wrapping_add(u64::MAX),
        }
    }
    sum
}

fn archived_queries(state: &Archived<ForwardingState>, queries: &[(Id, Id, bool)]) -> u64 {
    let mut sum = 0u64;
    for &(router, host, pointing) in queries {
        let router: Archived<Id> = router.into();
        let host: Archived<Id> = host.into();
        let fib = state.routers.get(&router).unwrap();
        let entry = if pointing { &fib.pointing } else { &fib.spray }
            .get(&host)
            .unwrap();
        sum =
            sum.wrapping_add(entry.prefix.network.to_native() as u64 + entry.prefix.length as u64);
        match &entry.action {
            ArchivedAction::Deliver { host, interface } => {
                sum = sum.wrapping_add(host.to_native() as u64 + interface.to_native() as u64)
            }
            ArchivedAction::Group { id } => {
                sum = sum.wrapping_add(id.to_native());
                for hop in fib.groups.get(id).unwrap().iter() {
                    sum = sum.wrapping_add(
                        hop.neighbor.to_native() as u64
                            + hop.interface.to_native() as u64
                            + hop.link.to_native() as u64
                            + hop.weight.to_native() as u64,
                    );
                }
            }
            ArchivedAction::Unreachable => sum = sum.wrapping_add(u64::MAX),
        }
    }
    sum
}

fn main() {
    println!("routers,repeat,phase,microseconds");
    for (routers, degree, p) in [(100, 6, 2), (1000, 64, 4)] {
        let mut scenario = generated_with_traffic(routers, degree, 42, 1, "permutation").unwrap();
        scenario.strategy = Strategy::Spraypoint {
            params: Params {
                p,
                h: 2,
                levels: None,
                design_degree: degree as usize,
            },
        };
        let state = calculate(
            &scenario.topology,
            &scenario.hosts,
            scenario.seed,
            &scenario.strategy,
        )
        .unwrap()
        .forwarding;
        let queries: Vec<_> = (0..100_000)
            .map(|i| {
                (
                    (mix(i) % routers as u64) as Id,
                    (mix(i + 1) % routers as u64) as Id,
                    i % 2 == 0,
                )
            })
            .collect();
        let expected = native_queries(&state, &queries);
        // Repeat 0 warms code/allocator caches and is excluded from reported medians.
        for repeat in 0..=3 {
            let json = measure(routers, repeat, "json_encode", || {
                canonical(&state).unwrap()
            });
            let archive = measure(routers, repeat, "rkyv_encode", || {
                rkyv::to_bytes::<Error>(&state).unwrap()
            });
            if repeat == 0 {
                eprintln!(
                    "routers={routers} json_bytes={} rkyv_bytes={} query_count={}",
                    json.len(),
                    archive.len(),
                    queries.len()
                );
            }
            let decoded: ForwardingState = measure(routers, repeat, "json_decode", || {
                serde_json::from_slice(&json).unwrap()
            });
            assert_eq!(decoded, state);
            drop(decoded);
            let archived = measure(routers, repeat, "rkyv_validate_access", || {
                rkyv::access::<Archived<ForwardingState>, Error>(&archive).unwrap()
            });
            let decoded = measure(routers, repeat, "rkyv_deserialize_after_validation", || {
                rkyv::deserialize::<ForwardingState, Error>(archived).unwrap()
            });
            assert_eq!(decoded, state);
            drop(decoded);
            assert_eq!(
                measure(routers, repeat, "native_100k_route_queries", || {
                    native_queries(&state, black_box(&queries))
                }),
                expected
            );
            assert_eq!(
                measure(routers, repeat, "archived_100k_route_queries", || {
                    archived_queries(archived, black_box(&queries))
                }),
                expected
            );
            measure(routers, repeat, "json_stream_to_sink", || {
                write_canonical(&state, std::io::sink()).unwrap()
            });
        }
    }
}

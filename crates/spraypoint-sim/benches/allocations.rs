//! Requested heap bytes, not RSS. Counter overhead makes these timings unsuitable
//! for speed comparisons; use phases/scale or the uninstrumented CLI for those.
use spraypoint_core::*;
use spraypoint_sim::*;
use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicUsize, Ordering::Relaxed};

struct Counting;
static LIVE: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);
static CALLS: AtomicUsize = AtomicUsize::new(0);
static BYTES: AtomicUsize = AtomicUsize::new(0);

fn allocated(size: usize) {
    CALLS.fetch_add(1, Relaxed);
    BYTES.fetch_add(size, Relaxed);
    let live = LIVE.fetch_add(size, Relaxed) + size;
    PEAK.fetch_max(live, Relaxed);
}

// SAFETY: every allocation operation delegates unchanged to System. Counters
// neither inspect nor change returned pointers, alignment, or allocation sizes.
unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc(layout);
        if !pointer.is_null() {
            allocated(layout.size());
        }
        pointer
    }
    unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
        let pointer = System.alloc_zeroed(layout);
        if !pointer.is_null() {
            allocated(layout.size());
        }
        pointer
    }
    unsafe fn dealloc(&self, pointer: *mut u8, layout: Layout) {
        System.dealloc(pointer, layout);
        LIVE.fetch_sub(layout.size(), Relaxed);
    }
    unsafe fn realloc(&self, pointer: *mut u8, layout: Layout, size: usize) -> *mut u8 {
        let result = System.realloc(pointer, layout, size);
        if !result.is_null() {
            LIVE.fetch_sub(layout.size(), Relaxed);
            allocated(size);
        }
        result
    }
}

#[global_allocator]
static ALLOCATOR: Counting = Counting;

fn measure<T>(name: &str, f: impl FnOnce() -> T) -> T {
    let start = LIVE.load(Relaxed);
    PEAK.store(start, Relaxed);
    CALLS.store(0, Relaxed);
    BYTES.store(0, Relaxed);
    let result = f();
    let calls = CALLS.load(Relaxed);
    let bytes = BYTES.load(Relaxed);
    let peak = PEAK.load(Relaxed) - start;
    let retained = LIVE.load(Relaxed) as i128 - start as i128;
    println!("{name},{calls},{bytes},{peak},{retained}");
    result
}

fn main() {
    println!("phase,allocation_and_reallocation_calls,requested_bytes,peak_extra_live_bytes,retained_extra_live_bytes");
    let mut scenario = generated_with_traffic(1000, 64, 42, 16, "permutation").unwrap();
    scenario.strategy = Strategy::Spraypoint {
        params: Params {
            p: 4,
            h: 2,
            levels: None,
            design_degree: 64,
        },
    };
    let calculation = measure("calculate_1000", || {
        calculate(
            &scenario.topology,
            &scenario.hosts,
            scenario.seed,
            &scenario.strategy,
        )
        .unwrap()
    });
    #[cfg(feature = "rkyv-bench")]
    {
        let state = &calculation.forwarding;
        let json = measure("json_encode_1000", || canonical(state).unwrap());
        let archive = measure("rkyv_encode_1000", || {
            rkyv::to_bytes::<rkyv::rancor::Error>(state).unwrap()
        });
        let decoded: ForwardingState = measure("json_decode_1000", || {
            serde_json::from_slice(&json).unwrap()
        });
        assert_eq!(&decoded, state);
        drop(decoded);
        let archived = measure("rkyv_validate_access_1000", || {
            rkyv::access::<rkyv::Archived<ForwardingState>, rkyv::rancor::Error>(&archive).unwrap()
        });
        let decoded = measure("rkyv_deserialize_validated_1000", || {
            rkyv::deserialize::<ForwardingState, rkyv::rancor::Error>(archived).unwrap()
        });
        assert_eq!(&decoded, state);
    }
    drop(calculation);
    let result = measure("simulate_1000", || run(&scenario).unwrap());
    assert!(result.failures.is_empty());
    assert!(result
        .flow_results
        .iter()
        .all(|f| f.outcome == Outcome::Delivered));
    drop(result);
    let mut steady = generated_with_traffic(100, 6, 42, 16, "permutation").unwrap();
    for time in 1..=64 {
        steady.events.push(Event {
            time,
            sequence: 0,
            action: EventAction::ObserveTopology,
        });
    }
    let result = measure("steady_66_events_1600_flows", || run(&steady).unwrap());
    assert!(result.failures.is_empty());
    assert_eq!(result.timeline.len(), 66);
    assert!(result
        .flow_results
        .iter()
        .all(|f| f.outcome == Outcome::Delivered));
}

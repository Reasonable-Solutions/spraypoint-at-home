//! Deterministic UDP burst/reordering and TCP chunked/bulk workload tool for
//! flowlet VM experiments. Contains no routing or forwarding logic.
use serde::{Deserialize, Serialize};
use spraypoint_core::write_canonical;
use std::{
    collections::BTreeMap,
    fs::File,
    io::{Read, Write},
    net::{SocketAddr, TcpListener, TcpStream, UdpSocket},
    path::Path,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};

const UDP_MAGIC: [u8; 4] = *b"SPFL";
const UDP_HEADER_LEN: usize = 32;
const TCP_MAGIC: [u8; 4] = *b"SPTC";
const TCP_HEADER_LEN: usize = 16;
const TCP_FLAG_ACK_CHUNK: u32 = 1;

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct UdpFlowSpec {
    flow_id: u32,
    dst: String,
    dst_host: u32,
    payload_bytes: usize,
    burst_bytes: usize,
    gap_us: u64,
    #[serde(default)]
    burst_rate_bps: u64,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct UdpClientJob {
    bind_ip: String,
    start_barrier: Option<String>,
    duration_ms: u64,
    flows: Vec<UdpFlowSpec>,
}

#[derive(Clone, Debug, Serialize)]
struct UdpClientFlowReport {
    flow_id: u32,
    dst_host: u32,
    sent_packets: u64,
    sent_bytes: u64,
    bursts_sent: u64,
    elapsed_ms: u64,
    sent_bps: f64,
}

#[derive(Clone, Debug, Serialize)]
struct UdpClientReport {
    elapsed_ms: u64,
    flows: Vec<UdpClientFlowReport>,
}

#[derive(Clone, Debug, Default, Serialize, PartialEq, Eq)]
struct ReorderTracker {
    received_packets: u64,
    received_bytes: u64,
    highest_seq: Option<u64>,
    out_of_order_packets: u64,
    max_reorder_extent: u64,
    duplicate_packets: u64,
    bursts_seen: u64,
    last_burst_id: Option<u32>,
}

impl ReorderTracker {
    fn observe(&mut self, seq: u64, burst_id: u32, bytes: u64) {
        self.received_packets += 1;
        self.received_bytes += bytes;
        if self.last_burst_id != Some(burst_id) {
            self.bursts_seen += 1;
            self.last_burst_id = Some(burst_id);
        }
        match self.highest_seq {
            None => self.highest_seq = Some(seq),
            Some(hi) if seq > hi => self.highest_seq = Some(seq),
            Some(hi) if seq == hi => self.duplicate_packets += 1,
            Some(hi) => {
                self.out_of_order_packets += 1;
                let extent = hi - seq;
                if extent > self.max_reorder_extent {
                    self.max_reorder_extent = extent;
                }
            }
        }
    }
}

#[derive(Clone, Debug, Serialize)]
struct UdpServerFlowReport {
    flow_id: u32,
    received_packets: u64,
    received_bytes: u64,
    highest_seq: u64,
    out_of_order_packets: u64,
    out_of_order_rate: f64,
    max_reorder_extent: u64,
    duplicate_packets: u64,
    bursts_seen: u64,
    goodput_bps: f64,
}

#[derive(Clone, Debug, Serialize)]
struct UdpServerReport {
    elapsed_ms: u64,
    active_ms: u64,
    received_packets: u64,
    received_bytes: u64,
    out_of_order_packets: u64,
    out_of_order_rate: f64,
    max_reorder_extent: u64,
    goodput_bps: f64,
    flows: Vec<UdpServerFlowReport>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct TcpFlowSpec {
    flow_id: u32,
    dst: String,
    dst_host: u32,
    chunk_bytes: usize,
    think_us: u64,
    #[serde(default)]
    mode: Option<String>,
    #[serde(default)]
    rounds: u64,
    #[serde(default)]
    start_delay_ms: u64,
    #[serde(default)]
    active_ms: u64,
    #[serde(default)]
    role: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct TcpClientJob {
    bind_ip: String,
    start_barrier: Option<String>,
    duration_ms: u64,
    #[serde(default)]
    mptcp: bool,
    flows: Vec<TcpFlowSpec>,
}

#[derive(Clone, Debug, Default, Serialize)]
struct TcpInfoSnapshot {
    total_retrans: u32,
    reordering: u32,
    rtt_us: u32,
    rttvar_us: u32,
    lost: u32,
}

#[derive(Clone, Debug, Serialize)]
struct TcpClientFlowReport {
    flow_id: u32,
    dst_host: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    role: Option<String>,
    sent_bytes: u64,
    chunks_sent: u64,
    elapsed_ms: u64,
    sent_bps: f64,
    chunk_p50_us: u64,
    chunk_p95_us: u64,
    chunk_p99_us: u64,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    sample_latencies_us: Vec<u64>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    interval_bytes: Vec<u64>,
    tcp_info: Option<TcpInfoSnapshot>,
}

#[derive(Clone, Debug, Serialize)]
struct TcpClientReport {
    elapsed_ms: u64,
    flows: Vec<TcpClientFlowReport>,
}

#[derive(Clone, Debug, Serialize)]
struct TcpServerFlowReport {
    flow_id: u32,
    received_bytes: u64,
    chunks_received: u64,
    elapsed_ms: u64,
    goodput_bps: f64,
}

#[derive(Clone, Debug, Serialize)]
struct TcpServerReport {
    received_bytes: u64,
    goodput_bps: f64,
    flows: Vec<TcpServerFlowReport>,
}

fn encode_udp_header(
    buf: &mut [u8],
    flow_id: u32,
    burst_id: u32,
    burst_last: u32,
    seq: u64,
    tx_ns: u64,
) {
    buf[0..4].copy_from_slice(&UDP_MAGIC);
    buf[4..8].copy_from_slice(&flow_id.to_be_bytes());
    buf[8..12].copy_from_slice(&burst_id.to_be_bytes());
    buf[12..16].copy_from_slice(&burst_last.to_be_bytes());
    buf[16..24].copy_from_slice(&seq.to_be_bytes());
    buf[24..32].copy_from_slice(&tx_ns.to_be_bytes());
}

fn decode_udp_header(buf: &[u8]) -> Option<(u32, u32, u32, u64, u64)> {
    if buf.len() < UDP_HEADER_LEN || buf[0..4] != UDP_MAGIC {
        return None;
    }
    let flow_id = u32::from_be_bytes(buf[4..8].try_into().ok()?);
    let burst_id = u32::from_be_bytes(buf[8..12].try_into().ok()?);
    let burst_last = u32::from_be_bytes(buf[12..16].try_into().ok()?);
    let seq = u64::from_be_bytes(buf[16..24].try_into().ok()?);
    let tx_ns = u64::from_be_bytes(buf[24..32].try_into().ok()?);
    Some((flow_id, burst_id, burst_last, seq, tx_ns))
}

fn wait_barrier(path: Option<&str>) -> Result<(), String> {
    let Some(path) = path else {
        return Ok(());
    };
    let deadline = Instant::now() + Duration::from_secs(60);
    while !Path::new(path).exists() {
        if Instant::now() > deadline {
            return Err(format!("start barrier timed out: {path}"));
        }
        thread::sleep(Duration::from_millis(2));
    }
    Ok(())
}

fn sleep_until(target: Instant) {
    loop {
        let now = Instant::now();
        if now >= target {
            return;
        }
        let rem = target.duration_since(now);
        if rem > Duration::from_millis(2) {
            thread::sleep(rem - Duration::from_millis(1));
        } else {
            thread::yield_now();
        }
    }
}

fn percentile(sorted: &[u64], num: usize, den: usize) -> u64 {
    if sorted.is_empty() {
        return 0;
    }
    let idx = (sorted.len().saturating_sub(1) * num) / den;
    sorted[idx]
}

fn set_udp_buf(sock: &UdpSocket, opt: i32, size: i32) {
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        // SAFETY: valid socket fd and stack-allocated c_int option value.
        unsafe {
            libc::setsockopt(
                sock.as_raw_fd(),
                libc::SOL_SOCKET,
                opt,
                (&size as *const i32).cast(),
                std::mem::size_of::<i32>() as libc::socklen_t,
            );
        }
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = (sock, opt, size);
    }
}

fn read_tcp_info(stream: &TcpStream) -> Option<TcpInfoSnapshot> {
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        let mut info: libc::tcp_info = unsafe { std::mem::zeroed() };
        let mut len = std::mem::size_of::<libc::tcp_info>() as libc::socklen_t;
        // SAFETY: valid TCP socket fd and properly sized zero-initialized tcp_info.
        let rc = unsafe {
            libc::getsockopt(
                stream.as_raw_fd(),
                libc::IPPROTO_TCP,
                libc::TCP_INFO,
                (&mut info as *mut libc::tcp_info).cast(),
                &mut len,
            )
        };
        if rc == 0 {
            Some(TcpInfoSnapshot {
                total_retrans: info.tcpi_total_retrans,
                reordering: info.tcpi_reordering,
                rtt_us: info.tcpi_rtt,
                rttvar_us: info.tcpi_rttvar,
                lost: info.tcpi_lost,
            })
        } else {
            None
        }
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = stream;
        None
    }
}

fn run_udp_server(bind: &str, stop_file: &str, output: &str) -> Result<(), String> {
    let sock = UdpSocket::bind(bind).map_err(|e| format!("udp bind {bind}: {e}"))?;
    #[cfg(target_os = "linux")]
    set_udp_buf(&sock, libc::SO_RCVBUF, 8 * 1024 * 1024);
    sock.set_read_timeout(Some(Duration::from_millis(50)))
        .map_err(|e| e.to_string())?;
    let started = Instant::now();
    let mut first_rx: Option<Instant> = None;
    let mut last_rx: Option<Instant> = None;
    let mut stop_seen_at: Option<Instant> = None;
    let mut trackers: BTreeMap<u32, ReorderTracker> = BTreeMap::new();
    let mut buf = vec![0u8; 65536];
    loop {
        match sock.recv(&mut buf) {
            Ok(n) => {
                let now = Instant::now();
                if let Some((flow_id, burst_id, _last, seq, _tx_ns)) = decode_udp_header(&buf[..n])
                {
                    first_rx.get_or_insert(now);
                    last_rx = Some(now);
                    trackers
                        .entry(flow_id)
                        .or_default()
                        .observe(seq, burst_id, n as u64);
                }
            }
            Err(e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut =>
            {
                if Path::new(stop_file).exists() {
                    let at = *stop_seen_at.get_or_insert_with(Instant::now);
                    if at.elapsed() >= Duration::from_millis(250) {
                        break;
                    }
                }
            }
            Err(e) => return Err(format!("udp recv: {e}")),
        }
    }
    let elapsed_ms = started.elapsed().as_millis() as u64;
    let active_secs = match (first_rx, last_rx) {
        (Some(a), Some(b)) if b > a => b.duration_since(a).as_secs_f64(),
        _ => 0.0,
    };
    let active_ms = (active_secs * 1000.0) as u64;
    let mut total_pkts = 0u64;
    let mut total_bytes = 0u64;
    let mut total_ooo = 0u64;
    let mut max_extent = 0u64;
    let mut flows = Vec::with_capacity(trackers.len());
    for (flow_id, t) in trackers {
        total_pkts += t.received_packets;
        total_bytes += t.received_bytes;
        total_ooo += t.out_of_order_packets;
        max_extent = max_extent.max(t.max_reorder_extent);
        let ooo_rate = if t.received_packets > 0 {
            t.out_of_order_packets as f64 / t.received_packets as f64
        } else {
            0.0
        };
        let goodput_bps = if active_secs > 0.0 {
            (t.received_bytes as f64 * 8.0) / active_secs
        } else {
            0.0
        };
        flows.push(UdpServerFlowReport {
            flow_id,
            received_packets: t.received_packets,
            received_bytes: t.received_bytes,
            highest_seq: t.highest_seq.unwrap_or(0),
            out_of_order_packets: t.out_of_order_packets,
            out_of_order_rate: ooo_rate,
            max_reorder_extent: t.max_reorder_extent,
            duplicate_packets: t.duplicate_packets,
            bursts_seen: t.bursts_seen,
            goodput_bps,
        });
    }
    let report = UdpServerReport {
        elapsed_ms,
        active_ms,
        received_packets: total_pkts,
        received_bytes: total_bytes,
        out_of_order_packets: total_ooo,
        out_of_order_rate: if total_pkts > 0 {
            total_ooo as f64 / total_pkts as f64
        } else {
            0.0
        },
        max_reorder_extent: max_extent,
        goodput_bps: if active_secs > 0.0 {
            (total_bytes as f64 * 8.0) / active_secs
        } else {
            0.0
        },
        flows,
    };
    let file = File::create(output).map_err(|e| format!("create {output}: {e}"))?;
    write_canonical(&report, file).map_err(|e| e.to_string())
}

fn run_udp_client(job_path: &str, output: &str) -> Result<(), String> {
    let job: UdpClientJob =
        serde_json::from_reader(File::open(job_path).map_err(|e| format!("open {job_path}: {e}"))?)
            .map_err(|e| format!("parse {job_path}: {e}"))?;
    wait_barrier(job.start_barrier.as_deref())?;
    let started = Instant::now();
    let deadline = started + Duration::from_millis(job.duration_ms);
    let mut handles = Vec::with_capacity(job.flows.len());
    for spec in job.flows {
        let bind_ip = job.bind_ip.clone();
        handles.push(thread::spawn(
            move || -> Result<UdpClientFlowReport, String> {
                if spec.payload_bytes < UDP_HEADER_LEN || spec.payload_bytes > 1420 {
                    return Err(format!("invalid payload_bytes {}", spec.payload_bytes));
                }
                let sock = UdpSocket::bind(format!("{bind_ip}:0")).map_err(|e| e.to_string())?;
                #[cfg(target_os = "linux")]
                set_udp_buf(&sock, libc::SO_SNDBUF, 4 * 1024 * 1024);
                let dst: SocketAddr = spec.dst.parse().map_err(|e| format!("{}: {e}", spec.dst))?;
                sock.connect(dst).map_err(|e| e.to_string())?;
                let burst_pkts = (spec.burst_bytes / spec.payload_bytes).max(1);
                let pkt_interval_ns = if spec.burst_rate_bps > 0 {
                    ((spec.payload_bytes as u128 * 8 * 1_000_000_000) / spec.burst_rate_bps as u128)
                        as u64
                } else {
                    0
                };
                let mut buf = vec![0u8; spec.payload_bytes];
                let flow_start = Instant::now();
                let mut seq = 0u64;
                let mut burst_id = 0u32;
                let mut sent_bytes = 0u64;
                while Instant::now() < deadline {
                    let mut next_pkt = Instant::now();
                    for i in 0..burst_pkts {
                        if Instant::now() >= deadline {
                            break;
                        }
                        if pkt_interval_ns > 0 && i > 0 {
                            next_pkt += Duration::from_nanos(pkt_interval_ns);
                            sleep_until(next_pkt);
                        }
                        let tx_ns = flow_start.elapsed().as_nanos() as u64;
                        let last = u32::from(i + 1 == burst_pkts);
                        encode_udp_header(&mut buf, spec.flow_id, burst_id, last, seq, tx_ns);
                        if sock.send(&buf).is_ok() {
                            seq += 1;
                            sent_bytes += spec.payload_bytes as u64;
                        }
                    }
                    burst_id = burst_id.wrapping_add(1);
                    if spec.gap_us > 0 {
                        let wake = Instant::now() + Duration::from_micros(spec.gap_us);
                        if wake >= deadline {
                            break;
                        }
                        sleep_until(wake);
                    }
                }
                let elapsed = flow_start.elapsed();
                let secs = elapsed.as_secs_f64();
                Ok(UdpClientFlowReport {
                    flow_id: spec.flow_id,
                    dst_host: spec.dst_host,
                    sent_packets: seq,
                    sent_bytes,
                    bursts_sent: burst_id as u64,
                    elapsed_ms: elapsed.as_millis() as u64,
                    sent_bps: if secs > 0.0 {
                        (sent_bytes as f64 * 8.0) / secs
                    } else {
                        0.0
                    },
                })
            },
        ));
    }
    let mut flows = Vec::with_capacity(handles.len());
    for h in handles {
        flows.push(h.join().map_err(|_| "udp client thread panicked")??);
    }
    flows.sort_by_key(|f| f.flow_id);
    let report = UdpClientReport {
        elapsed_ms: started.elapsed().as_millis() as u64,
        flows,
    };
    let file = File::create(output).map_err(|e| format!("create {output}: {e}"))?;
    write_canonical(&report, file).map_err(|e| e.to_string())
}

#[cfg(target_os = "linux")]
const IPPROTO_MPTCP: libc::c_int = 262;

#[cfg(target_os = "linux")]
fn sockaddr_v4(addr: SocketAddr) -> Result<libc::sockaddr_in, String> {
    let SocketAddr::V4(v4) = addr else {
        return Err(format!("expected IPv4 address: {addr}"));
    };
    Ok(libc::sockaddr_in {
        sin_family: libc::AF_INET as libc::sa_family_t,
        sin_port: v4.port().to_be(),
        sin_addr: libc::in_addr {
            s_addr: u32::from_ne_bytes(v4.ip().octets()),
        },
        sin_zero: [0; 8],
    })
}

fn bind_tcp_listener(bind: &str, mptcp: bool) -> Result<TcpListener, String> {
    if !mptcp {
        return TcpListener::bind(bind).map_err(|e| format!("tcp bind {bind}: {e}"));
    }
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::FromRawFd;
        let addr: SocketAddr = bind.parse().map_err(|e| format!("parse {bind}: {e}"))?;
        let sin = sockaddr_v4(addr)?;
        // SAFETY: creating, configuring, binding, and listening on a valid AF_INET/MPTCP fd.
        let fd = unsafe {
            let fd = libc::socket(libc::AF_INET, libc::SOCK_STREAM, IPPROTO_MPTCP);
            if fd < 0 {
                return Err(format!("mptcp socket: {}", std::io::Error::last_os_error()));
            }
            let one: libc::c_int = 1;
            libc::setsockopt(
                fd,
                libc::SOL_SOCKET,
                libc::SO_REUSEADDR,
                (&one as *const libc::c_int).cast(),
                std::mem::size_of::<libc::c_int>() as libc::socklen_t,
            );
            if libc::bind(
                fd,
                (&sin as *const libc::sockaddr_in).cast(),
                std::mem::size_of::<libc::sockaddr_in>() as libc::socklen_t,
            ) < 0
            {
                let err = std::io::Error::last_os_error();
                libc::close(fd);
                return Err(format!("mptcp bind {bind}: {err}"));
            }
            if libc::listen(fd, 128) < 0 {
                let err = std::io::Error::last_os_error();
                libc::close(fd);
                return Err(format!("mptcp listen {bind}: {err}"));
            }
            fd
        };
        // SAFETY: fd is an owned, bound, listening stream socket.
        Ok(unsafe { TcpListener::from_raw_fd(fd) })
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = bind;
        Err("mptcp is only supported on Linux".into())
    }
}

fn connect_tcp_stream(dst: SocketAddr, mptcp: bool) -> Result<TcpStream, String> {
    if !mptcp {
        return TcpStream::connect_timeout(&dst, Duration::from_secs(10))
            .map_err(|e| e.to_string());
    }
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::FromRawFd;
        let sin = sockaddr_v4(dst)?;
        // SAFETY: creating and connecting a valid AF_INET/MPTCP socket fd.
        let fd = unsafe {
            let fd = libc::socket(libc::AF_INET, libc::SOCK_STREAM, IPPROTO_MPTCP);
            if fd < 0 {
                return Err(format!("mptcp socket: {}", std::io::Error::last_os_error()));
            }
            let tv = libc::timeval {
                tv_sec: 10,
                tv_usec: 0,
            };
            libc::setsockopt(
                fd,
                libc::SOL_SOCKET,
                libc::SO_SNDTIMEO,
                (&tv as *const libc::timeval).cast(),
                std::mem::size_of::<libc::timeval>() as libc::socklen_t,
            );
            if libc::connect(
                fd,
                (&sin as *const libc::sockaddr_in).cast(),
                std::mem::size_of::<libc::sockaddr_in>() as libc::socklen_t,
            ) < 0
            {
                let err = std::io::Error::last_os_error();
                libc::close(fd);
                return Err(format!("mptcp connect {dst}: {err}"));
            }
            fd
        };
        // SAFETY: fd is an owned, connected stream socket.
        Ok(unsafe { TcpStream::from_raw_fd(fd) })
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = dst;
        Err("mptcp is only supported on Linux".into())
    }
}

fn read_exact_stoppable(stream: &mut TcpStream, buf: &mut [u8], stop_flag: &AtomicBool) -> bool {
    let mut off = 0usize;
    while off < buf.len() {
        if stop_flag.load(Ordering::Relaxed) {
            return false;
        }
        match stream.read(&mut buf[off..]) {
            Ok(0) => return false,
            Ok(n) => off += n,
            Err(e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut
                    || e.kind() == std::io::ErrorKind::Interrupted =>
            {
                if stop_flag.load(Ordering::Relaxed) {
                    return false;
                }
            }
            Err(_) => return false,
        }
    }
    true
}

fn run_tcp_server(bind: &str, stop_file: &str, output: &str, mptcp: bool) -> Result<(), String> {
    let listener = bind_tcp_listener(bind, mptcp)?;
    listener.set_nonblocking(true).map_err(|e| e.to_string())?;
    let results: Arc<Mutex<Vec<TcpServerFlowReport>>> = Arc::new(Mutex::new(Vec::new()));
    let stop_flag = Arc::new(AtomicBool::new(false));
    let mut workers = Vec::new();
    let mut shutdown_handles = Vec::new();
    let mut stop_seen_at: Option<Instant> = None;
    loop {
        match listener.accept() {
            Ok((mut stream, _)) => {
                if let Ok(clone) = stream.try_clone() {
                    shutdown_handles.push(clone);
                }
                let results = Arc::clone(&results);
                let stop_flag = Arc::clone(&stop_flag);
                workers.push(thread::spawn(move || {
                    let _ = stream.set_nonblocking(false);
                    let _ = stream.set_read_timeout(Some(Duration::from_millis(250)));
                    let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
                    let mut hdr = [0u8; TCP_HEADER_LEN];
                    if !read_exact_stoppable(&mut stream, &mut hdr, &stop_flag)
                        || hdr[0..4] != TCP_MAGIC
                    {
                        return;
                    }
                    let flow_id = u32::from_be_bytes(hdr[4..8].try_into().unwrap());
                    let chunk_bytes = u32::from_be_bytes(hdr[8..12].try_into().unwrap()) as usize;
                    let flags = u32::from_be_bytes(hdr[12..16].try_into().unwrap());
                    let started = Instant::now();
                    let mut buf = vec![0u8; 65536];
                    let mut received = 0u64;
                    let mut acked_chunks = 0u64;
                    if (flags & TCP_FLAG_ACK_CHUNK) != 0 && chunk_bytes > 0 {
                        let _ = stream.set_nodelay(true);
                        loop {
                            if stop_flag.load(Ordering::Relaxed) {
                                break;
                            }
                            let mut rem = chunk_bytes;
                            let mut clean_eof = false;
                            while rem > 0 {
                                if stop_flag.load(Ordering::Relaxed) {
                                    clean_eof = true;
                                    break;
                                }
                                let want = rem.min(buf.len());
                                match stream.read(&mut buf[..want]) {
                                    Ok(0) => {
                                        clean_eof = true;
                                        break;
                                    }
                                    Ok(n) => {
                                        received += n as u64;
                                        rem -= n;
                                    }
                                    Err(e)
                                        if e.kind() == std::io::ErrorKind::WouldBlock
                                            || e.kind() == std::io::ErrorKind::TimedOut
                                            || e.kind() == std::io::ErrorKind::Interrupted =>
                                    {
                                        if stop_flag.load(Ordering::Relaxed) {
                                            clean_eof = true;
                                            break;
                                        }
                                    }
                                    Err(_) => {
                                        clean_eof = true;
                                        break;
                                    }
                                }
                            }
                            if clean_eof {
                                break;
                            }
                            acked_chunks += 1;
                            if stream.write_all(&[1u8]).is_err() {
                                break;
                            }
                        }
                    } else {
                        loop {
                            if stop_flag.load(Ordering::Relaxed) {
                                break;
                            }
                            match stream.read(&mut buf) {
                                Ok(0) => break,
                                Ok(n) => received += n as u64,
                                Err(e)
                                    if e.kind() == std::io::ErrorKind::WouldBlock
                                        || e.kind() == std::io::ErrorKind::TimedOut
                                        || e.kind() == std::io::ErrorKind::Interrupted =>
                                {
                                    if stop_flag.load(Ordering::Relaxed) {
                                        break;
                                    }
                                }
                                Err(_) => break,
                            }
                        }
                    }
                    let elapsed = started.elapsed();
                    let secs = elapsed.as_secs_f64();
                    let chunks_received = if (flags & TCP_FLAG_ACK_CHUNK) != 0 {
                        acked_chunks
                    } else if chunk_bytes > 0 {
                        received / chunk_bytes as u64
                    } else {
                        0
                    };
                    results.lock().unwrap().push(TcpServerFlowReport {
                        flow_id,
                        received_bytes: received,
                        chunks_received,
                        elapsed_ms: elapsed.as_millis() as u64,
                        goodput_bps: if secs > 0.0 {
                            (received as f64 * 8.0) / secs
                        } else {
                            0.0
                        },
                    });
                }));
            }
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                if Path::new(stop_file).exists() {
                    let at = *stop_seen_at.get_or_insert_with(Instant::now);
                    if at.elapsed() >= Duration::from_millis(200) {
                        stop_flag.store(true, Ordering::Relaxed);
                        break;
                    }
                }
                thread::sleep(Duration::from_millis(10));
            }
            Err(e) => return Err(format!("tcp accept: {e}")),
        }
    }
    stop_flag.store(true, Ordering::Relaxed);
    for s in &shutdown_handles {
        let _ = s.shutdown(std::net::Shutdown::Both);
    }
    for w in workers {
        let _ = w.join();
    }
    let mut flows = results.lock().unwrap().clone();
    flows.sort_by_key(|f| f.flow_id);
    let received_bytes: u64 = flows.iter().map(|f| f.received_bytes).sum();
    let goodput_bps: f64 = flows.iter().map(|f| f.goodput_bps).sum();
    let report = TcpServerReport {
        received_bytes,
        goodput_bps,
        flows,
    };
    let file = File::create(output).map_err(|e| format!("create {output}: {e}"))?;
    write_canonical(&report, file).map_err(|e| e.to_string())
}

fn write_until_deadline(
    stream: &mut TcpStream,
    data: &[u8],
    deadline: Instant,
    started: Instant,
    interval_bytes: &mut Vec<u64>,
) -> Result<(u64, bool), String> {
    let mut off = 0usize;
    while off < data.len() {
        if Instant::now() >= deadline {
            return Ok((off as u64, false));
        }
        match stream.write(&data[off..]) {
            Ok(0) => return Ok((off as u64, false)),
            Ok(n) => {
                off += n;
                let sec = started.elapsed().as_secs() as usize;
                if interval_bytes.len() <= sec {
                    interval_bytes.resize(sec + 1, 0);
                }
                interval_bytes[sec] += n as u64;
            }
            Err(e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut
                    || e.kind() == std::io::ErrorKind::Interrupted =>
            {
                continue;
            }
            Err(e)
                if e.kind() == std::io::ErrorKind::BrokenPipe
                    || e.kind() == std::io::ErrorKind::ConnectionReset
                    || e.kind() == std::io::ErrorKind::ConnectionAborted =>
            {
                return Ok((off as u64, false));
            }
            Err(e) => return Err(e.to_string()),
        }
    }
    Ok((off as u64, true))
}

fn read_ack_until_deadline(stream: &mut TcpStream, deadline: Instant) -> Result<bool, String> {
    let mut ack = [0u8; 1];
    loop {
        if Instant::now() >= deadline {
            return Ok(false);
        }
        match stream.read(&mut ack) {
            Ok(1) => return Ok(true),
            Ok(0) => return Ok(false),
            Ok(_) => unreachable!(),
            Err(e)
                if e.kind() == std::io::ErrorKind::WouldBlock
                    || e.kind() == std::io::ErrorKind::TimedOut
                    || e.kind() == std::io::ErrorKind::Interrupted =>
            {
                continue;
            }
            Err(e)
                if e.kind() == std::io::ErrorKind::BrokenPipe
                    || e.kind() == std::io::ErrorKind::ConnectionReset
                    || e.kind() == std::io::ErrorKind::ConnectionAborted =>
            {
                return Ok(false);
            }
            Err(e) => return Err(e.to_string()),
        }
    }
}

fn run_tcp_client(job_path: &str, output: &str) -> Result<(), String> {
    let job: TcpClientJob =
        serde_json::from_reader(File::open(job_path).map_err(|e| format!("open {job_path}: {e}"))?)
            .map_err(|e| format!("parse {job_path}: {e}"))?;
    wait_barrier(job.start_barrier.as_deref())?;
    let started = Instant::now();
    let deadline = started + Duration::from_millis(job.duration_ms);
    let mut handles = Vec::with_capacity(job.flows.len());
    let use_mptcp = job.mptcp;
    for spec in job.flows {
        let _bind_ip = job.bind_ip.clone();
        handles.push(thread::spawn(
            move || -> Result<TcpClientFlowReport, String> {
                if spec.chunk_bytes < 16 {
                    return Err(format!("chunk_bytes too small: {}", spec.chunk_bytes));
                }
                let flow_deadline = if spec.active_ms > 0 {
                    (started
                        + Duration::from_millis(spec.start_delay_ms.saturating_add(spec.active_ms)))
                    .min(deadline)
                } else {
                    deadline
                };
                if spec.start_delay_ms > 0 {
                    sleep_until(started + Duration::from_millis(spec.start_delay_ms));
                }
                if Instant::now() >= flow_deadline {
                    return Ok(TcpClientFlowReport {
                        flow_id: spec.flow_id,
                        dst_host: spec.dst_host,
                        role: spec.role,
                        sent_bytes: 0,
                        chunks_sent: 0,
                        elapsed_ms: 0,
                        sent_bps: 0.0,
                        chunk_p50_us: 0,
                        chunk_p95_us: 0,
                        chunk_p99_us: 0,
                        sample_latencies_us: Vec::new(),
                        interval_bytes: Vec::new(),
                        tcp_info: None,
                    });
                }
                let dst: SocketAddr = spec.dst.parse().map_err(|e| format!("{}: {e}", spec.dst))?;
                let mode = spec.mode.as_deref().unwrap_or("bulk");
                let payload = vec![0x5au8; spec.chunk_bytes];
                let flow_start = Instant::now();
                let mut sent_bytes = 0u64;
                let mut chunks_sent = 0u64;
                let mut chunk_latencies_us = Vec::new();
                let mut interval_bytes = Vec::new();
                let mut tcp_info = None;

                match mode {
                    "rpc" => {
                        let mut agg = TcpInfoSnapshot::default();
                        let mut info_seen = false;
                        let mut hdr = [0u8; TCP_HEADER_LEN];
                        hdr[0..4].copy_from_slice(&TCP_MAGIC);
                        hdr[4..8].copy_from_slice(&spec.flow_id.to_be_bytes());
                        hdr[8..12].copy_from_slice(&(spec.chunk_bytes as u32).to_be_bytes());
                        hdr[12..16].copy_from_slice(&TCP_FLAG_ACK_CHUNK.to_be_bytes());
                        while Instant::now() < flow_deadline {
                            if spec.rounds > 0 && chunks_sent >= spec.rounds {
                                break;
                            }
                            let t0 = Instant::now();
                            let Ok(mut stream) = connect_tcp_stream(dst, use_mptcp) else {
                                if Instant::now() >= flow_deadline {
                                    break;
                                }
                                thread::sleep(Duration::from_millis(5));
                                continue;
                            };
                            let _ = stream.set_nodelay(true);
                            let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
                            let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
                            let (_, ok_hdr) = write_until_deadline(
                                &mut stream,
                                &hdr,
                                flow_deadline,
                                started,
                                &mut interval_bytes,
                            )?;
                            if !ok_hdr {
                                break;
                            }
                            let (written, ok_body) = write_until_deadline(
                                &mut stream,
                                &payload,
                                flow_deadline,
                                started,
                                &mut interval_bytes,
                            )?;
                            sent_bytes += written;
                            if !ok_body {
                                break;
                            }
                            if !read_ack_until_deadline(&mut stream, flow_deadline)? {
                                break;
                            }
                            chunk_latencies_us.push(t0.elapsed().as_micros() as u64);
                            chunks_sent += 1;
                            if let Some(ti) = read_tcp_info(&stream) {
                                agg.total_retrans =
                                    agg.total_retrans.saturating_add(ti.total_retrans);
                                agg.reordering = agg.reordering.max(ti.reordering);
                                agg.rtt_us = ti.rtt_us;
                                agg.rttvar_us = ti.rttvar_us;
                                agg.lost = agg.lost.saturating_add(ti.lost);
                                info_seen = true;
                            }
                            let _ = stream.shutdown(std::net::Shutdown::Write);
                            if spec.think_us > 0 {
                                let wake = Instant::now() + Duration::from_micros(spec.think_us);
                                if wake >= flow_deadline {
                                    break;
                                }
                                sleep_until(wake);
                            }
                        }
                        if info_seen {
                            tcp_info = Some(agg);
                        }
                    }
                    "fixed" => {
                        let mut stream = connect_tcp_stream(dst, use_mptcp)?;
                        stream.set_nodelay(true).map_err(|e| e.to_string())?;
                        stream
                            .set_write_timeout(Some(Duration::from_millis(500)))
                            .map_err(|e| e.to_string())?;
                        stream
                            .set_read_timeout(Some(Duration::from_millis(500)))
                            .map_err(|e| e.to_string())?;
                        let mut hdr = [0u8; TCP_HEADER_LEN];
                        hdr[0..4].copy_from_slice(&TCP_MAGIC);
                        hdr[4..8].copy_from_slice(&spec.flow_id.to_be_bytes());
                        hdr[8..12].copy_from_slice(&(spec.chunk_bytes as u32).to_be_bytes());
                        hdr[12..16].copy_from_slice(&TCP_FLAG_ACK_CHUNK.to_be_bytes());
                        stream.write_all(&hdr).map_err(|e| e.to_string())?;
                        let target_rounds = if spec.rounds > 0 { spec.rounds } else { 1 };
                        while chunks_sent < target_rounds && Instant::now() < flow_deadline {
                            let t0 = Instant::now();
                            let (written, ok_body) = write_until_deadline(
                                &mut stream,
                                &payload,
                                flow_deadline,
                                started,
                                &mut interval_bytes,
                            )?;
                            sent_bytes += written;
                            if !ok_body {
                                break;
                            }
                            if !read_ack_until_deadline(&mut stream, flow_deadline)? {
                                break;
                            }
                            chunk_latencies_us.push(t0.elapsed().as_micros() as u64);
                            chunks_sent += 1;
                            if spec.think_us > 0 {
                                let wake = Instant::now() + Duration::from_micros(spec.think_us);
                                if wake >= flow_deadline {
                                    break;
                                }
                                sleep_until(wake);
                            }
                        }
                        tcp_info = read_tcp_info(&stream);
                        let _ = stream.shutdown(std::net::Shutdown::Write);
                    }
                    _ => {
                        let mut stream = connect_tcp_stream(dst, use_mptcp)?;
                        stream.set_nodelay(true).map_err(|e| e.to_string())?;
                        stream
                            .set_write_timeout(Some(Duration::from_millis(500)))
                            .map_err(|e| e.to_string())?;
                        let mut hdr = [0u8; TCP_HEADER_LEN];
                        hdr[0..4].copy_from_slice(&TCP_MAGIC);
                        hdr[4..8].copy_from_slice(&spec.flow_id.to_be_bytes());
                        hdr[8..12].copy_from_slice(&(spec.chunk_bytes as u32).to_be_bytes());
                        stream.write_all(&hdr).map_err(|e| e.to_string())?;

                        while Instant::now() < flow_deadline {
                            let t0 = Instant::now();
                            let (written, completed) = write_until_deadline(
                                &mut stream,
                                &payload,
                                flow_deadline,
                                started,
                                &mut interval_bytes,
                            )?;
                            sent_bytes += written;
                            if !completed {
                                break;
                            }
                            chunk_latencies_us.push(t0.elapsed().as_micros() as u64);
                            chunks_sent += 1;
                            if spec.think_us > 0 {
                                let wake = Instant::now() + Duration::from_micros(spec.think_us);
                                if wake >= flow_deadline {
                                    break;
                                }
                                sleep_until(wake);
                            }
                        }
                        tcp_info = read_tcp_info(&stream);
                        let _ = stream.shutdown(std::net::Shutdown::Write);
                    }
                }

                let elapsed = flow_start.elapsed();
                let secs = elapsed.as_secs_f64();
                chunk_latencies_us.sort_unstable();
                let sample_latencies_us = if mode == "rpc" || mode == "fixed" {
                    chunk_latencies_us.iter().copied().take(2000).collect()
                } else {
                    Vec::new()
                };
                Ok(TcpClientFlowReport {
                    flow_id: spec.flow_id,
                    dst_host: spec.dst_host,
                    role: spec.role,
                    sent_bytes,
                    chunks_sent,
                    elapsed_ms: elapsed.as_millis() as u64,
                    sent_bps: if secs > 0.0 {
                        (sent_bytes as f64 * 8.0) / secs
                    } else {
                        0.0
                    },
                    chunk_p50_us: percentile(&chunk_latencies_us, 50, 100),
                    chunk_p95_us: percentile(&chunk_latencies_us, 95, 100),
                    chunk_p99_us: percentile(&chunk_latencies_us, 99, 100),
                    sample_latencies_us,
                    interval_bytes,
                    tcp_info,
                })
            },
        ));
    }
    let mut flows = Vec::with_capacity(handles.len());
    for h in handles {
        flows.push(h.join().map_err(|_| "tcp client thread panicked")??);
    }
    flows.sort_by_key(|f| f.flow_id);
    let report = TcpClientReport {
        elapsed_ms: started.elapsed().as_millis() as u64,
        flows,
    };
    let file = File::create(output).map_err(|e| format!("create {output}: {e}"))?;
    write_canonical(&report, file).map_err(|e| e.to_string())
}

fn main() {
    let args: Vec<_> = std::env::args().collect();
    let result = match args.get(1).map(String::as_str) {
        Some("udp-server") if args.len() == 5 => run_udp_server(&args[2], &args[3], &args[4]),
        Some("udp-client") if args.len() == 4 => run_udp_client(&args[2], &args[3]),
        Some("tcp-server") if args.len() == 5 => {
            run_tcp_server(&args[2], &args[3], &args[4], false)
        }
        Some("mptcp-server") if args.len() == 5 => {
            run_tcp_server(&args[2], &args[3], &args[4], true)
        }
        Some("tcp-client") if args.len() == 4 => run_tcp_client(&args[2], &args[3]),
        _ => Err(
            "usage: spraypoint-flowlet-bench <udp-server BIND STOP OUT | udp-client JOB OUT | tcp-server BIND STOP OUT | mptcp-server BIND STOP OUT | tcp-client JOB OUT>"
                .into(),
        ),
    };
    if let Err(e) = result {
        eprintln!("{e}");
        std::process::exit(2);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn udp_header_roundtrip_and_rejection() {
        let mut buf = [0u8; UDP_HEADER_LEN];
        encode_udp_header(&mut buf, 7, 42, 1, 9999, 123456789);
        assert_eq!(decode_udp_header(&buf), Some((7, 42, 1, 9999, 123456789)));
        assert_eq!(decode_udp_header(&buf[..16]), None);
        buf[0] = b'X';
        assert_eq!(decode_udp_header(&buf), None);
    }

    #[test]
    fn reorder_tracker_counts_out_of_order_extents_and_duplicates() {
        let mut t = ReorderTracker::default();
        // In order: 0, 1, 2
        for s in [0, 1, 2] {
            t.observe(s, 0, 100);
        }
        assert_eq!(t.out_of_order_packets, 0);
        assert_eq!(t.max_reorder_extent, 0);
        // Drop 3, receive 5, then 4 (ooo extent 1), then 3 (ooo extent 2), then dup 5
        t.observe(5, 1, 100);
        t.observe(4, 1, 100);
        t.observe(3, 1, 100);
        t.observe(5, 1, 100);
        assert_eq!(t.received_packets, 7);
        assert_eq!(t.received_bytes, 700);
        assert_eq!(t.highest_seq, Some(5));
        assert_eq!(t.out_of_order_packets, 2);
        assert_eq!(t.max_reorder_extent, 2);
        assert_eq!(t.duplicate_packets, 1);
        assert_eq!(t.bursts_seen, 2);
    }

    #[test]
    fn percentile_is_monotone_and_handles_empty() {
        assert_eq!(percentile(&[], 95, 100), 0);
        let xs: Vec<u64> = (1..=100).collect();
        assert!(percentile(&xs, 50, 100) <= percentile(&xs, 95, 100));
        assert!(percentile(&xs, 95, 100) <= percentile(&xs, 99, 100));
    }

    #[test]
    fn tcp_client_job_defaults_mptcp_false_and_parses_true() {
        let base: TcpClientJob = serde_json::from_str(
            r#"{"bind_ip":"10.0.0.1","start_barrier":null,"duration_ms":1000,"flows":[]}"#,
        )
        .unwrap();
        assert!(!base.mptcp);
        let enabled: TcpClientJob = serde_json::from_str(
            r#"{"bind_ip":"10.0.0.1","start_barrier":null,"duration_ms":1000,"mptcp":true,"flows":[]}"#,
        )
        .unwrap();
        assert!(enabled.mptcp);
    }

    #[test]
    fn tcp_rpc_and_fixed_modes_record_wire_acked_fcts() {
        let dir = std::env::temp_dir().join(format!(
            "spraypoint-flowlet-bench-test-{}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let probe = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = probe.local_addr().unwrap();
        drop(probe);

        let stop = dir.join("stop");
        let srv_out = dir.join("srv.json");
        let bind = addr.to_string();
        let stop_s = stop.to_string_lossy().to_string();
        let srv_out_s = srv_out.to_string_lossy().to_string();
        let srv = thread::spawn(move || run_tcp_server(&bind, &stop_s, &srv_out_s, false));
        thread::sleep(Duration::from_millis(50));

        let job = dir.join("job.json");
        let cli_out = dir.join("cli.json");
        std::fs::write(
            &job,
            serde_json::json!({
                "bind_ip": "127.0.0.1",
                "start_barrier": null,
                "duration_ms": 5000,
                "flows": [
                    {
                        "flow_id": 1,
                        "dst": addr.to_string(),
                        "dst_host": 1,
                        "chunk_bytes": 4096,
                        "think_us": 0,
                        "mode": "rpc",
                        "rounds": 4,
                        "role": "mouse"
                    },
                    {
                        "flow_id": 2,
                        "dst": addr.to_string(),
                        "dst_host": 1,
                        "chunk_bytes": 8192,
                        "think_us": 0,
                        "mode": "fixed",
                        "rounds": 3,
                        "role": "ring"
                    }
                ]
            })
            .to_string(),
        )
        .unwrap();
        run_tcp_client(job.to_str().unwrap(), cli_out.to_str().unwrap()).unwrap();
        File::create(&stop).unwrap();
        srv.join().unwrap().unwrap();

        let cli: serde_json::Value =
            serde_json::from_reader(File::open(&cli_out).unwrap()).unwrap();
        let flows = cli["flows"].as_array().unwrap();
        assert_eq!(flows.len(), 2);
        assert_eq!(flows[0]["role"], "mouse");
        assert_eq!(flows[0]["chunks_sent"], 4);
        assert_eq!(flows[0]["sample_latencies_us"].as_array().unwrap().len(), 4);
        assert_eq!(flows[1]["role"], "ring");
        assert_eq!(flows[1]["chunks_sent"], 3);
        assert_eq!(flows[1]["sample_latencies_us"].as_array().unwrap().len(), 3);
        let _ = std::fs::remove_dir_all(&dir);
    }
}

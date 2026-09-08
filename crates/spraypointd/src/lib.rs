use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use spraypoint_linux::*;
use std::path::Path;
pub mod learned;

pub fn read_json<T: serde::de::DeserializeOwned>(path: impl AsRef<Path>) -> Result<T> {
    serde_json::from_reader(std::fs::File::open(path).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())
}
pub fn write_json<T: Serialize>(path: impl AsRef<Path>, value: &T) -> Result<()> {
    write_canonical(
        value,
        std::fs::File::create(path).map_err(|e| e.to_string())?,
    )
    .map_err(|e| e.to_string())
}

fn default_adaptive_poll_ms() -> u64 {
    100
}
fn default_adaptive_ewma_alpha() -> f64 {
    0.6
}
fn default_adaptive_deadband_ln() -> f64 {
    0.20
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AdaptiveConfig {
    pub link_rate_mbps: u64,
    #[serde(default = "default_adaptive_poll_ms")]
    pub poll_ms: u64,
    #[serde(default = "default_adaptive_ewma_alpha")]
    pub ewma_alpha: f64,
    #[serde(default = "default_adaptive_deadband_ln")]
    pub deadband_ln: f64,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct AdaptiveStatus {
    pub active: bool,
    pub current_decay: u8,
    pub min_decay_seen: u8,
    pub max_decay_seen: u8,
    pub updates: u64,
    pub samples: u64,
    pub last_hotspot: f64,
    pub last_diffuse: f64,
    pub last_peak_tx_util: f64,
    pub last_other_rx_load: f64,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub input_file: String,
    pub bindings: BackendBindings,
    pub socket: String,
    pub state_file: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub holo: Option<learned::SourceConfig>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub adaptive: Option<AdaptiveConfig>,
}

/// Legacy Linux bindings remain untagged; VPP bindings include `api_socket`.
#[derive(Clone, Debug, Serialize)]
#[serde(untagged)]
pub enum BackendBindings {
    Linux(Bindings),
    Vpp(spraypoint_vpp::Bindings),
}
impl<'de> Deserialize<'de> for BackendBindings {
    fn deserialize<D: serde::Deserializer<'de>>(
        deserializer: D,
    ) -> std::result::Result<Self, D::Error> {
        // Serde's untagged-content deserializer cannot decode integer map keys
        // from JSON strings. Select explicitly, then use JSON's key decoder.
        let value = serde_json::Value::deserialize(deserializer)?;
        if value.get("api_socket").is_some() {
            serde_json::from_value(value)
                .map(Self::Vpp)
                .map_err(serde::de::Error::custom)
        } else {
            serde_json::from_value(value)
                .map(Self::Linux)
                .map_err(serde::de::Error::custom)
        }
    }
}
impl BackendBindings {
    pub fn router(&self) -> Id {
        match self {
            Self::Linux(b) => b.router,
            Self::Vpp(b) => b.router,
        }
    }
    pub fn linux(self) -> Result<Bindings> {
        match self {
            Self::Linux(b) => Ok(b),
            _ => Err("expected Linux bindings".into()),
        }
    }
    fn validate(&self, input: &RoutingInput) -> Result<()> {
        match self {
            Self::Linux(b) => b.validate(input),
            Self::Vpp(_) => input
                .topology
                .validate(&input.hosts)
                .map_err(|e| e.to_string()),
        }
    }
}

#[cfg(target_os = "linux")]
enum Backend {
    Linux(LinuxBackend),
    #[cfg(feature = "vpp")]
    Vpp(spraypoint_vpp::VppBackend<spraypoint_vpp::NativeApi>),
}
#[cfg(target_os = "linux")]
impl Backend {
    fn from_catalog(bindings: BackendBindings, catalog: ForwardingCatalog) -> Result<Self> {
        match bindings {
            BackendBindings::Linux(b) => LinuxBackend::from_catalog(b, catalog).map(Self::Linux),
            #[cfg(feature = "vpp")]
            BackendBindings::Vpp(b) => {
                let api = spraypoint_vpp::NativeApi::new(&b.api_socket)?;
                spraypoint_vpp::VppBackend::from_catalog(api, b, catalog).map(Self::Vpp)
            }
            #[cfg(not(feature = "vpp"))]
            BackendBindings::Vpp(_) => Err("build spraypointd with the vpp feature".into()),
        }
    }
    fn extend_catalog(&mut self, catalog: &ForwardingCatalog) -> Result<()> {
        match self {
            Self::Linux(b) => b.extend_catalog(catalog),
            #[cfg(feature = "vpp")]
            Self::Vpp(b) => b.extend_catalog(catalog),
        }
    }
    fn new(bindings: BackendBindings, input: RoutingInput) -> Result<Self> {
        match bindings {
            BackendBindings::Linux(b) => LinuxBackend::new(b, input).map(Self::Linux),
            #[cfg(feature = "vpp")]
            BackendBindings::Vpp(b) => {
                let api = spraypoint_vpp::NativeApi::new(&b.api_socket)?;
                spraypoint_vpp::VppBackend::new(api, b, input).map(Self::Vpp)
            }
            #[cfg(not(feature = "vpp"))]
            BackendBindings::Vpp(_) => Err("build spraypointd with the vpp feature".into()),
        }
    }
    fn writes(&self) -> u64 {
        match self {
            Self::Linux(b) => b.writes(),
            #[cfg(feature = "vpp")]
            Self::Vpp(b) => b.writes(),
        }
    }
    fn read(&self) -> Result<ForwardingState> {
        match self {
            Self::Linux(b) => b.read(),
            #[cfg(feature = "vpp")]
            Self::Vpp(b) => b.read(),
        }
    }
    fn preflight(&self, s: &ForwardingState) -> Result<()> {
        match self {
            Self::Linux(b) => b.preflight(s),
            #[cfg(feature = "vpp")]
            Self::Vpp(b) => b.preflight(s),
        }
    }
    fn reconcile(&mut self, s: &ForwardingState) -> Result<u64> {
        match self {
            Self::Linux(b) => b.reconcile(s),
            #[cfg(feature = "vpp")]
            Self::Vpp(b) => b.reconcile(s),
        }
    }
    fn guards_match(&self, s: &ForwardingState) -> Result<bool> {
        match self {
            Self::Linux(b) => b.guards_match(s),
            #[cfg(feature = "vpp")]
            Self::Vpp(b) => b.guards_match(s),
        }
    }
    fn interface_counters(&self) -> Result<std::collections::BTreeMap<Id, InterfaceByteCounters>> {
        match self {
            Self::Linux(b) => b.interface_counters(),
            #[cfg(feature = "vpp")]
            Self::Vpp(_) => Err("adaptive interface counters require Linux backend".into()),
        }
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(tag = "command", rename_all = "snake_case", deny_unknown_fields)]
pub enum Request {
    Apply { input: RoutingInput },
    Reconcile,
    ResetAdaptive,
    Status,
    Dump,
}
#[derive(Debug, Default, Serialize, Deserialize)]
pub struct Reply {
    pub ok: bool,
    pub error: Option<String>,
    pub writes: u64,
    pub accepted_input_digest: Option<String>,
    pub desired_digest: Option<String>,
    pub observed_digest: Option<String>,
    pub converged: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub state: Option<ForwardingState>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub learning: Option<learned::Status>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub adaptive: Option<AdaptiveStatus>,
}

#[cfg(target_os = "linux")]
pub mod daemon {
    use super::*;
    use std::{
        collections::BTreeMap,
        io::{BufRead, BufReader, Write},
        os::{
            fd::AsRawFd,
            unix::{
                fs::{FileTypeExt, PermissionsExt},
                net::{UnixListener, UnixStream},
            },
        },
        time::{Duration, Instant},
    };
    const MAX_REQUEST: usize = 64 * 1024 * 1024;

    struct AdaptiveRuntime {
        cfg: Option<AdaptiveConfig>,
        bounds: Option<(u8, u8, u8, u8, bool, bool)>,
        fabric_ports: Vec<Id>,
        host_ports: Vec<Id>,
        fib_cache: BTreeMap<u8, ForwardingState>,
        prev_sample: Option<(Instant, BTreeMap<Id, InterfaceByteCounters>)>,
        ewma_host_rx: f64,
        ewma_fabric: Vec<(f64, f64)>,
        status: AdaptiveStatus,
        next_tick: Instant,
    }
    impl AdaptiveRuntime {
        fn new(cfg: Option<AdaptiveConfig>) -> Self {
            Self {
                cfg,
                bounds: None,
                fabric_ports: vec![],
                host_ports: vec![],
                fib_cache: BTreeMap::new(),
                prev_sample: None,
                ewma_host_rx: 0.0,
                ewma_fabric: vec![],
                status: AdaptiveStatus::default(),
                next_tick: Instant::now(),
            }
        }
        fn poll_interval(&self) -> Duration {
            Duration::from_millis(
                self.cfg
                    .as_ref()
                    .map_or(100, |c| c.poll_ms.clamp(20, 10_000)),
            )
        }
        fn is_active(&self) -> bool {
            self.cfg.is_some() && self.bounds.is_some()
        }
        fn configure_for_input(
            &mut self,
            input: &RoutingInput,
            router: Id,
            base_desired: &ForwardingState,
        ) {
            self.fib_cache.clear();
            self.prev_sample = None;
            self.ewma_host_rx = 0.0;
            if let Some((
                max_weight,
                min_decay,
                base_decay,
                max_decay,
                prune_subquantum,
                capacity_weighted,
            )) = input
                .strategy
                .spray_config()
                .and_then(|(_, w)| w.adaptive_bounds())
            {
                let g = input.topology.graph();
                self.fabric_ports = g
                    .adj
                    .get(&router)
                    .map(|adj| adj.iter().map(|h| h.interface).collect())
                    .unwrap_or_default();
                self.host_ports = base_desired
                    .routers
                    .get(&router)
                    .map(|f| {
                        f.ingress
                            .iter()
                            .filter(|(_, &c)| c == Context::Spray)
                            .map(|(&id, _)| id)
                            .collect()
                    })
                    .unwrap_or_default();
                self.ewma_fabric = vec![(0.0, 0.0); self.fabric_ports.len()];
                self.fib_cache.insert(base_decay, base_desired.clone());
                self.bounds = Some((
                    max_weight,
                    min_decay,
                    base_decay,
                    max_decay,
                    prune_subquantum,
                    capacity_weighted,
                ));
                self.status = AdaptiveStatus {
                    active: self.cfg.is_some(),
                    current_decay: base_decay,
                    min_decay_seen: base_decay,
                    max_decay_seen: base_decay,
                    ..AdaptiveStatus::default()
                };
                self.next_tick = Instant::now() + self.poll_interval();
            } else {
                self.bounds = None;
                self.fabric_ports.clear();
                self.host_ports.clear();
                self.ewma_fabric.clear();
                self.status = AdaptiveStatus::default();
            }
        }
        fn reset(&mut self, desired: &mut ForwardingState, backend: &mut Backend) -> Result<()> {
            if let Some((_, _, base_decay, _, _, _)) = self.bounds {
                if let Some(base_state) = self.fib_cache.get(&base_decay).cloned() {
                    if *desired != base_state {
                        backend.reconcile(&base_state)?;
                        *desired = base_state;
                    }
                }
                self.prev_sample = None;
                self.ewma_host_rx = 0.0;
                self.ewma_fabric.fill((0.0, 0.0));
                self.status = AdaptiveStatus {
                    active: self.cfg.is_some(),
                    current_decay: base_decay,
                    min_decay_seen: base_decay,
                    max_decay_seen: base_decay,
                    ..AdaptiveStatus::default()
                };
                self.next_tick = Instant::now() + self.poll_interval();
            }
            Ok(())
        }
        fn tick(
            &mut self,
            accepted: &RoutingInput,
            router: Id,
            desired: &mut ForwardingState,
            backend: &mut Backend,
        ) -> Result<()> {
            let (
                Some(cfg),
                Some((
                    max_weight,
                    min_decay,
                    base_decay,
                    max_decay,
                    prune_subquantum,
                    capacity_weighted,
                )),
            ) = (self.cfg.clone(), self.bounds)
            else {
                return Ok(());
            };
            let counters = backend.interface_counters()?;
            let now = Instant::now();
            let Some((prev_at, prev_counters)) = self.prev_sample.as_ref() else {
                self.prev_sample = Some((now, counters));
                return Ok(());
            };
            let dt = now.duration_since(*prev_at).as_secs_f64();
            if dt < 0.02 {
                return Ok(());
            }
            let cap_bps = (cfg.link_rate_mbps.max(1) as f64) * 1e6;
            let alpha = cfg.ewma_alpha.clamp(0.05, 1.0);
            let host_rx_delta: u64 = self
                .host_ports
                .iter()
                .map(|id| {
                    counters
                        .get(id)
                        .zip(prev_counters.get(id))
                        .map_or(0, |(a, b)| a.rx_bytes.saturating_sub(b.rx_bytes))
                })
                .sum();
            let inst_host_rx = ((host_rx_delta as f64) * 8.0) / (dt * cap_bps);
            self.ewma_host_rx = alpha * inst_host_rx + (1.0 - alpha) * self.ewma_host_rx;

            for (k, &iface) in self.fabric_ports.iter().enumerate() {
                let (tx_delta, rx_delta) = counters
                    .get(&iface)
                    .zip(prev_counters.get(&iface))
                    .map_or((0, 0), |(a, b)| {
                        (
                            a.tx_bytes.saturating_sub(b.tx_bytes),
                            a.rx_bytes.saturating_sub(b.rx_bytes),
                        )
                    });
                let inst_tx = (((tx_delta as f64) * 8.0) / (dt * cap_bps)).clamp(0.0, 1.0);
                let inst_rx = (((rx_delta as f64) * 8.0) / (dt * cap_bps)).clamp(0.0, 1.0);
                self.ewma_fabric[k].0 = alpha * inst_tx + (1.0 - alpha) * self.ewma_fabric[k].0;
                self.ewma_fabric[k].1 = alpha * inst_rx + (1.0 - alpha) * self.ewma_fabric[k].1;
            }
            self.prev_sample = Some((now, counters));
            self.status.samples += 1;

            let obs = evaluate_adaptive_decay(
                min_decay,
                base_decay,
                max_decay,
                self.ewma_host_rx,
                &self.ewma_fabric,
            );
            let round3 = |x: f64| (x * 1000.0).round() / 1000.0;
            self.status.last_hotspot = round3(obs.hotspot);
            self.status.last_diffuse = round3(obs.diffuse);
            self.status.last_peak_tx_util = round3(obs.peak_tx_util);
            self.status.last_other_rx_load = round3(obs.other_rx_load);

            let next_decay =
                next_decay_with_deadband(self.status.current_decay, &obs, cfg.deadband_ln);
            if next_decay != self.status.current_decay {
                if let std::collections::btree_map::Entry::Vacant(e) =
                    self.fib_cache.entry(next_decay)
                {
                    let mut alt = accepted.clone();
                    let next_weights = if capacity_weighted {
                        SprayWeights::CapacityHopDecay {
                            max_weight,
                            decay: next_decay,
                            prune_subquantum,
                        }
                    } else {
                        SprayWeights::NormalizedHopDecay {
                            max_weight,
                            decay: next_decay,
                            prune_subquantum,
                        }
                    };
                    alt.strategy = alt.strategy.with_spray_weights(next_weights);
                    let state =
                        local_state(&mut alt.calculate().map_err(|e| e.to_string())?, router);
                    backend.preflight(&state)?;
                    e.insert(state);
                }
                let next_state = self.fib_cache[&next_decay].clone();
                backend.reconcile(&next_state)?;
                *desired = next_state;
                self.status.current_decay = next_decay;
                self.status.min_decay_seen = self.status.min_decay_seen.min(next_decay);
                self.status.max_decay_seen = self.status.max_decay_seen.max(next_decay);
                self.status.updates += 1;
            }
            Ok(())
        }
        fn status_snapshot(&self) -> Option<AdaptiveStatus> {
            self.bounds.map(|_| self.status.clone())
        }
    }

    fn write_atomic<T: Serialize>(path: &str, input: &T, durable: bool) -> Result<()> {
        let path = Path::new(path);
        let parent = path.parent().ok_or("state file needs parent directory")?;
        std::fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        let temp = path.with_extension("new");
        let mut f = std::fs::OpenOptions::new()
            .create(true)
            .truncate(true)
            .write(true)
            .open(&temp)
            .map_err(|e| e.to_string())?;
        f.set_permissions(std::fs::Permissions::from_mode(0o600))
            .map_err(|e| e.to_string())?;
        write_canonical(input, &mut f).map_err(|e| e.to_string())?;
        f.flush().map_err(|e| e.to_string())?;
        if durable {
            f.sync_all().map_err(|e| e.to_string())?;
        }
        std::fs::rename(temp, path).map_err(|e| e.to_string())?;
        if durable {
            std::fs::File::open(parent)
                .and_then(|d| d.sync_all())
                .map_err(|e| e.to_string())?;
        }
        Ok(())
    }
    pub(crate) fn persist<T: Serialize>(path: &str, input: &T) -> Result<()> {
        write_atomic(path, input, true)
    }
    pub(crate) fn write_diagnostic<T: Serialize>(path: &str, input: &T) -> Result<()> {
        write_atomic(path, input, false)
    }
    pub(crate) fn receive(stream: &UnixStream) -> Result<Request> {
        receive_with_timeout(stream, Duration::from_secs(60))
    }
    pub(crate) fn receive_with_timeout(stream: &UnixStream, timeout: Duration) -> Result<Request> {
        stream
            .set_read_timeout(Some(timeout))
            .map_err(|e| e.to_string())?;
        let mut line = vec![];
        use std::io::Read;
        BufReader::new(stream)
            .take(MAX_REQUEST as u64 + 1)
            .read_until(b'\n', &mut line)
            .map_err(|e| e.to_string())?;
        if line.len() > MAX_REQUEST || line.last() != Some(&b'\n') {
            return Err("oversized or unterminated request".into());
        }
        serde_json::from_slice(&line).map_err(|e| e.to_string())
    }
    pub fn run(config: Config) -> Result<()> {
        if config.holo.is_some() {
            return learned::run(config);
        }
        let mut design: RoutingInput = read_json(&config.input_file)?;
        design.normalize();
        config.bindings.validate(&design)?;
        let path = Path::new(&config.socket);
        std::fs::create_dir_all(path.parent().ok_or("socket needs parent directory")?)
            .map_err(|e| e.to_string())?;
        if let Ok(meta) = std::fs::symlink_metadata(path) {
            if !meta.file_type().is_socket() || UnixStream::connect(path).is_ok() {
                return Err("control socket path already in use".into());
            }
            std::fs::remove_file(path).map_err(|e| e.to_string())?;
        }
        let listener = UnixListener::bind(path).map_err(|e| e.to_string())?;
        std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))
            .map_err(|e| e.to_string())?;
        let mut accepted: RoutingInput = if Path::new(&config.state_file).exists() {
            read_json(&config.state_file)?
        } else {
            design.clone()
        };
        accepted.normalize();
        if !design.same_wiring(&accepted) {
            return Err("persisted topology does not match configured wiring".into());
        }
        let router = config.bindings.router();
        let mut desired = local_state(&mut accepted.calculate()?, router);
        let mut backend = Backend::new(config.bindings, design.clone())?;
        backend.preflight(&desired)?;
        persist(&config.state_file, &accepted)?;
        backend.reconcile(&desired)?;
        listener.set_nonblocking(true).map_err(|e| e.to_string())?;
        let mut adaptive = AdaptiveRuntime::new(config.adaptive);
        adaptive.configure_for_input(&accepted, router, &desired);
        let mut last_error = None;
        loop {
            if adaptive.is_active() && Instant::now() >= adaptive.next_tick {
                adaptive.next_tick = Instant::now() + adaptive.poll_interval();
                if let Err(e) = adaptive.tick(&accepted, router, &mut desired, &mut backend) {
                    eprintln!("adaptive tick failed: {e}");
                    last_error = Some(e);
                }
            }
            let timeout_ms: libc::c_int = if adaptive.is_active() {
                adaptive
                    .next_tick
                    .saturating_duration_since(Instant::now())
                    .as_millis()
                    .min(1000) as libc::c_int
            } else {
                -1
            };
            let mut pfd = libc::pollfd {
                fd: listener.as_raw_fd(),
                events: libc::POLLIN,
                revents: 0,
            };
            // SAFETY: valid listening socket fd and stack-allocated single pollfd.
            let rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
            if rc < 0 {
                let err = std::io::Error::last_os_error();
                if err.kind() == std::io::ErrorKind::Interrupted {
                    continue;
                }
                return Err(err.to_string());
            }
            loop {
                let stream = match listener.accept() {
                    Ok((s, _)) => s,
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => break,
                    Err(e) => return Err(e.to_string()),
                };
                stream.set_nonblocking(false).map_err(|e| e.to_string())?;
                stream
                    .set_write_timeout(Some(Duration::from_secs(60)))
                    .map_err(|e| e.to_string())?;
                let before = backend.writes();
                let mut dump = false;
                let action = (|| -> Result<()> {
                    match receive(&stream)? {
                        Request::Apply { mut input } => {
                            input.normalize();
                            if !design.same_wiring(&input) {
                                return Err(
                                    "v1 updates may not change wiring, hosts, or bindings".into()
                                );
                            }
                            let next = local_state(&mut input.calculate()?, router);
                            backend.preflight(&next)?;
                            persist(&config.state_file, &input)?;
                            accepted = input;
                            desired = next;
                            backend.reconcile(&desired)?;
                            adaptive.configure_for_input(&accepted, router, &desired);
                            last_error = None;
                        }
                        Request::Reconcile => {
                            backend.reconcile(&desired)?;
                            last_error = None;
                        }
                        Request::ResetAdaptive => {
                            adaptive.reset(&mut desired, &mut backend)?;
                            last_error = None;
                        }
                        Request::Status => {}
                        Request::Dump => {
                            dump = true;
                        }
                    }
                    Ok(())
                })();
                if let Err(e) = action {
                    eprintln!("request rejected/failed: {e}");
                    last_error = Some(e);
                }
                let observed = backend.read();
                let mut reply = Reply {
                    error: last_error.clone(),
                    writes: backend.writes() - before,
                    accepted_input_digest: Some(
                        digest("spraypoint-input-v1", &accepted).map_err(|e| e.to_string())?,
                    ),
                    desired_digest: Some(
                        digest("spraypoint-fib-v1", &desired).map_err(|e| e.to_string())?,
                    ),
                    adaptive: adaptive.status_snapshot(),
                    ..Reply::default()
                };
                match observed {
                    Ok(state) => {
                        reply.observed_digest =
                            Some(digest("spraypoint-fib-v1", &state).map_err(|e| e.to_string())?);
                        reply.converged =
                            state == desired && backend.guards_match(&desired).unwrap_or(false);
                        if dump {
                            reply.state = Some(state);
                        }
                    }
                    Err(e) => {
                        reply.error = Some(e);
                    }
                }
                reply.ok = reply.error.is_none() && reply.converged;
                if let Err(e) = write_canonical(&reply, &stream) {
                    eprintln!("control response: {e}");
                }
            }
        }
    }
    pub fn call(socket: &str, request: &Request) -> Result<Reply> {
        let stream = UnixStream::connect(socket).map_err(|e| e.to_string())?;
        stream
            .set_read_timeout(Some(Duration::from_secs(300)))
            .map_err(|e| e.to_string())?;
        write_canonical(request, &stream).map_err(|e| e.to_string())?;
        let mut line = String::new();
        BufReader::new(stream)
            .read_line(&mut line)
            .map_err(|e| e.to_string())?;
        serde_json::from_str(&line).map_err(|e| e.to_string())
    }
}

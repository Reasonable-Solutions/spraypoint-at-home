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
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(tag = "command", rename_all = "snake_case", deny_unknown_fields)]
pub enum Request {
    Apply { input: RoutingInput },
    Reconcile,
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
}

#[cfg(target_os = "linux")]
pub mod daemon {
    use super::*;
    use std::{
        io::{BufRead, BufReader, Write},
        os::unix::{
            fs::{FileTypeExt, PermissionsExt},
            net::{UnixListener, UnixStream},
        },
        time::Duration,
    };
    const MAX_REQUEST: usize = 64 * 1024 * 1024;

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
        let mut last_error = None;
        for stream in listener.incoming() {
            let stream = stream.map_err(|e| e.to_string())?;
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
                        last_error = None;
                    }
                    Request::Reconcile => {
                        backend.reconcile(&desired)?;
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
        Ok(())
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

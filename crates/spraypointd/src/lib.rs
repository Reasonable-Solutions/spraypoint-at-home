use serde::{Deserialize, Serialize};
use spraypoint_core::*;
use spraypoint_linux::*;
use std::path::Path;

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
    pub input_file: String,
    pub bindings: Bindings,
    pub socket: String,
    pub state_file: String,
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

    fn persist(path: &str, input: &RoutingInput) -> Result<()> {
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
        f.flush()
            .and_then(|_| f.sync_all())
            .map_err(|e| e.to_string())?;
        std::fs::rename(temp, path).map_err(|e| e.to_string())?;
        std::fs::File::open(parent)
            .and_then(|d| d.sync_all())
            .map_err(|e| e.to_string())
    }
    fn receive(stream: &UnixStream) -> Result<Request> {
        stream
            .set_read_timeout(Some(Duration::from_secs(60)))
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
        let router = config.bindings.router;
        let mut desired = local_state(&mut accepted.calculate()?, router);
        let mut backend = LinuxBackend::new(config.bindings, design.clone())?;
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

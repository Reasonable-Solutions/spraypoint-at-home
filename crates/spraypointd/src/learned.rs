//! Live controller. Clocks and transport never enter routing semantics.
use super::*;
use spraypoint_topology::{host_id, CanonicalGraph, Snapshot};
use std::collections::BTreeMap;

fn poll_default() -> u64 {
    250
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SourceConfig {
    pub endpoint: String,
    pub local: holo_topology::Config,
    pub seed: u64,
    pub strategy: Strategy,
    /// Physical binding -> control-interface name; Linux defaults to its names.
    #[serde(default)]
    pub interfaces: BTreeMap<Id, String>,
    #[serde(default = "poll_default")]
    pub poll_ms: u64,
}
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Status {
    pub provider_error: Option<String>,
    pub source_digest: Option<String>,
    pub isis: Option<holo_topology::Observations>,
    pub canonical_graph_digest: Option<String>,
    pub graph: Option<CanonicalGraph>,
    pub routing_generation: u64,
    pub dataplane_generation: u64,
    pub calculation_us: u64,
    pub reconciliation_us: u64,
    pub poll_ms: u64,
    pub strategy: Option<Strategy>,
    pub seed: u64,
    /// Process-relative monotonic observation times, not protocol timestamps.
    pub process_id: u32,
    pub sample_ms: u64,
    pub adjacency_changed_ms: Option<u64>,
    pub lsdb_changed_ms: Option<u64>,
    pub graph_changed_ms: Option<u64>,
    pub calculation_complete_ms: Option<u64>,
    pub dataplane_complete_ms: Option<u64>,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Saved {
    version: u32,
    catalog: ForwardingCatalog,
}

/// Destructive lab fault injection, explicitly invoked by spraypoint-fixture.
/// The caller must pause the controller; no topology/oracle is read here.
#[cfg(target_os = "linux")]
pub fn delete_remote_for_test(config: Config) -> Result<Host> {
    if config.holo.is_none() || !config.input_file.is_empty() {
        return Err("learned drift requires Holo configuration".into());
    }
    let saved: Saved = read_json(&config.state_file)?;
    if saved.version != 1 {
        return Err("unsupported controller state".into());
    }
    let router = config.bindings.router();
    let mut backend = Backend::from_catalog(config.bindings, saved.catalog.clone())?;
    let before = backend.read()?;
    let host = *before
        .routers
        .get(&router)
        .ok_or("missing local FIB")?
        .spray
        .iter()
        .find(|(_, entry)| matches!(entry.action, Action::Group { .. }))
        .ok_or("drift needs a remote route")?
        .0;
    let operation = ForwardingOperation::DeleteEntry {
        router,
        context: Context::Spray,
        host,
    };
    match &mut backend {
        Backend::Linux(b) => b.apply(&operation)?,
        #[cfg(feature = "vpp")]
        Backend::Vpp(b) => b.apply(&operation)?,
    }
    if backend.read()? == before {
        return Err("drift did not change authoritative forwarding".into());
    }
    saved
        .catalog
        .hosts
        .into_iter()
        .find(|h| h.id == host)
        .ok_or("unknown deleted host".into())
}

pub struct Realization {
    pub catalog: ForwardingCatalog,
    names: BTreeMap<String, Id>,
}
impl Realization {
    pub fn new(bindings: &BackendBindings, source: &SourceConfig) -> Result<Self> {
        let router = bindings.router();
        if router != source.local.router {
            return Err("Holo/backend router identities differ".into());
        }
        if source.poll_ms == 0 || source.poll_ms > 60_000 {
            return Err("invalid polling interval".into());
        }
        if matches!(
            source.strategy.spraypoint_params(),
            Some((Params { levels: None, .. }, _))
        ) {
            return Err("learned mode requires explicit fixed SprayPoint levels".into());
        }
        let ports = if source.interfaces.is_empty() {
            match bindings {
                BackendBindings::Linux(b) => b
                    .interfaces
                    .iter()
                    .map(|(&id, b)| (id, b.name.clone()))
                    .collect(),
                _ => return Err("VPP requires control-interface mapping".into()),
            }
        } else {
            source.interfaces.clone()
        };
        let expected: Vec<_> = match bindings {
            BackendBindings::Linux(b) => b.interfaces.keys().copied().collect(),
            BackendBindings::Vpp(b) => b.interfaces.keys().copied().collect(),
        };
        if ports.keys().copied().collect::<Vec<_>>() != expected {
            return Err("control mapping must cover local bindings exactly".into());
        }
        let names: BTreeMap<_, _> = ports.iter().map(|(&id, n)| (n.clone(), id)).collect();
        if names.len() != ports.len()
            || names.len() != source.local.fabric.len() + source.local.hosts.len()
        {
            return Err("duplicate/incomplete control mapping".into());
        }
        let mut catalog = ForwardingCatalog {
            router,
            interfaces: vec![],
            hosts: vec![],
            nexthops: BTreeMap::new(),
        };
        for (&id, name) in &ports {
            let context = if let Some(address) = source.local.fabric.get(name) {
                let gateway = match bindings {
                    BackendBindings::Linux(b) => b.interfaces[&id].gateway,
                    BackendBindings::Vpp(b) => b.interfaces[&id].gateway,
                };
                if gateway != Some(address ^ 1) {
                    return Err("fabric /31 differs from backend gateway".into());
                }
                Context::Pointing
            } else if let Some(&prefix) = source.local.hosts.get(name) {
                catalog.hosts.push(Host {
                    id: host_id(prefix)?,
                    router,
                    interface: id,
                    prefix,
                    address: prefix.network + 1,
                });
                Context::Spray
            } else {
                return Err("unprovisioned control interface".into());
            };
            catalog.interfaces.push(Interface {
                id,
                router,
                context,
                up: true,
            });
        }
        catalog.hosts.sort_by_key(|h| h.id);
        catalog.validate()?;
        Ok(Self { catalog, names })
    }
    pub fn local_only(&self) -> ForwardingState {
        let mut f = RouterFib {
            ingress: self
                .catalog
                .interfaces
                .iter()
                .map(|i| (i.id, i.context))
                .collect(),
            ..RouterFib::default()
        };
        for h in self
            .catalog
            .hosts
            .iter()
            .filter(|h| h.router == self.catalog.router)
        {
            let e = Entry {
                prefix: h.prefix,
                action: Action::Deliver {
                    host: h.id,
                    interface: h.interface,
                },
            };
            f.spray.insert(h.id, e.clone());
            f.pointing.insert(h.id, e);
        }
        ForwardingState {
            routers: [(self.catalog.router, f.into())].into(),
        }
    }
    pub fn realize(
        &self,
        snapshot: &Snapshot,
        source: &SourceConfig,
    ) -> Result<(ForwardingState, ForwardingCatalog, RoutingInput)> {
        let input = snapshot
            .graph
            .routing_input(source.seed, source.strategy.clone())?;
        let router = self.catalog.router;
        let mapping: BTreeMap<_, _> = snapshot
            .interfaces
            .iter()
            .map(|(&id, name)| {
                self.names
                    .get(name)
                    .copied()
                    .map(|port| (id, port))
                    .ok_or_else(|| format!("unknown local endpoint {name}"))
            })
            .collect::<Result<_>>()?;
        let physical = |id: &Id| {
            mapping
                .get(id)
                .copied()
                .ok_or_else(|| format!("unresolved interface {id}"))
        };
        let mut catalog = self.catalog.clone();
        catalog.hosts = input.hosts.clone();
        catalog.nexthops.clear();
        for h in &mut catalog.hosts {
            if h.router == router {
                h.interface = physical(&h.interface)?;
            }
        }
        for h in input
            .topology
            .graph()
            .adj
            .get(&router)
            .ok_or("local graph absent")?
        {
            let mut hop = h.clone();
            hop.interface = physical(&hop.interface)?;
            catalog.nexthops.insert(hop.interface, hop);
        }
        catalog.validate()?;
        let mut calculated = input.calculate()?;
        let logical = calculated
            .routers
            .remove(&router)
            .ok_or("local FIB absent")?;
        let mut fib = (*logical).clone();
        fib.ingress = self
            .catalog
            .interfaces
            .iter()
            .map(|i| (i.id, i.context))
            .collect();
        for group in fib.groups.values_mut() {
            let mut hops = group.to_vec();
            for h in &mut hops {
                h.interface = physical(&h.interface)?;
            }
            hops.sort();
            *group = hops.into();
        }
        for e in fib.spray.values_mut().chain(fib.pointing.values_mut()) {
            if let Action::Deliver { interface, .. } = &mut e.action {
                *interface = physical(interface)?;
            }
        }
        Ok((
            ForwardingState {
                routers: [(router, fib.into())].into(),
            },
            catalog,
            input,
        ))
    }
}

#[cfg(target_os = "linux")]
pub fn run(config: Config) -> Result<()> {
    use holo_topology::{gnmi::Client, Provider};
    use spraypoint_topology::TopologyProvider;
    use std::{
        os::unix::{
            fs::{FileTypeExt, PermissionsExt},
            net::{UnixListener, UnixStream},
        },
        time::{Duration, Instant},
    };
    if !config.input_file.is_empty() {
        return Err("Holo mode forbids input_file / oracle injection".into());
    }
    let source = config.holo.as_ref().ok_or("missing Holo source")?;
    let mut realization = Realization::new(&config.bindings, source)?;
    if Path::new(&config.state_file).exists() {
        let saved: Saved = read_json(&config.state_file)?;
        if saved.version != 1 {
            return Err("unsupported controller state".into());
        }
        realization.catalog.extend(&saved.catalog)?;
    }
    let mut backend = Backend::from_catalog(config.bindings.clone(), realization.catalog.clone())?;
    let mut desired = realization.local_only();
    backend.reconcile(&desired)?; // Persisted topology is never used to forward.
    let path = Path::new(&config.socket);
    std::fs::create_dir_all(path.parent().ok_or("socket needs parent")?)
        .map_err(|e| e.to_string())?;
    if let Ok(meta) = std::fs::symlink_metadata(path) {
        if !meta.file_type().is_socket() || UnixStream::connect(path).is_ok() {
            return Err("control socket in use".into());
        }
        std::fs::remove_file(path).map_err(|e| e.to_string())?;
    }
    let listener = UnixListener::bind(path).map_err(|e| e.to_string())?;
    std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600))
        .map_err(|e| e.to_string())?;
    listener.set_nonblocking(true).map_err(|e| e.to_string())?;
    let mut status = Status {
        provider_error: Some("awaiting Holo snapshot".into()),
        poll_ms: source.poll_ms,
        strategy: Some(source.strategy.clone()),
        seed: source.seed,
        process_id: std::process::id(),
        ..Status::default()
    };
    let mut provider = None;
    let mut next_poll = Instant::now();
    let mut last_error = None;
    let mut accepted_digest = None;
    let mut accepted_interfaces = None;
    let mut last_raw_digest: Option<String> = None;
    let mut last_status_digest: Option<String> = None;
    let started = Instant::now();
    let elapsed = || started.elapsed().as_millis() as u64;
    loop {
        if Instant::now() >= next_poll {
            next_poll = Instant::now() + Duration::from_millis(source.poll_ms);
            let update =
                (|| -> Result<()> {
                    if provider.is_none() {
                        provider = Some(Provider {
                            client: Client::connect(&source.endpoint)?,
                            config: source.local.clone(),
                            last_raw: None,
                        });
                    }
                    let provider = provider.as_mut().unwrap();
                    let snapshot = provider.snapshot();
                    // Preserve diagnostics even when the decoder rejects the graph,
                    // without letting a diagnostic I/O error withdraw routes.
                    if let Some(raw) = &provider.last_raw {
                        let raw_digest = digest("holo-state-v1", raw).ok();
                        if raw_digest != last_raw_digest {
                            match daemon::write_diagnostic(
                                &format!("{}.holo.json", config.state_file),
                                raw,
                            ) {
                                Ok(()) => last_raw_digest = raw_digest,
                                Err(e) => eprintln!("diagnostic holo snapshot write: {e}"),
                            }
                        }
                        if let Ok(observed) = holo_topology::observations(raw, &source.local) {
                            if status.isis.as_ref().is_none_or(|old| {
                                old.adjacencies_digest != observed.adjacencies_digest
                            }) {
                                status.adjacency_changed_ms = Some(elapsed());
                            }
                            if status
                                .isis
                                .as_ref()
                                .is_none_or(|old| old.lsdb_digest != observed.lsdb_digest)
                            {
                                status.lsdb_changed_ms = Some(elapsed());
                            }
                            status.isis = Some(observed);
                        }
                    }
                    let snapshot = snapshot?;
                    status.source_digest = Some(snapshot.source_digest.clone());
                    let graph_digest = snapshot.graph.digest()?;
                    if status.canonical_graph_digest.as_ref() != Some(&graph_digest)
                        || accepted_interfaces.as_ref() != Some(&snapshot.interfaces)
                        || status.provider_error.is_some()
                    {
                        status.graph_changed_ms = Some(elapsed());
                        let start = Instant::now();
                        let (next, catalog, input) = realization.realize(&snapshot, source)?;
                        status.calculation_us = start.elapsed().as_micros() as u64;
                        status.calculation_complete_ms = Some(elapsed());
                        let mut metadata = realization.catalog.clone();
                        metadata.extend(&catalog)?;
                        // Validate before making metadata durable: an unsupported
                        // carrier/host must not poison every subsequent restart.
                        // Neither operation below writes the dataplane.
                        backend.extend_catalog(&metadata)?;
                        backend.preflight(&next)?;
                        // Identity metadata is durable before the first FIB write.
                        daemon::persist(
                            &config.state_file,
                            &Saved {
                                version: 1,
                                catalog: metadata.clone(),
                            },
                        )?;
                        realization.catalog = metadata;
                        desired = next;
                        status.routing_generation += 1;
                        status.graph = Some(snapshot.graph);
                        accepted_interfaces = Some(snapshot.interfaces);
                        status.canonical_graph_digest = Some(graph_digest);
                        accepted_digest =
                            Some(digest("spraypoint-input-v1", &input).map_err(|e| e.to_string())?);
                    }
                    status.provider_error = None;
                    Ok(())
                })();
            if let Err(error) = update {
                provider = None;
                if status.provider_error.as_ref() != Some(&error) {
                    eprintln!("Holo fail-closed: {error}");
                }
                status.provider_error = Some(error);
                let safe = realization.local_only();
                if desired != safe {
                    status.routing_generation += 1;
                    desired = safe;
                }
                status.graph = None;
                status.canonical_graph_digest = None;
                accepted_digest = None;
                accepted_interfaces = None;
            }
            let start = Instant::now();
            last_error = backend.reconcile(&desired).err();
            status.reconciliation_us = start.elapsed().as_micros() as u64;
            if last_error.is_none() {
                if status.dataplane_generation != status.routing_generation {
                    status.dataplane_complete_ms = Some(elapsed());
                }
                status.dataplane_generation = status.routing_generation;
            }
            status.sample_ms = elapsed();
            let mut key = status.clone();
            key.sample_ms = 0;
            key.reconciliation_us = 0;
            let status_digest = digest("spraypoint-status-v1", &key).ok();
            if status_digest != last_status_digest {
                match daemon::write_diagnostic(
                    &format!("{}.status.json", config.state_file),
                    &status,
                ) {
                    Ok(()) => last_status_digest = status_digest,
                    Err(e) => eprintln!("diagnostic status write: {e}"),
                }
            }
        }
        match listener.accept() {
            Ok((stream, _)) => {
                stream
                    .set_write_timeout(Some(Duration::from_secs(1)))
                    .map_err(|e| e.to_string())?;
                let mut request_error = None;
                let mut dump = false;
                let before = backend.writes();
                match daemon::receive_with_timeout(&stream, Duration::from_millis(50)) {
                    Ok(Request::Apply { .. }) => {
                        request_error = Some("Holo mode rejects injected topology".into())
                    }
                    Ok(Request::Reconcile) => {
                        last_error = backend.reconcile(&desired).err();
                    }
                    Ok(Request::ResetAdaptive) => {}
                    Ok(Request::Dump) => dump = true,
                    Ok(Request::Status) => {}
                    Err(e) => request_error = Some(e),
                }
                let actual = backend.read();
                let error = request_error
                    .or_else(|| last_error.clone())
                    .or_else(|| status.provider_error.clone())
                    .or_else(|| actual.as_ref().err().cloned());
                let converged = actual.as_ref().is_ok_and(|s| *s == desired)
                    && backend.guards_match(&desired).unwrap_or(false)
                    && status.provider_error.is_none();
                let reply = Reply {
                    ok: error.is_none() && converged,
                    error,
                    writes: backend.writes() - before,
                    accepted_input_digest: accepted_digest.clone(),
                    desired_digest: Some(
                        digest("spraypoint-fib-v1", &desired).map_err(|e| e.to_string())?,
                    ),
                    observed_digest: actual
                        .as_ref()
                        .ok()
                        .and_then(|s| digest("spraypoint-fib-v1", s).ok()),
                    converged,
                    state: if dump { actual.ok() } else { None },
                    learning: Some(status.clone()),
                    adaptive: None,
                };
                if let Err(e) = write_canonical(&reply, &stream) {
                    eprintln!("control response: {e}");
                }
            }
            Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {
                std::thread::sleep(Duration::from_millis(10))
            }
            Err(e) => return Err(e.to_string()),
        }
    }
}

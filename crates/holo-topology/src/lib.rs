//! Holo operational-state adapter. Routing decisions remain in spraypoint-core.
pub mod gnmi;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use spraypoint_core::{digest, Id, Prefix};
use spraypoint_topology::*;
use std::collections::{BTreeMap, BTreeSet};
use std::net::Ipv4Addr;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    pub router: Id,
    pub instance: String,
    /// Addresses are local provisioning; no remote router identity is supplied.
    pub fabric: BTreeMap<String, u32>,
    pub hosts: BTreeMap<String, Prefix>,
}
fn array<'a>(v: &'a Value, key: &str) -> Result<&'a [Value]> {
    match v.get(key) {
        None => Ok(&[]),
        Some(Value::Array(a)) => Ok(a),
        _ => Err(format!("{key}: expected array")),
    }
}
fn string<'a>(v: &'a Value, key: &str) -> Result<&'a str> {
    v.get(key)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("missing/string {key}"))
}
fn number(v: &Value, key: &str) -> Result<u64> {
    v.get(key)
        .and_then(Value::as_u64)
        .ok_or_else(|| format!("missing/integer {key}"))
}
fn ip(s: &str) -> Result<u32> {
    s.parse::<Ipv4Addr>()
        .map(u32::from)
        .map_err(|e| e.to_string())
}
fn neighbor(s: &str) -> Result<Id> {
    router_id(
        s.strip_suffix(".00")
            .ok_or("pseudonode/broadcast adjacency unsupported")?,
    )
}

/// Decode a complete JSON-IETF root returned by one Get. Missing mandatory
/// fields fail closed; absent optional YANG lists mean empty, not unknown.
pub fn decode(root: &Value, config: &Config) -> Result<Snapshot> {
    system_id(config.router)?;
    let protocols = root
        .pointer("/ietf-routing:routing/control-plane-protocols")
        .ok_or("routing state absent")?;
    let matches: Vec<_> = array(protocols, "control-plane-protocol")?
        .iter()
        .filter(|p| p["name"] == config.instance && p["type"] == "ietf-isis:isis")
        .collect();
    if matches.len() != 1 {
        return Err("expected exactly one configured IS-IS instance".into());
    }
    let isis = matches[0]
        .get("ietf-isis:isis")
        .ok_or("IS-IS state absent")?;
    let mut local_peers = BTreeMap::new();
    let mut interfaces = BTreeMap::new();
    let mut provisioned_seen = BTreeSet::new();
    for iface in array(&isis["interfaces"], "interface")? {
        let name = string(iface, "name")?;
        if !config.fabric.contains_key(name) {
            continue;
        }
        if !provisioned_seen.insert(name) {
            return Err("duplicate local interface state".into());
        }
        match string(iface, "holo-isis:state")? {
            "down" => continue,
            "up" => {}
            _ => return Err("unknown local interface state".into()),
        }
        for adj in array(&iface["adjacencies"], "adjacency")? {
            if adj["state"] != "up" {
                continue;
            }
            let peer = router_id(string(adj, "neighbor-sysid")?)?;
            let addresses = array(adj, "holo-isis:ipv4-addresses")?
                .iter()
                .map(|v| {
                    v.as_str()
                        .ok_or("invalid adjacency address".into())
                        .and_then(ip)
                })
                .collect::<Result<Vec<_>>>()?;
            if !addresses.contains(&(config.fabric[name] ^ 1)) {
                return Err(format!("{name}: adjacency has no on-link /31 peer address"));
            }
            if peer == config.router || local_peers.insert(peer, name.to_owned()).is_some() {
                return Err("parallel/local-loop adjacency unsupported".into());
            }
            interfaces.insert(fabric_interface(config.router, peer), name.to_owned());
        }
    }
    if provisioned_seen.len() != config.fabric.len() {
        return Err("provisioned fabric interface absent from Holo state".into());
    }
    let levels = array(&isis["database"], "levels")?;
    let level = levels
        .iter()
        .find(|l| l["level"] == 2)
        .ok_or("level-2 LSDB absent")?;
    let mut routers = BTreeSet::new();
    let mut fragments = BTreeSet::new();
    let mut directed = BTreeMap::new();
    let mut hosts = vec![];
    for lsp in array(level, "lsp")? {
        let id = string(lsp, "lsp-id")?;
        let (lan, fragment) = id.rsplit_once('-').ok_or("invalid LSP ID")?;
        let r = neighbor(lan)?;
        if fragment.len() != 2 {
            return Err("invalid LSP fragment".into());
        }
        let fragment = u8::from_str_radix(fragment, 16).map_err(|e| e.to_string())?;
        if !fragments.insert((r, fragment)) {
            return Err("duplicate LSP fragment".into());
        }
        if number(lsp, "remaining-lifetime")? == 0 || number(lsp, "sequence")? == 0 {
            continue;
        }
        if fragment == 0 {
            routers.insert(r);
        }
        for flag in array(&lsp["attributes"], "lsp-flags")? {
            if !matches!(
                flag.as_str(),
                Some("lsp-l1-system-flag" | "lsp-l2-system-flag")
            ) {
                return Err(format!("unsupported LSP flag: {flag}"));
            }
        }
        if lsp.get("mt-is-neighbor").is_some() || lsp.get("mt-extended-ipv4-reachability").is_some()
        {
            return Err("multi-topology unsupported".into());
        }
        if lsp.get("is-neighbor").is_some() {
            return Err("narrow metrics unsupported".into());
        }
        for n in array(&lsp["extended-is-neighbor"], "neighbor")? {
            let peer = neighbor(string(n, "neighbor-id")?)?;
            let instances = array(&n["instances"], "instance")?;
            if instances.len() != 1 {
                return Err("parallel or empty neighbor instances unsupported".into());
            }
            let metric = number(&instances[0], "metric")?;
            if metric != METRIC as u64 {
                return Err(format!(
                    "unequal/unsupported metric {metric} on {r}->{peer}"
                ));
            }
            if directed.insert((r, peer), METRIC).is_some() {
                return Err("parallel neighbor advertisements unsupported".into());
            }
        }
        for prefix in array(&lsp["extended-ipv4-reachability"], "prefixes")? {
            let network = ip(string(prefix, "ip-prefix")?)?;
            if network >> 24 != 10 {
                continue;
            } // transport /31s are not host networks
            let length = u8::try_from(number(prefix, "prefix-len")?).map_err(|e| e.to_string())?;
            let prefix_key = Prefix { network, length };
            host_id(prefix_key)?;
            if prefix["up-down"] != false
                || prefix["external-prefix-flag"] == true
                || prefix["readvertisement-flag"] == true
            {
                return Err("leaked/external host prefix unsupported".into());
            }
            hosts.push(Attachment {
                router: r,
                prefix: prefix_key,
            });
        }
    }
    if directed.keys().any(|(a, _)| !routers.contains(a))
        || hosts.iter().any(|h| !routers.contains(&h.router))
    {
        return Err("LSP fragment without live base fragment".into());
    }
    let mut graph = CanonicalGraph {
        routers,
        edges: vec![],
        hosts,
    };
    for &(a, b) in directed.keys() {
        if a >= b || !directed.contains_key(&(b, a)) {
            continue;
        }
        if (a == config.router && !local_peers.contains_key(&b))
            || (b == config.router && !local_peers.contains_key(&a))
        {
            continue;
        }
        graph.edges.push(Edge {
            a,
            b,
            metric: METRIC,
        });
    }
    // Stale advertisements outside the reachable component do not poison local
    // prefix ownership. Validate ownership only after trimming that component.
    let mut skeleton = graph.clone();
    skeleton.hosts.clear();
    let component = skeleton.component(config.router)?;
    graph
        .hosts
        .retain(|h| component.routers.contains(&h.router));
    graph.routers = component.routers;
    graph.edges = component.edges;
    graph.normalize()?;
    for (name, prefix) in &config.hosts {
        if !graph.hosts.contains(&Attachment {
            router: config.router,
            prefix: *prefix,
        }) {
            return Err(format!("local prefix not yet originated on {name}"));
        }
        interfaces.insert(host_interface(*prefix)?, name.clone());
    }
    if graph
        .hosts
        .iter()
        .any(|h| h.router == config.router && !config.hosts.values().any(|p| *p == h.prefix))
    {
        return Err("unexpected local host prefix".into());
    }
    interfaces.retain(|id, _| {
        config.hosts.values().any(|p| host_interface(*p) == Ok(*id))
            || graph.edges.iter().any(|e| {
                *id == fabric_interface(config.router, if e.a == config.router { e.b } else { e.a })
                    && (e.a == config.router || e.b == config.router)
            })
    });
    Ok(Snapshot {
        graph,
        interfaces,
        source_digest: digest("holo-state-v1", root).map_err(|e| e.to_string())?,
    })
}

pub struct Provider {
    pub client: gnmi::Client,
    pub config: Config,
    pub last_raw: Option<Value>,
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Observations {
    pub adjacencies: Value,
    /// State/identity only, excluding hold timers and counters.
    pub adjacencies_digest: String,
    /// Sorted LSDB identity/content, excluding lifetime aging and raw packet
    /// lifetime bytes. Sequence/checksum changes remain visible as LSP events.
    pub lsdb_digest: String,
}
pub fn observations(root: &Value, config: &Config) -> Result<Observations> {
    let protocols = root
        .pointer("/ietf-routing:routing/control-plane-protocols")
        .ok_or("routing state absent")?;
    let instance = array(protocols, "control-plane-protocol")?
        .iter()
        .find(|p| p["name"] == config.instance && p["type"] == "ietf-isis:isis")
        .ok_or("IS-IS instance absent")?;
    let isis = &instance["ietf-isis:isis"];
    let mut lsps = vec![];
    for level in array(&isis["database"], "levels")? {
        if level["level"] != 2 {
            continue;
        }
        for lsp in array(level, "lsp")? {
            let mut lsp = lsp.clone();
            let fields = lsp.as_object_mut().ok_or("invalid LSP object")?;
            for key in [
                "remaining-lifetime",
                "received-remaining-lifetime",
                "raw-data",
            ] {
                fields.remove(key);
            }
            lsps.push(lsp);
        }
    }
    lsps.sort_by(|a, b| a["lsp-id"].as_str().cmp(&b["lsp-id"].as_str()));
    let mut adjacencies = vec![];
    for interface in array(&isis["interfaces"], "interface")? {
        let mut neighbors = array(&interface["adjacencies"], "adjacency")?
            .iter()
            .map(|adj| {
                (
                    adj["neighbor-sysid"]
                        .as_str()
                        .unwrap_or_default()
                        .to_owned(),
                    adj["state"].as_str().unwrap_or_default().to_owned(),
                )
            })
            .collect::<Vec<_>>();
        neighbors.sort();
        adjacencies.push((
            interface["name"].as_str().unwrap_or_default().to_owned(),
            interface["holo-isis:state"]
                .as_str()
                .unwrap_or_default()
                .to_owned(),
            neighbors,
        ));
    }
    adjacencies.sort();
    Ok(Observations {
        adjacencies: isis["interfaces"].clone(),
        adjacencies_digest: digest("holo-adjacencies-v1", &adjacencies)
            .map_err(|e| e.to_string())?,
        lsdb_digest: digest("holo-lsdb-v1", &lsps).map_err(|e| e.to_string())?,
    })
}
impl TopologyProvider for Provider {
    fn snapshot(&mut self) -> Result<Snapshot> {
        self.last_raw = None;
        let raw = self.client.get()?;
        self.last_raw = Some(raw);
        decode(self.last_raw.as_ref().unwrap(), &self.config)
    }
}

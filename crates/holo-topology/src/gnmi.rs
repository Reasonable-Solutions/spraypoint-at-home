//! Minimal typed subset of the standard gNMI 0.8 wire schema (field numbers
//! checked against Holo v0.9.0 proto/gnmi.proto). Unknown protobuf fields are
//! deliberately ignored. No CLI-output parsing or external client executable.
use crate::Result;
use prost::Message;
use serde_json::Value;
use std::{collections::BTreeMap, time::Duration};
use tonic::{
    codegen::http::{uri::PathAndQuery, Uri},
    transport::Channel,
};

fn validate_endpoint(endpoint: &str) -> Result<()> {
    let uri: Uri = endpoint.parse::<Uri>().map_err(|e| e.to_string())?;
    if uri.scheme_str() != Some("http")
        || !matches!(uri.host(), Some("127.0.0.1" | "[::1]"))
        || uri.port_u16().is_none_or(|p| p == 0)
        || uri.authority().is_some_and(|a| a.as_str().contains('@'))
        || uri.path() != "/"
        || uri.query().is_some()
    {
        return Err("Holo endpoint must be loopback HTTP with an explicit port".into());
    }
    Ok(())
}

#[derive(Clone, PartialEq, Message)]
struct Empty {}
#[derive(Clone, PartialEq, Message)]
struct Path {
    #[prost(string, tag = "2")]
    origin: String,
    #[prost(message, repeated, tag = "3")]
    elem: Vec<Element>,
}
#[derive(Clone, PartialEq, Message)]
struct Element {
    #[prost(string, tag = "1")]
    name: String,
    #[prost(btree_map = "string, string", tag = "2")]
    key: BTreeMap<String, String>,
}
#[derive(Clone, PartialEq, Message)]
struct Typed {
    #[prost(bytes = "vec", optional, tag = "11")]
    json: Option<Vec<u8>>,
}
#[derive(Clone, PartialEq, Message)]
struct Update {
    #[prost(message, optional, tag = "1")]
    path: Option<Path>,
    #[prost(message, optional, tag = "3")]
    val: Option<Typed>,
}
#[derive(Clone, PartialEq, Message)]
struct Notification {
    #[prost(message, repeated, tag = "4")]
    update: Vec<Update>,
}
#[derive(Clone, PartialEq, Message)]
struct Get {
    #[prost(message, repeated, tag = "2")]
    path: Vec<Path>,
    #[prost(int32, tag = "3")]
    kind: i32,
    #[prost(int32, tag = "5")]
    encoding: i32,
}
#[derive(Clone, PartialEq, Message)]
struct Got {
    #[prost(message, repeated, tag = "1")]
    notification: Vec<Notification>,
}
#[derive(Clone, PartialEq, Message)]
struct Model {
    #[prost(string, tag = "1")]
    name: String,
    #[prost(string, tag = "3")]
    version: String,
}
#[derive(Clone, PartialEq, Message)]
struct Capabilities {
    #[prost(message, repeated, tag = "1")]
    models: Vec<Model>,
    #[prost(int32, repeated, tag = "2")]
    encodings: Vec<i32>,
}
#[derive(Clone, PartialEq, Message)]
struct Commit {
    #[prost(message, optional, tag = "2")]
    config: Option<DataTree>,
}
#[derive(Clone, PartialEq, Message)]
struct DataTree {
    #[prost(string, tag = "2")]
    data: String,
}

pub struct Client {
    runtime: tokio::runtime::Runtime,
    channel: Channel,
}
impl Client {
    pub fn connect(endpoint: &str) -> Result<Self> {
        let client = Self::channel(endpoint)?;
        let caps: Capabilities = client.rpc("/gnmi.gNMI/Capabilities", Empty {})?;
        if !caps.encodings.contains(&4) || !caps.models.iter().any(|m| m.name == "ietf-isis") {
            return Err("Holo lacks ietf-isis / JSON-IETF capability".into());
        }
        Ok(client)
    }
    fn channel(endpoint: &str) -> Result<Self> {
        // Management is intentionally confined to local Holo. TLS/remote
        // management is not part of this lab interface.
        validate_endpoint(endpoint)?;
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        let endpoint = Channel::from_shared(endpoint.to_owned())
            .map_err(|e| e.to_string())?
            .connect_timeout(Duration::from_secs(1))
            .timeout(Duration::from_secs(1));
        let channel = runtime
            .block_on(endpoint.connect())
            .map_err(|e| e.to_string())?;
        Ok(Self { runtime, channel })
    }
    fn rpc<
        Q: Message + Default + Send + Sync + 'static,
        R: Message + Default + Send + Sync + 'static,
    >(
        &self,
        path: &'static str,
        q: Q,
    ) -> Result<R> {
        self.runtime.block_on(async {
            let mut grpc = tonic::client::Grpc::new(self.channel.clone())
                .max_decoding_message_size(64 * 1024 * 1024);
            grpc.ready().await.map_err(|e| e.to_string())?;
            let mut request = tonic::Request::new(q);
            request.set_timeout(Duration::from_secs(1));
            grpc.unary(
                request,
                PathAndQuery::from_static(path),
                tonic_prost::ProstCodec::<Q, R>::default(),
            )
            .await
            .map(|r| r.into_inner())
            .map_err(|e| e.to_string())
        })
    }
    pub fn get(&self) -> Result<Value> {
        let response: Got = self.rpc(
            "/gnmi.gNMI/Get",
            Get {
                path: vec![Path {
                    elem: vec![Element {
                        name: "ietf-routing:routing".into(),
                        key: BTreeMap::new(),
                    }],
                    ..Path::default()
                }],
                kind: 2,
                encoding: 4,
            },
        )?;
        let mut root = serde_json::Map::new();
        for n in response.notification {
            for u in n.update {
                let bytes = u
                    .val
                    .and_then(|v| v.json)
                    .ok_or("gNMI update not JSON-IETF")?;
                let value: Value = serde_json::from_slice(&bytes).map_err(|e| e.to_string())?;
                for (key, value) in value.as_object().ok_or("JSON-IETF root not object")? {
                    // Holo WITH_SIBLINGS may repeat identical root nodes.
                    if root.get(key).is_some_and(|v| v != value) {
                        return Err(format!("inconsistent gNMI root {key}"));
                    }
                    root.insert(key.clone(), value.clone());
                }
            }
        }
        if root.is_empty() {
            return Err("empty gNMI snapshot".into());
        }
        Ok(Value::Object(root))
    }
    /// Harness bootstrap only. Holo 0.9 gNMI Set cannot merge subtrees;
    /// use its native gRPC Commit. The provider never calls this operation.
    pub fn configure(endpoint: &str, value: &Value) -> Result<()> {
        let _: Empty = Self::channel(endpoint)?.rpc(
            "/holo.Northbound/Commit",
            Commit {
                config: Some(DataTree {
                    data: serde_json::to_string(value).map_err(|e| e.to_string())?,
                }),
            },
        )?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn management_stays_on_loopback() {
        for endpoint in ["http://127.0.0.1:10161", "http://[::1]:50051/"] {
            validate_endpoint(endpoint).unwrap();
        }
        for endpoint in [
            "http://127.0.0.1:10161@remote:80",
            "http://localhost:10161",
            "http://127.0.0.1:0",
            "http://127.0.0.1:65536",
            "https://127.0.0.1:10161",
            "http://127.0.0.1:10161/path",
            "http://127.0.0.1:10161/?redirect=remote",
            "http://10.0.0.1:10161",
        ] {
            assert!(validate_endpoint(endpoint).is_err(), "{endpoint}");
        }
    }
}

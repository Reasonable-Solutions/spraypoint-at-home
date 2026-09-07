use holo_topology::{decode, Config};
use proptest::prelude::*;
use serde_json::{json, Value};
use spraypoint_core::{Prefix, Strategy};
use spraypoint_topology::*;
use std::collections::BTreeMap;

fn specimen(n: u32, edges: &[(u32, u32)], root: u32) -> (Value, Config, CanonicalGraph) {
    let mut config = Config {
        router: root,
        instance: "fabric".into(),
        fabric: BTreeMap::new(),
        hosts: [(
            "host".into(),
            Prefix {
                network: 0x0a000000 + root * 256,
                length: 24,
            },
        )]
        .into(),
    };
    let mut adj = vec![];
    for (i, &(a, b)) in edges.iter().enumerate() {
        if a == root || b == root {
            let peer = if a == root { b } else { a };
            let address = 0xc6120000 + i as u32 * 2 + u32::from(b == root);
            let name = format!("p{i}");
            config.fabric.insert(name.clone(), address);
            adj.push(json!({"name":name,"holo-isis:state":"up","adjacencies":{"adjacency":[{"state":"up","neighbor-sysid":system_id(peer).unwrap(),"holo-isis:ipv4-addresses":[std::net::Ipv4Addr::from(address^1).to_string()]}]}}));
        }
    }
    let lsps:Vec<_>=(0..n).map(|r|{
        let neighbors:Vec<_>=edges.iter().filter_map(|&(a,b)|if a==r{Some(b)}else if b==r{Some(a)}else{None}).map(|p|json!({"neighbor-id":format!("{}.00",system_id(p).unwrap()),"instances":{"instance":[{"id":99,"metric":10}]}})).collect();
        json!({"lsp-id":format!("{}.00-00",system_id(r).unwrap()),"sequence":1,"remaining-lifetime":1200,"attributes":{"lsp-flags":["lsp-l2-system-flag"]},"extended-is-neighbor":{"neighbor":neighbors},"extended-ipv4-reachability":{"prefixes":[{"ip-prefix":format!("10.0.{r}.0"),"prefix-len":24,"up-down":false,"metric":10}]}})
    }).collect();
    let raw = json!({"ietf-routing:routing":{"control-plane-protocols":{"control-plane-protocol":[{"name":"fabric","type":"ietf-isis:isis","ietf-isis:isis":{"interfaces":{"interface":adj},"database":{"levels":[{"level":2,"lsp":lsps}]}}}]}}});
    let mut expected = CanonicalGraph {
        routers: (0..n).collect(),
        edges: edges
            .iter()
            .map(|&(a, b)| Edge { a, b, metric: 10 })
            .collect(),
        hosts: (0..n)
            .map(|r| Attachment {
                router: r,
                prefix: Prefix {
                    network: 0x0a000000 + r * 256,
                    length: 24,
                },
            })
            .collect(),
    };
    expected.normalize().unwrap();
    (raw, config, expected.component(root).unwrap())
}
fn lsps(raw: &mut Value) -> &mut Vec<Value> {
    let protocol = raw
        .pointer_mut("/ietf-routing:routing/control-plane-protocols/control-plane-protocol")
        .unwrap()
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|p| p["type"] == "ietf-isis:isis")
        .unwrap();
    let level = protocol["ietf-isis:isis"]["database"]["levels"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|l| l["level"] == 2)
        .unwrap();
    level["lsp"].as_array_mut().unwrap()
}
#[test]
fn captured_holo_0_9_modeled_state() {
    let raw = serde_json::from_str(include_str!("fixtures/holo-0.9-state.json")).unwrap();
    let local = serde_json::from_str(include_str!("fixtures/holo-0.9-local.json")).unwrap();
    let learned = decode(&raw, &local).unwrap();
    assert_eq!(learned.graph.routers, [0, 1].into());
    assert_eq!(
        learned.graph.edges,
        vec![Edge {
            a: 0,
            b: 1,
            metric: 10
        }]
    );
    assert_eq!(learned.graph.hosts.len(), 2);
    assert_eq!(learned.interfaces[&fabric_interface(0, 1)], "i2");
}
#[test]
fn live_fields_required_and_flags_rejected() {
    let (raw, c, _) = specimen(2, &[(0, 1)], 0);
    for key in ["sequence", "remaining-lifetime", "lsp-id"] {
        let mut v = raw.clone();
        lsps(&mut v)[0].as_object_mut().unwrap().remove(key);
        assert!(decode(&v, &c).is_err(), "{key}");
    }
    let mut v = raw.clone();
    lsps(&mut v)[0]["attributes"]["lsp-flags"] = json!(["lsp-overload-flag"]);
    assert!(decode(&v, &c).is_err());
    let mut v = raw.clone();
    lsps(&mut v)[0]["extended-is-neighbor"]["neighbor"][0]["instances"]["instance"][0]["metric"] =
        json!(20);
    assert!(decode(&v, &c).is_err());
    let mut v = raw;
    lsps(&mut v)[0]["extended-ipv4-reachability"]["prefixes"][0]["external-prefix-flag"] =
        json!(true);
    assert!(decode(&v, &c).is_err());
}
#[test]
fn withdrawal_ignores_stale_remote_lsp_and_restores_exactly() {
    let (raw, c, expected) = specimen(3, &[(0, 1), (1, 2)], 0);
    let original = decode(&raw, &c).unwrap();
    assert_eq!(original.graph, expected);
    let mut down = raw.clone();
    lsps(&mut down)[1]["extended-is-neighbor"]["neighbor"]
        .as_array_mut()
        .unwrap()
        .pop();
    let after = decode(&down, &c).unwrap();
    assert_eq!(after.graph.routers, [0, 1].into());
    assert_eq!(decode(&raw, &c).unwrap(), original);
    let mut expired = raw.clone();
    lsps(&mut expired)[2]["remaining-lifetime"] = json!(0);
    assert_eq!(decode(&expired, &c).unwrap().graph.routers, [0, 1].into());
}
#[test]
fn fragments_parallel_links_and_duplicate_owners() {
    let (raw, c, _) = specimen(2, &[(0, 1)], 0);
    let mut split = raw.clone();
    let mut extra = lsps(&mut split)[1].clone();
    extra["lsp-id"] = json!("0000.0000.0002.00-01");
    extra
        .as_object_mut()
        .unwrap()
        .remove("extended-is-neighbor");
    lsps(&mut split)[1]
        .as_object_mut()
        .unwrap()
        .remove("extended-ipv4-reachability");
    lsps(&mut split).push(extra);
    assert_eq!(
        decode(&split, &c).unwrap().graph,
        decode(&raw, &c).unwrap().graph
    );
    let mut parallel = raw.clone();
    let instance = lsps(&mut parallel)[0]["extended-is-neighbor"]["neighbor"][0]["instances"]
        ["instance"][0]
        .clone();
    lsps(&mut parallel)[0]["extended-is-neighbor"]["neighbor"][0]["instances"]["instance"]
        .as_array_mut()
        .unwrap()
        .push(instance);
    assert!(decode(&parallel, &c).is_err());
    let mut duplicate = raw;
    lsps(&mut duplicate)[1]["extended-ipv4-reachability"]["prefixes"][0]["ip-prefix"] =
        json!("10.0.0.0");
    assert!(decode(&duplicate, &c).is_err());
}
proptest! {
    #![proptest_config(ProptestConfig::with_cases(128))]
    #[test]
    fn ordering_and_failure_sequences(n in 2u32..60, seed in any::<u64>(), remove in any::<usize>()){
        let edges:Vec<_>=(1..n).map(|r|(r-1,r)).collect();
        let (mut raw,c,expected)=specimen(n,&edges,0);
        let a=decode(&raw,&c).unwrap();prop_assert_eq!(&a.graph,&expected);
        lsps(&mut raw).reverse();for lsp in lsps(&mut raw){lsp["sequence"]=json!(7);lsp["remaining-lifetime"]=json!(1000);}
        let b=decode(&raw,&c).unwrap();prop_assert_eq!(&a.graph,&b.graph);
        prop_assert_eq!(a.graph.routing_input(seed,Strategy::SpfEcmp).unwrap().calculate().unwrap(),b.graph.routing_input(seed,Strategy::SpfEcmp).unwrap().calculate().unwrap());
        let victim=remove%(n as usize-1)+1;
        let id=format!("{}.00-00",system_id(victim as u32).unwrap());
        for lsp in lsps(&mut raw){if lsp["lsp-id"]==id{lsp["remaining-lifetime"]=json!(0);}}
        let failed=decode(&raw,&c).unwrap();prop_assert_eq!(failed.graph.routers,(0..victim as u32).collect());
    }
}

#[test]
fn observation_digests_ignore_aging_but_expose_protocol_changes() {
    let mut raw: Value =
        serde_json::from_str(include_str!("fixtures/holo-0.9-state.json")).unwrap();
    let config: Config =
        serde_json::from_str(include_str!("fixtures/holo-0.9-local.json")).unwrap();
    let before = holo_topology::observations(&raw, &config).unwrap();
    for lsp in lsps(&mut raw) {
        lsp["remaining-lifetime"] = json!(1);
        lsp["received-remaining-lifetime"] = json!(2);
        lsp["raw-data"] = json!("lifetime bytes change");
    }
    let after = holo_topology::observations(&raw, &config).unwrap();
    assert_eq!(before.lsdb_digest, after.lsdb_digest);
    assert_eq!(before.adjacencies_digest, after.adjacencies_digest);
    lsps(&mut raw)[0]["sequence"] = json!(999);
    assert_ne!(
        before.lsdb_digest,
        holo_topology::observations(&raw, &config)
            .unwrap()
            .lsdb_digest
    );
}

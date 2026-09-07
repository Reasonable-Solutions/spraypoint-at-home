use serde_json::json;
use spraypointd::{BackendBindings, Config};

#[test]
fn backend_selection_preserves_legacy_linux_json() {
    let base = json!({"input_file":"input.json", "socket":"control.sock", "state_file":"state.json",
        "bindings":{"router":0,"interfaces":{"0":{"name":"i0","gateway":null}}}});
    let linux: Config = serde_json::from_value(base.clone()).unwrap();
    assert!(matches!(linux.bindings, BackendBindings::Linux(_)));
    assert_eq!(serde_json::to_value(linux).unwrap(), base);

    let mut vpp = base;
    vpp["bindings"] = json!({"router":0,"api_socket":"/run/vpp/api.sock","interfaces":{
        "0":{"mac":[2,0,0,0,0,1],"address":167772414,"prefix_length":24,"gateway":null}}});
    let parsed: Config = serde_json::from_value(vpp.clone()).unwrap();
    assert!(matches!(parsed.bindings, BackendBindings::Vpp(_)));
    assert_eq!(serde_json::to_value(parsed).unwrap(), vpp);
    vpp["bindings"]["interfaces"]["0"]["name"] = json!("i0");
    assert!(serde_json::from_value::<Config>(vpp).is_err());
}

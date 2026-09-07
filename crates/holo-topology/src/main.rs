use holo_topology::{decode, gnmi::Client, Config};
use spraypoint_topology::Result;
use std::{env, fs};
fn run() -> Result<()> {
    let args: Vec<_> = env::args().skip(1).collect();
    let value=match args.as_slice(){
        [op,endpoint,path] if op=="configure"=>{Client::configure(endpoint,&serde_json::from_slice(&fs::read(path).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?)?;serde_json::json!({"ok":true})},
        [op,endpoint] if op=="get"=>Client::connect(endpoint)?.get()?,
        [op,config,path] if op=="decode" || op=="replay"=>{
            let config:Config=serde_json::from_slice(&fs::read(config).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            let raw=serde_json::from_slice(&fs::read(path).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            serde_json::to_value(decode(&raw,&config)?).map_err(|e|e.to_string())?
        },
        _=>return Err("usage: holo-topology configure ENDPOINT config.json | get ENDPOINT | decode|replay local.json snapshot.json".into())
    };
    spraypoint_core::write_canonical(&value, std::io::stdout()).map_err(|e| e.to_string())
}
fn main() {
    if let Err(e) = run() {
        eprintln!("{e}");
        std::process::exit(1)
    }
}

//! CPU-only execution: no OpenCL device is opened or GPU work submitted.
use std::io::Write;
fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().collect();
    if args.len() != 3 || args[1] != "realization-batch" {
        return Err("usage: spraypoint-flat-cpu realization-batch REQUEST.json".into());
    }
    let request = serde_json::from_slice(&std::fs::read(&args[2]).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    spraypoint_gpu_probe::flat_batch::execute_batch(&request, |record| {
        out.write_all(&spraypoint_graph::json(&record)?)
            .map_err(|e| e.to_string())
    })?;
    out.flush().map_err(|e| e.to_string())
}

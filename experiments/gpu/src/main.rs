use spraypoint_experiments::{realization::Request, Routing};
use spraypoint_gpu_probe::{fixture, opencl::Gpu, Prepared, Sample};
use spraypoint_graph as graph;
use std::{path::Path, time::Instant};

fn timed(
    mut run: impl FnMut() -> Result<Vec<Sample>, String>,
    p: &Prepared,
    repetitions: usize,
) -> Result<Vec<f64>, String> {
    let mut times = vec![];
    for _ in 0..repetitions {
        let start = Instant::now();
        let result = run()?;
        times.push(start.elapsed().as_secs_f64());
        p.verify(&result)?;
    }
    Ok(times)
}
fn benchmark(gpu: &Gpu, request: Request, repetitions: usize) -> Result<serde_json::Value, String> {
    let request_digest = graph::digest(&request)?;
    let start = Instant::now();
    let p = Prepared::new(request)?;
    let preparation = start.elapsed().as_secs_f64();
    // First dispatch explicitly includes per-kernel driver setup/cold execution.
    let start = Instant::now();
    let cold = p.gpu(gpu)?;
    let cold_seconds = start.elapsed().as_secs_f64();
    p.verify(&cold)?;
    // Alternate backend order to reduce systematic warmup/order advantage.
    let mut tracer = vec![];
    let mut cpu = vec![];
    let mut device = vec![];
    for i in 0..repetitions {
        if i % 2 == 0 {
            tracer.extend(timed(|| p.tracer(), &p, 1)?);
            cpu.extend(timed(|| p.cpu(), &p, 1)?);
            device.extend(timed(|| p.gpu(gpu), &p, 1)?);
        } else {
            device.extend(timed(|| p.gpu(gpu), &p, 1)?);
            cpu.extend(timed(|| p.cpu(), &p, 1)?);
            tracer.extend(timed(|| p.tracer(), &p, 1)?);
        }
    }
    let median = |v: &[f64]| {
        let mut v = v.to_vec();
        v.sort_by(f64::total_cmp);
        v[v.len() / 2]
    };
    Ok(serde_json::json!({
        "version":1,"request_digest":request_digest,"sample_digest":graph::digest(&p.reference)?,
        "device":gpu.name,"driver":gpu.driver,"kernel_digest":graph::digest(&include_str!("kernel.cl"))?,
        "n":p.meta[0],"directional_edges":p.meta[1],"flows":p.meta[2],"samples":p.draws.len()/3,"maximum_fib_hops":p.meta[3],
        "gpu_layout":"parallel-flow-v3-resident-batch-host-reduction",
        "routing":p.request.case.routing,"exact_match":true,
        "preparation_including_reference_validation_seconds":preparation,
        "cold_gpu_upload_dispatch_readback_seconds":cold_seconds,
        "tracer_seconds":tracer,"flat_cpu_seconds":cpu,"gpu_upload_dispatch_readback_seconds":device,
        "median_tracer_over_gpu":median(&tracer)/median(&device),
        "median_flat_cpu_over_gpu":median(&cpu)/median(&device),
        "scope":"single CPU thread vs GPU+host reduction; realization only; GPU timing includes upload/readback and CPU load reduction; construction, expected moments, serialization, scheduling and runtime compilation excluded from timed realization; concurrent campaign contention uncontrolled"
    }))
}
fn save(path: &Path, value: &impl serde::Serialize) -> Result<(), String> {
    use std::io::Write;
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .map_err(|e| e.to_string())?;
    f.write_all(&graph::json(value)?).map_err(|e| e.to_string())
}
fn main() -> Result<(), String> {
    let args: Vec<_> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("samples") if args.len()==3 => {
            let r: Request=serde_json::from_slice(&std::fs::read(&args[2]).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            let p=Prepared::new(r)?; let gpu=Gpu::new()?; let samples=p.gpu(&gpu)?;
            p.verify(&samples)?;
            use std::io::Write;
            for sample in samples { std::io::stdout().write_all(&graph::json(&sample.record())?).map_err(|e|e.to_string())?; }
        }
        Some("device") if args.len()==2 => {
            let start=Instant::now(); let gpu=Gpu::new()?;
            println!("{}",serde_json::json!({"device":gpu.name,"driver":gpu.driver,"runtime_and_compile_seconds":start.elapsed().as_secs_f64()}));
        }
        Some("verify") if (3..=4).contains(&args.len()) => {
            let r: Request=serde_json::from_slice(&std::fs::read(&args[2]).map_err(|e|e.to_string())?).map_err(|e|e.to_string())?;
            let repetitions=args.get(3).map(|v|v.parse::<usize>()).transpose().map_err(|e|e.to_string())?.unwrap_or(3);
            if !(1..=100).contains(&repetitions) { return Err("repetitions must be 1..100".into()); }
            let gpu=Gpu::new()?;
            println!("{}",benchmark(&gpu,r,repetitions)?);
        }
        Some("bench") if args.len()==3 => {
            let out=Path::new(&args[2]); std::fs::create_dir(out).map_err(|e|e.to_string())?;
            let start=Instant::now(); let gpu=Gpu::new()?;
            save(&out.join("device.json"),&serde_json::json!({"device":gpu.name,"driver":gpu.driver,"runtime_and_compile_seconds":start.elapsed().as_secs_f64()}))?;
            // Predetermined performance fixtures, not a routing-outcome-selected scientific panel.
            for n in [8,16,64,256] { for routing in [Routing::SpfEcmp,Routing::Spraypoint] {
                let label=format!("n{n}-{}",if routing==Routing::SpfEcmp {"ecmp"} else {"spraypoint"});
                let request=fixture(n,if n==8 {3} else {6},routing,11,128)?;
                save(&out.join(format!("{label}-request.json")),&request)?;
                eprintln!("benchmark {label}");
                let result=benchmark(&gpu,request,3)?;
                save(&out.join(format!("{label}-result.json")),&result)?;
                println!("{result}");
            }}
        }
        _ => return Err("usage: spraypoint-gpu-probe device | samples REQUEST.json | verify REQUEST.json [REPETITIONS] | bench NEW_OUTPUT_DIRECTORY".into()),
    }
    Ok(())
}

fn main() {
    #[cfg(target_os = "linux")]
    let result = (|| {
        use spraypointd::*;
        let args: Vec<_> = std::env::args().collect();
        if args.len() < 4 || args[1] != "--socket" {
            return Err(
                "usage: spraypointctl --socket PATH apply FILE | reconcile | reset-adaptive | status | dump"
                    .to_string(),
            );
        }
        let request = match args[3].as_str() {
            "apply" if args.len() == 5 => Request::Apply {
                input: read_json(&args[4])?,
            },
            "reconcile" if args.len() == 4 => Request::Reconcile,
            "reset-adaptive" if args.len() == 4 => Request::ResetAdaptive,
            "status" if args.len() == 4 => Request::Status,
            "dump" if args.len() == 4 => Request::Dump,
            _ => return Err("invalid control command".into()),
        };
        let reply = daemon::call(&args[2], &request)?;
        spraypoint_core::write_canonical(&reply, std::io::stdout()).map_err(|e| e.to_string())?;
        Ok(reply.ok)
    })();
    #[cfg(not(target_os = "linux"))]
    let result: Result<bool, String> = Err("spraypointctl requires Linux".into());
    match result {
        Ok(true) => {}
        Ok(false) => std::process::exit(1),
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    }
}

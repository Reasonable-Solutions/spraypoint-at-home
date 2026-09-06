fn main() {
    #[cfg(target_os = "linux")]
    let result = (|| {
        let args: Vec<_> = std::env::args().collect();
        if args.len() != 3 || args[1] != "--config" {
            return Err("usage: spraypointd --config FILE".to_string());
        }
        spraypointd::daemon::run(spraypointd::read_json(&args[2])?)
    })();
    #[cfg(not(target_os = "linux"))]
    let result: Result<(), String> = Err("spraypointd requires Linux".into());
    if let Err(e) = result {
        eprintln!("{e}");
        std::process::exit(1);
    }
}

//! Built only in the two archived source trees for an independent replay.
use serde_json::json;
use std::{fs, path::PathBuf, time::Instant};
use xumi::fabric::{pnr::Incoming, Device};

fn faults() -> u64 {
    let stat = fs::read_to_string("/proc/self/stat").unwrap();
    // Field 10 (minflt); skip pid and the parenthesized command first.
    stat.rsplit_once(')')
        .unwrap()
        .1
        .split_whitespace()
        .nth(7)
        .unwrap()
        .parse()
        .unwrap()
}

fn measure<T>(name: &str, run: impl FnOnce() -> T) -> T {
    let before = faults();
    let start = Instant::now();
    let value = run();
    report(name, before, start);
    value
}

fn report(name: &str, before: u64, start: Instant) {
    let ns = start.elapsed().as_nanos();
    let minor = faults() - before;
    let status = fs::read_to_string("/proc/self/status").unwrap();
    let kib = |key: &str| {
        status
            .lines()
            .find_map(|line| line.strip_prefix(key))
            .unwrap()
            .split_whitespace()
            .next()
            .unwrap()
            .parse::<usize>()
            .unwrap()
    };
    println!(
        "{}",
        json!({"name":name,"ns":ns,"minor":minor,"rss":kib("VmRSS:"),"peak":kib("VmHWM:")})
    );
}

fn main() {
    let dir = PathBuf::from(std::env::args_os().nth(1).unwrap());
    let metadata = measure("read", || fs::read(dir.join("device.json")).unwrap());
    let (device, graph, id) = measure("materialize", || {
        Device::read_package_file(metadata, &dir.join("switches.bin")).unwrap()
    });
    let index = measure("incoming", || Incoming::new(&graph));
    println!(
        "{}",
        json!({"name":"inventory","wires":device.wires,"edges":index.len(),
        "sites":device.sites.len(),"revision":device.revision,
        "metadata":id,"switches":device.switches_sha256})
    );
    let before = faults();
    let start = Instant::now();
    drop(index);
    drop((graph, device, id));
    report("release", before, start);
}

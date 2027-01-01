// Included as a child module only in a disposable copy of the baseline library.
// No profile data or code is present in the timed release CLI.
mod profile {
    use super::{Device, Digest, Sha256};
    use serde_json::json;
    use std::fs;
    use std::path::PathBuf;
    use std::time::Instant;

    fn sample(name: &str, start: Instant) {
        let ns = start.elapsed().as_nanos();
        let status = fs::read_to_string("/proc/self/status").unwrap();
        let kib = |key| {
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
            json!({
                "name":name, "ns":ns, "rss":kib("VmRSS:"), "peak":kib("VmHWM:")
            })
        );
    }

    impl Device {
        pub fn load_probe() {
            let dir = PathBuf::from(std::env::args_os().nth(1).unwrap());
            let start = Instant::now();
            let metadata = fs::read(dir.join("device.json")).unwrap();
            let switches = fs::read(dir.join("switches.bin")).unwrap();
            sample("read", start);
            let start = Instant::now();
            let device: Self = serde_json::from_slice(&metadata).unwrap();
            sample("json", start);
            let start = Instant::now();
            assert_eq!(
                device.switches_sha256,
                crate::dump::hex(Sha256::digest(&switches))
            );
            sample("integrity", start);
            let start = Instant::now();
            device.validate().unwrap();
            sample("sites", start);
            let start = Instant::now();
            let graph = device.switches(&switches).unwrap();
            sample("graph", start);
            let start = Instant::now();
            let id = crate::dump::hex(Sha256::digest(&metadata));
            std::hint::black_box(id);
            sample("metadata_identity", start);
            let start = Instant::now();
            drop((switches, metadata));
            sample("free_input", start);
            let start = Instant::now();
            let index = crate::fabric::pnr::Incoming::new(&graph);
            sample("incoming", start);
            println!(
                "{}",
                json!({"name":"inventory","wires":device.wires,"edges":index.len(),
                                   "sites":device.sites.len(),"revision":device.revision})
            );
            let start = Instant::now();
            drop(index);
            drop((graph, device));
            sample("free_graph", start);
        }
    }
}

//! Observe parsing and elaboration separately in an isolated compiler build.
//! The normal compiler does not expose a pre-parsed standalone elaboration API.
use std::{collections::BTreeMap, fs, time::Instant};
use xdl::{compile, dump, stage100_elaborate, syntax};

fn main() {
    println!("case,round,parse_ns,elaborate_ns,nodes");
    for (case, params) in [
        ("mac", [("W", 9u32), ("S", 4), ("L", 2)]),
        ("fifo", [("W", 17), ("D", 3), ("POLICY", 2)]),
    ] {
        let path = format!("experiments/stage94/xumi/{case}.xum");
        let text = fs::read_to_string(&path).unwrap();
        let args = BTreeMap::from(params.map(|(k, v)| (k.to_owned(), v.into())));
        let full = dump(&compile(&path, &text, &args).unwrap());
        for n in 1..=101 {
            let start = Instant::now();
            let module = syntax::parse(&text).unwrap();
            let parsed = Instant::now();
            let (design, _, notice) = stage100_elaborate(&path, &module, &args).unwrap();
            let end = Instant::now();
            assert!(!notice);
            assert_eq!(dump(&design), full);
            println!(
                "{case},{n},{},{},{}",
                (parsed - start).as_nanos(),
                (end - parsed).as_nanos(),
                design.nodes.len()
            );
        }
    }
}

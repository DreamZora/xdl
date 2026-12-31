#![cfg(feature = "native")]
//! A successful check has to use the actual typed endpoints and inventory.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Case(PathBuf);

impl Case {
    fn new(id: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xumi stream {id} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        Self(root)
    }

    fn write(&self, name: &str, text: &str) -> String {
        let path = self.0.join(name);
        fs::write(&path, text).unwrap();
        path.into_os_string().into_string().unwrap()
    }

    fn spec(&self, src: &Value) -> String {
        self.write("spec.json", &src.to_string())
    }
}

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

const PAIR: &str = "experiments/stage150/pair.xum";
const LOCAL: &str = "experiments/stage150/local.json";
const CROSS: &str = "experiments/stage150/cross.json";

fn spec(name: &str) -> Value {
    serde_json::from_str(&fs::read_to_string(name).unwrap()).unwrap()
}

fn run(args: &[&str], reject: &str) -> String {
    let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .arg("wiring")
        .args(args)
        .args(["--library-root", "stdlib"])
        .output()
        .unwrap();
    if !reject.is_empty() {
        let msg = String::from_utf8(out.stderr).unwrap();
        assert_eq!(out.status.code(), Some(1), "{args:?}: {msg}");
        assert!(
            out.stdout.is_empty() && msg.contains("E_WIRING") && msg.contains(reject),
            "{args:?}: {msg}"
        );
        msg
    } else {
        assert!(out.status.success(), "{args:?}: {out:?}");
        String::from_utf8(out.stdout).unwrap()
    }
}
fn report(args: &[&str]) -> Value {
    serde_json::from_str(&run(args, "")).unwrap()
}

#[test]
fn source_clock_capacity_and_latency_have_separate_failures() {
    let data = Case::new("pair");
    let mut rules = spec("experiments/stage150/pair.json");
    let contract = data.spec(&rules);
    let args = ["check", &contract, PAIR];
    let good = report(&args);
    assert_eq!(good["checked"].as_object().unwrap().len(), 9);
    assert_eq!(good["stream"]["sampled"]["latency"], 3);
    assert_eq!(good["stream"]["estimate"]["state_bits"], 27);
    let fail = run(
        &["check", &contract, PAIR, "-P", "N=2"],
        "expected capacity >= 3, accepted 2",
    );
    assert!(fail.contains("pair.a -> pair.x"), "{fail}");
    run(
        &["check", &contract, PAIR, "-P", "N=4"],
        "got 4 target edges",
    );

    let original = fs::read_to_string(PAIR).unwrap();
    for (expected, actual) in [("a.data", "b.data"), ("x.ready", "y.ready")] {
        let source = data.write("pair.xum", &original.replace(expected, actual));
        let error = run(&["check", &contract, &source], actual);
        assert!(
            error.contains(expected) && error.contains("pair.xum:9:"),
            "{error}"
        );
    }
    rules["stream"]["to"]["clock"] = json!("other");
    data.spec(&rules);
    run(&args, "expected rising(other)");
    rules["stream"]["to"]["clock"] = json!("clk");
    rules["stream"]["to"]["width"] = json!(16);
    data.spec(&rules);
    run(&args, "x.data");
    data.spec(&spec("experiments/stage150/pair.json"));
    assert_eq!(report(&args), good);
}

#[test]
fn plans_do_not_commit_a_choice_or_trust_the_requested_depth() {
    let data = Case::new("selection");
    let mut rules = spec(LOCAL);
    let path = data.spec(&rules);
    let before = report(&["plan", &path]);
    assert_eq!(fs::read_dir(&data.0).unwrap().count(), 1);
    assert_eq!(before["candidates"].as_array().unwrap().len(), 2);
    for (i, kind, delay, bits) in [(0, "pipeline", 3, 27), (1, "fifo", 1, 26)] {
        let option = &before["candidates"][i];
        assert_eq!(option["choice"], kind);
        assert_eq!(option["sampled"]["latency"], delay);
        assert_eq!(option["estimate"]["state_bits"], bits);
        let src = run(&["emit", &path, kind], "");
        let top = data.write("adapter.xum", &src);
        let checked = report(&["check", &path, &top]);
        assert_eq!(checked["stream"]["sampled"], option["sampled"]);
        assert_eq!(checked["stream"]["estimate"], option["estimate"]);
        if i == 0 {
            data.write("adapter.xum", &src.replace("N = 3", "N = 1"));
            run(&["check", &path, &top], "accepted 1");
        }
    }
    rules["stream"]["latency"] = json!([2, 2]);
    data.spec(&rules);
    let plan = report(&["plan", &path]);
    assert_eq!(plan["candidates"][0]["choice"], "fifo_pipeline");
    assert_eq!(plan["rejected"].as_array().unwrap().len(), 2);
    run(&["emit", &path, "pipeline"], "expected latency");
    run(&["emit", &path, "auto"], "unknown or incompatible choice");
    rules["stream"]["latency"] = json!([0, 0]);
    data.spec(&rules);
    let msg = run(&["plan", &path], "relay.src -> relay.dst");
    assert!(msg.contains("capacity"), "{msg}");
    rules["stream"]["capacity"] = json!(0);
    data.spec(&rules);
    let plan = report(&["plan", &path]);
    assert_eq!(plan["candidates"][0]["choice"], "direct");
    assert_eq!(plan["candidates"][0]["estimate"]["state_bits"], 0);
}

#[test]
fn grouped_and_dual_clock_paths_observe_payload_order_and_effective_domains() {
    let data = Case::new("groups");
    for (dual, w, v, kind, capacity, delay, bits) in [
        (true, 8, 8, "crossing", 4, 3, 64),
        (false, 8, 24, "gather", 3, 3, 29),
        (false, 24, 8, "scatter", 1, 1, 30),
        (true, 8, 24, "gather_crossing", 4, 6, 99),
        (true, 24, 8, "crossing_scatter", 4, 4, 156),
    ] {
        let mut rules = spec(if dual { CROSS } else { LOCAL });
        let req = &mut rules["stream"];
        req["from"]["port"] = json!("bridge");
        req["from"]["width"] = json!(w);
        req["from"]["clock"] = json!("tx");
        req["to"]["width"] = json!(v);
        req["to"]["clock"] = if dual { json!("rx") } else { json!("tx") };
        req["capacity"] = json!(capacity);
        req["latency"] = json!([delay, delay]);
        req["mode"] = json!("async_sync");
        let path = data.spec(&rules);
        let plans = report(&["plan", &path]);
        let candidate = &plans["candidates"][0];
        assert_eq!(candidate["choice"], kind);
        assert_eq!(candidate["estimate"]["state_bits"], bits);
        assert_eq!(candidate["sampled"]["latency"], delay);
        let src = run(&["emit", &path, kind], "");
        let top = data.write("adapter.xum", &src);
        let result = report(&["check", &path, &top]);
        assert_eq!(result["stream"]["sampled"], candidate["sampled"]);
        if kind == "gather" {
            let shifted = src.replace("pack(packer.dst.data)", "shl(pack(packer.dst.data), 8)");
            data.write("adapter.xum", &shifted);
            run(&["check", &path, &top], "expected dst_data");
        }
    }
}

#[test]
fn bad_specs_do_not_become_xumi_or_silently_rewire() {
    let data = Case::new("schema");
    // The last partial word must be counted too: 4+2+1 target
    // units appear to fit, but two complete groups cost 6+2+1.
    let mut groups = spec(CROSS);
    groups["stream"]["from"]["width"] = json!(2_500_000);
    groups["stream"]["to"]["width"] = json!(7_500_000);
    groups["stream"]["latency"] = json!([1, 1]);
    run(&["plan", &data.spec(&groups)], "workload");
    let positional = json!([
        "adapter",
        [["a", 8, "clk"], ["b", 8, "clk"], "rst", "sync", 2, [1, 2]]
    ]);
    run(
        &["plan", &data.spec(&positional)],
        "expected adapter object",
    );
    for (field, value, error) in [
        ("unknown", json!(true), "unknown field"),
        ("reset", json!("x) { }"), "invalid identifier"),
        ("latency", json!([3, 1]), "latency"),
        ("capacity", json!(1_000_000), "workload"),
        ("mode", json!("async"), "reset mode"),
        (
            "to",
            json!({"port":"dst","clock":"clk","width":7}),
            "integer multiple",
        ),
    ] {
        let mut rules = spec(LOCAL);
        rules["stream"][field] = value;
        let path = data.spec(&rules);
        run(&["plan", &path], error);
    }
}

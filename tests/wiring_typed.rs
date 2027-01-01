#![cfg(feature = "native")]
//! A correct payload type and a correct source are independent requirements.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

struct Case(PathBuf);

impl Case {
    fn new(name: &str, producer: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi typed {name} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        fs::write(dir.join("producer.xum"), producer).unwrap();
        Self(dir)
    }

    fn run(&self, spec: &Value, action: &str, source: &str, reject: &str) -> String {
        let path = self.0.join("route.json");
        fs::write(&path, spec.to_string()).unwrap();
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.env_clear().args(["wiring", action]).arg(path);
        if action == "check" {
            let top = self.0.join("design.xum");
            fs::write(&top, source).unwrap();
            cmd.arg(top);
        } else if action == "emit" {
            cmd.arg("chain");
        }
        let out = cmd.args(["--library-root", "stdlib"]).output().unwrap();
        let error = String::from_utf8(out.stderr).unwrap();
        if reject.is_empty() {
            assert!(out.status.success(), "{action}: {error}");
        } else {
            assert_eq!(out.status.code(), Some(1), "{action}: {error}");
            assert!(
                out.stdout.is_empty() && error.contains("E_WIRING") && error.contains(reject),
                "{action}: expected {reject}, got {error}"
            );
        }
        String::from_utf8(out.stdout).unwrap()
    }

    fn plan(&self, spec: &Value) -> Value {
        let plan: Value = serde_json::from_str(&self.run(spec, "plan", "", "")).unwrap();
        plan["candidates"][0].clone()
    }

    fn emit(&self, spec: &Value) -> String {
        let source = self.run(spec, "emit", "", "");
        self.run(spec, "check", &source, "");
        source
    }
}

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

const FRAME: &str = include_str!("../experiments/stage179/frame/producer.xum");

fn frame() -> Value {
    serde_json::from_str(include_str!("../experiments/stage179/frame/spec.json")).unwrap()
}

#[test]
fn a_snapshot_rejects_coordinated_type_edits_and_same_type_swaps_without_the_producer() {
    let case = Case::new("frame", FRAME);
    let spec = frame();
    let plan = case.plan(&spec);
    let ty = &plan["payload"]["layout"];
    assert_eq!(ty["fields"][1]["layout"]["shape"], json!([2, 3]));
    assert_eq!(plan["estimate"]["state_bits"], 101);
    let frozen = &plan["contract"];
    let pins = &frozen["payloads"]["pins"];
    assert_eq!(pins["frame_path.spill_1.src.data"], "beat");
    assert_eq!(pins["frame_path.pick.src.data"], "lanes");
    assert_eq!(pins["frame_path.pick.dst.data"], "item");
    assert_eq!(pins["frame_path.store.src.data"], "beat");
    let source = case.emit(&spec);
    assert!(source.contains("T = Reading") && source.contains("T = Beat"));
    for (old, new, expect) in [
        ("Patch[2, 3]", "Patch[3, 2]", "payload layout mismatch"),
        ("mark: uint", "mark: sint", "payload layout mismatch"),
        ("mark: uint", "other: uint", "payload layout mismatch"),
        ("src.data[0]", "src.data[1]", "spill_0.src.data"),
        (
            "pick.src.ready, 0",
            "pick.src.ready, 1",
            "spill_0.dst.ready",
        ),
        ("bit_at(last, 0)", "bit_at(last, 1)", "spill_0.src.data"),
        (
            "spill_1.dst.data.data",
            "spill_0.dst.data.data",
            "pick.src.data",
        ),
    ] {
        assert_eq!(source.matches(old).count(), 1);
        let wrong = source.replace(old, new);
        case.run(&spec, "check", &wrong, expect);
        case.run(frozen, "check", &wrong, expect);
    }
    fs::remove_file(case.0.join("producer.xum")).unwrap();
    case.run(frozen, "check", &source, "");
    case.run(&spec, "emit", "", "chain/payload");
    fs::write(case.0.join("producer.xum"), FRAME).unwrap();
    case.run(&spec, "check", &source, "");
}

#[test]
fn wide_enum_arrays_remain_named_before_and_after_the_merge() {
    let case = Case::new(
        "lanes",
        r#"module producer(in a: Row, out q: Row) {
        enum State { New, Open, Done }
        struct Entry { flag: State, delta: sint[127] }
        array Row[2]: Entry
        drive q = a
    }"#,
    );
    for lanes in [1, 3, 5] {
        let spec = json!({"top":"relay","chain":{
            "payload":{"source":"producer.xum","port":"q"},
            "clock":"clk","reset":"rst","max_state":260*lanes + lanes+1,
            "steps":[
                {"name":"hold","component":"std.stream.slot","max_state":260*lanes},
                {"name":"pick","component":"std.stream.group_arbiter","lanes":lanes,"max_state":lanes+1}
            ]
        }});
        let source = case.emit(&spec);
        assert!(source.contains("array Row[2]: Entry"));
        assert!(source.contains("T = Row"));
        let wrong = source.replace("New, Open, Done", "Open, New, Done");
        case.run(&spec, "check", &wrong, "payload layout mismatch");
        let plan = case.plan(&spec);
        assert_eq!(plan["estimate"]["state_bits"], 260 * lanes + lanes + 1);
        assert_eq!(
            plan["contract"]["payloads"]["types"]["beat"]["fields"][0]["low"],
            258
        );
    }
}

#[test]
fn changing_the_selected_project_invalidates_the_previous_route() {
    let case = Case::new(
        "project",
        r#"module producer[W:pos=7](in p: Item, out q: Item) {
        struct Item { tag: bit, value: uint[W] }
        drive q = p
    }"#,
    );
    fs::write(
        case.0.join("xumi.toml"),
        r#"version = 1
source = "producer.xum"
top = "producer"
[[config]]
name = "wide"
params = { W = 9 }
"#,
    )
    .unwrap();
    let mut spec = json!({"top":"relay","chain":{
        "payload":{"source":"xumi.toml","port":"q"},
        "clock":"clk","reset":"rst","max_state":11,
        "steps":[{"name":"hold","component":"std.stream.slot","max_state":11}]
    }});
    let narrow = case.emit(&spec);
    assert_eq!(case.plan(&spec)["estimate"]["state_bits"], 9);
    spec["chain"]["payload"]["config"] = json!("wide");
    case.run(&spec, "check", &narrow, "payload layout mismatch");
    let wide = case.emit(&spec);
    assert!(wide.contains("value: uint[9]"));
    let p = case.plan(&spec);
    assert_eq!(p["payload"]["parameters"]["W"], 9);
    assert_eq!(p["estimate"]["state_bits"], 11);
    spec["chain"]["payload"]["config"] = json!("missing");
    case.run(&spec, "emit", "", "E_CONFIG");
}

#[test]
fn shared_reset_is_explicit_and_cannot_be_replaced_by_a_pair() {
    let case = Case::new("cross", FRAME);
    let mut spec = json!({"top":"transfer","chain":{
        "payload":{"source":"producer.xum","port":"dst.data"},
        "clock":"ca","reset":"rst","mode":"async_sync","output_clock":"cb","max_state":256,
        "steps":[{"name":"fifo","component":"std.stream.crossing","params":{"D":4},
                   "crossing":true,"max_state":256}]
    }});
    let source = case.emit(&spec);
    assert_eq!(source.matches("reset async_sync high(rst)").count(), 2);
    assert!(source.contains("T = Reading"));
    spec["chain"]["output_reset"] = json!("rst_b");
    case.run(&spec, "plan", "", "one shared reset");
}

#[test]
fn invalid_requests_cannot_erase_a_name_or_guess_a_flattened_field() {
    let case = Case::new("strict", FRAME);
    let mut spec = frame();
    spec["chain"]["width"] = json!(14);
    case.run(&spec, "emit", "", "exactly one");
    let mut spec = frame();
    spec["chain"]["steps"][0]["width_param"] = json!("W");
    case.run(&spec, "plan", "", "width_param");
    let mut spec = frame();
    spec["chain"]["payload"]["port"] = json!("dst_data");
    case.run(&spec, "plan", "", "no public port");
    fs::write(
        case.0.join("producer.xum"),
        "module producer(in a:uint[14],out q:uint[14]){drive q=a}",
    )
    .unwrap();
    spec["chain"]["payload"]["port"] = json!("q");
    case.run(&spec, "emit", "", "expected a named");
}

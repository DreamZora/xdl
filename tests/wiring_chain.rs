#![cfg(feature = "native")]
//! Deliberate changes to a generated module must be caught at the affected
//! endpoint, including same-type substitutions that still compile.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const ROOT: &str = "experiments/stage169";
struct Trial(PathBuf);
impl Trial {
    fn new(name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xdl chain {name} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        Self(root)
    }
    fn load(&self, name: &str) -> Value {
        let source = fs::read(format!("{ROOT}/{name}.json")).unwrap();
        let spec = serde_json::from_slice(&source).unwrap();
        self.spec(&spec);
        spec
    }
    fn spec(&self, value: &Value) {
        fs::write(self.0.join("path.json"), value.to_string()).unwrap();
    }
    fn run(&self, action: &str, source: &str, expected: &str) -> String {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xdl"));
        cmd.env_clear()
            .args(["wiring", action])
            .arg(self.0.join("path.json"));
        if action == "check" {
            let top = self.0.join("design.xdl");
            fs::write(&top, source).unwrap();
            cmd.arg(top);
        } else if action == "emit" {
            cmd.arg("chain");
        }
        for root in [
            "stdlib",
            "experiments/stage167/lib",
            "experiments/stage168/lib",
        ] {
            cmd.args(["--library-root", root]);
        }
        let output = cmd.output().unwrap();
        let err = String::from_utf8(output.stderr).unwrap();
        if expected.is_empty() {
            assert!(output.status.success(), "{action}: {err}");
            String::from_utf8(output.stdout).unwrap()
        } else {
            assert_eq!(output.status.code(), Some(1), "{action}: {err}");
            assert!(
                output.stdout.is_empty() && err.contains("E_WIRING") && err.contains(expected),
                "{action}: expected {expected}, got {err}"
            );
            err
        }
    }
    fn check(&self, source: &str) -> Value {
        serde_json::from_str(&self.run("check", source, "")).unwrap()
    }
    fn emit(&self) -> String {
        self.run("emit", "", "")
    }
    fn plan(&self) -> Value {
        serde_json::from_str(&self.run("plan", "", "")).unwrap()
    }
}
impl Drop for Trial {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn stages_charge_every_instance_and_follow_the_declared_clock() {
    let t = Trial::new("paths");
    for (name, bits) in [
        ("frame/direct", 3),
        ("frame/cut", 33),
        ("frame/lanes", 23),
        ("frame/cross", 28),
        ("response/reply", 107),
    ] {
        t.load(name);
        let plan = t.plan();
        let chosen = &plan["candidates"][0];
        assert_eq!(chosen["estimate"]["state_bits"], bits);
        let source = t.emit();
        assert!(source.contains("// #/chain/steps/0:"));
        let report = t.check(&source);
        assert_eq!(report["chain"]["steps"], chosen["steps"]);
        assert_eq!(report["chain"]["estimate"], chosen["estimate"]);
        assert_eq!(
            report["checked"].as_object().unwrap().len(),
            chosen["contract"]["checks"].as_object().unwrap().len()
        );
    }
    let explicit = fs::read_to_string(format!("{ROOT}/response/reply_path.xdl")).unwrap();
    assert_eq!(t.check(&explicit)["chain"]["steps"][0]["state_bits"], 73);
    let mut spec = t.load("frame/cross");
    spec["chain"]["steps"].as_array_mut().unwrap().reverse();
    spec["chain"]["max_state"] = json!(53);
    spec["chain"]["steps"][0]["max_state"] = json!(50);
    t.spec(&spec);
    let source = t.emit();
    assert!(source.contains("out grant: uint[2] @rx"));
    assert_eq!(t.check(&source)["chain"]["steps"][0]["state_bits"], 50);
}

#[test]
fn rejected_edits_report_surviving_driver_or_compiler_location() {
    let t = Trial::new("changes");
    for (name, before, after, expected) in [
        ("lanes", "src.data[0]", "src.data[1]", "spill_0.src.data"),
        ("direct", "last = last", "last = 0", "pick.last"),
        (
            "lanes",
            "pick.src.ready, 0",
            "pick.src.ready, 1",
            "spill_0.dst.ready",
        ),
        (
            "direct",
            "dst.ready = dst.ready",
            "dst.ready = bit_at(pick.src.ready, 0)",
            "E_COMB_LOOP",
        ),
        ("cut", "MODE = 2", "MODE = 3", "spill.MODE"),
        ("cut", "stop = 0", "stop = last", "store.stop"),
        (
            "cross",
            "drive dst.valid = mail.dst.valid",
            "drive dst.valid = pick.dst.valid",
            "pick.dst",
        ),
    ] {
        t.load(&format!("frame/{name}"));
        let source = t.emit();
        assert_eq!(source.matches(before).count(), 1);
        let err = t.run("check", &source.replace(before, after), expected);
        assert!(
            err.contains("frame_path.") || err.contains("design.xdl:"),
            "{err}"
        );
        t.check(&source);
    }
}

#[test]
fn a_bad_request_never_selects_a_cheaper_recipe() {
    let t = Trial::new("bad");
    let old = t.load("frame/lanes");
    for (field, bad, error) in [
        ("/chain/steps/0/max_state", json!(19), "20 state bits"),
        ("/chain/max_state", json!(22), "23 state bits"),
        ("/chain/steps/1/lanes", json!(0), "lane count"),
        ("/chain/steps/1/lanes", json!(10000000), "workload"),
        (
            "/chain/steps/1/component",
            json!("x](){"),
            "library.component",
        ),
        ("/chain/steps/1/name", json!("spill"), "unique name"),
        ("/chain/steps", json!([]), "explicit step"),
    ] {
        let mut spec = old.clone();
        *spec.pointer_mut(field).unwrap() = bad;
        t.spec(&spec);
        t.run("plan", "", error);
        t.run("emit", "", error);
    }
    let mut crossing = t.load("frame/cross");
    crossing["chain"]["steps"].as_array_mut().unwrap().pop();
    t.spec(&crossing);
    t.run("emit", "", "crossing");
}

#[test]
fn grouped_inputs_keep_a_single_lane_and_odd_wide_lane_layouts() {
    let t = Trial::new("layout");
    let mut spec = t.load("frame/lanes");
    for (lanes, width) in [(1, 1), (1, 129), (3, 8), (5, 129)] {
        let storage = (width + 2) * lanes;
        spec["chain"]["width"] = json!(width);
        spec["chain"]["steps"][0]["max_state"] = json!(storage);
        spec["chain"]["steps"][1]["max_state"] = json!(lanes + 1);
        spec["chain"]["steps"][1]["lanes"] = json!(lanes);
        spec["chain"]["max_state"] = json!(storage + lanes + 1);
        t.spec(&spec);
        let report = t.check(&t.emit());
        let stages = &report["chain"]["steps"];
        assert_eq!(stages[0]["instances"].as_array().unwrap().len(), lanes);
        assert_eq!(stages[0]["state_bits"], storage);
    }
}

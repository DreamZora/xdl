//! Check the bundle against the ordinary CLI, not a second RTL emitter.
use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const TOP: &str =
    "module top[W:pos=4](in clk:clock,in rst:bit,in step_en:bit,in d:uint[W],out q:uint[W]) {
    sync rising(clk) reset high(rst) {
        inst unit = delay[W=W](clk=clk,rst=rst,d=d)
        drive q=unit.q
    }
    verify rising(clk) before reset high(rst) {
        assert pipeline: q == past(d,1) when step_en
        assert internal: q == unit.q
        cover seen: q == 3
        assert timing_bound: step_en when step_en within 1
    }
    verify rising(clk) after reset high(rst) {
        assert saved: q == d
    }
}";
const CHILD: &str = "module delay[W:pos=4](in clk:clock,in rst:bit,in d:uint[W],out q:uint[W]) {
    sync rising(clk) reset high(rst) { reg word:uint[W]=0 next word=d drive q=word }
    verify rising(clk) before reset high(rst) { assert child_check: q == past(d,1) }
}";

struct Work(PathBuf);
impl Work {
    fn new(case: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi export {} {case}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let w = Work(dir);
        w.write("top.xum", TOP);
        w.write("delay.xum", CHILD);
        w.write("fixture.v", "module tb; initial $finish; endmodule\n");
        w
    }

    fn write(&self, name: &str, text: &str) {
        fs::write(self.0.join(name), text).unwrap();
    }

    fn read(&self, name: &str) -> String {
        fs::read_to_string(self.0.join(name)).unwrap()
    }

    fn cli(&self, args: &str, error: Option<&str>) -> String {
        let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .env_clear()
            .args(args.split_whitespace())
            .output()
            .unwrap();
        let err = String::from_utf8(out.stderr).unwrap();
        if let Some(code) = error {
            assert!(
                !out.status.success() && err.contains(code) && out.stdout.is_empty(),
                "{args}: {err}"
            );
            err
        } else {
            assert!(out.status.success(), "{args}: {err}");
            String::from_utf8(out.stdout).unwrap()
        }
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap()
    }
}

#[test]
fn fixed_export_binds_both_dialects_to_the_real_specialization() {
    let w = Work::new("dialects");
    let args = "top.xum --lib delay.xum -P W=9";
    for format in ["v", "sv"] {
        let cmd = format!(
            "export {args} --out {format} --format {format} --example fixture.v --require pipeline"
        );
        let report = w.cli(&cmd, None);
        assert_eq!(report, w.read(&format!("{format}/manifest.json")));
        let manifest: Value = serde_json::from_str(&report).unwrap();
        assert_eq!(manifest["top"], "top");
        assert_eq!(manifest["signature"]["parameters"]["W"], 9);
        assert_eq!(manifest["signature"]["outputs"]["q"]["width"], 9);
        assert_eq!(manifest["signature"]["domains"]["default"]["clock"], "clk");
        assert_eq!(
            manifest["compile_order"],
            json!([format!("design.{format}")])
        );
        assert_eq!(manifest["definitions"][1], "top");
        assert_eq!(
            w.read(&format!("{format}/design.{format}")),
            w.cli(&format!("{args} --emit {format}"), None)
        );
        assert_eq!(
            w.read(&format!("{format}/map.json")),
            w.cli(&format!("{args} --emit map"), None)
        );
        assert_eq!(w.read(&format!("{format}/example.v")), w.read("fixture.v"));
        let checks = &manifest["verification"];
        assert_eq!(checks["execution"], "not_run");
        assert_eq!(checks["status"], "partial");
        let rules = checks["rules"].as_array().unwrap();
        assert_eq!(rules.len(), 6);
        for rule in rules {
            if rule["name"] == "pipeline" {
                assert_eq!(rule["module"], "XumiCheck_pipeline");
            } else {
                assert_eq!(rule["status"], "unsupported");
                assert!(rule["reason"].is_string());
            }
        }
        assert_eq!(report, w.cli(&format!("{cmd} --check"), None));
        w.cli(&cmd, Some("E_OUTPUT"));
    }
}

#[test]
fn missing_required_checks_fail_before_publication() {
    let w = Work::new("rules");
    let export = "export top.xum --lib delay.xum --format v --out kit";
    for name in [
        "child_check",
        "internal",
        "seen",
        "timing_bound",
        "saved",
        "typo",
    ] {
        let diagnostic = w.cli(&format!("{export} --require {name}"), Some("E_EXPORT_RULE"));
        assert!(diagnostic.contains(name));
        assert!(!w.0.join("kit").exists());
    }
    w.cli(&format!("{export} --require pipeline"), None);
}

#[test]
fn stale_checks_are_read_only_and_never_trust_the_delivered_manifest() {
    let w = Work::new("stale");
    let cmd = "export delay.xum --out kit --format sv";
    w.cli(cmd, None);
    let check = format!("{cmd} --check");
    for file in [
        "manifest.json",
        "map.json",
        "checks.v",
        "design.sv",
        "SHA256SUMS",
    ] {
        let path = format!("kit/{file}");
        let original = w.read(&path);
        w.write(&path, "changed");
        w.cli(check.as_str(), Some("E_STALE"));
        assert_eq!(w.read(&path), "changed");
        w.write(&path, &original);
    }
    w.write("kit/other.v", "old");
    w.cli(&check, Some("E_STALE"));
    fs::remove_file(w.0.join("kit/other.v")).unwrap();
    w.cli(&format!("{check} -P W=3"), Some("E_STALE"));
    w.cli(&check, None);
}

#[test]
fn symbolic_mode_cannot_mix_fixed_inputs_or_reuse_a_fixed_map() {
    let w = Work::new("symbolic");
    w.write(
        "blink.xum",
        include_str!("../examples/blink/compare/Blink.xum"),
    );
    let base = "export blink.xum --out ip --parametric --format";
    for flags in ["v", "sv -P CLK_HZ=12", "sv --require toggles"] {
        w.cli(&format!("{base} {flags}"), Some("E_PARAMETRIC"));
        assert!(!w.0.join("ip").exists());
    }
    #[cfg(all(feature = "named-data", feature = "static-generate"))]
    {
        let report = w.cli(&format!("{base} sv"), None);
        let manifest: Value = serde_json::from_str(&report).unwrap();
        assert_eq!(manifest["signature_scope"], "default");
        assert_eq!(manifest["parameters_file"], "params.json");
        let map: Value = serde_json::from_str(&w.read("ip/map.json")).unwrap();
        assert_eq!(map["format"], "xumi-parametric-map-v1");
        assert_eq!(
            map["lines"].as_array().unwrap().len(),
            w.read("ip/design.sv").lines().count()
        );
        w.cli(
            "export blink.xum --out ip --format sv --check",
            Some("E_STALE"),
        );
        w.cli(&format!("{base} sv --check"), None);
    }
}

//! Verify the consumer contract, including rejection without publishing a kit.
//! The downstream hardware checks are in experiments/stage180.
#![cfg(all(feature = "named-data", feature = "static-generate"))]

use serde_json::{json, Value};
use std::{fs, path::PathBuf, process::Command};

const TOP: &str = "module sampler[W:pos=4,D:pos=1,MASK:nat=3](
    in clk:clock, in rst_n:bit, in run:bit, in flush:bit,
    in d:uint[W], out q:uint[W]
) @verified(W == 4) {
    sync rising(clk) reset low(rst_n) {
        reg saved:uint[W]=0
        next saved=run ? d : saved
        drive q=saved
    }
    verify rising(clk) before reset low(rst_n) enable(run) cancel(flush) {
        assert pipeline: q == past(d,D) when run
        assert held: stable(q) when !past(run,1)
        assert short: run | past(run,1)
        assert masked: q != MASK
        assert internal: saved == q
        assert response: run when run within 1
        cover seen: run
    }
    verify rising(clk) after reset low(rst_n) {
        assert committed: q == d when run
    }
}";

struct Project(PathBuf);

impl Project {
    fn create(label: &str, source: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xumi-check-{label}-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        fs::write(root.join("sampler.xum"), source).unwrap();
        Self(root)
    }

    fn export(&self, rule: &str, pass: bool) -> Value {
        let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .env_clear()
            .current_dir(&self.0)
            .args([
                "export",
                "sampler.xum",
                "--format",
                "sv",
                "--parametric",
                "--out",
                "kit",
                "--require",
                rule,
            ])
            .output()
            .unwrap();
        let error = String::from_utf8(output.stderr).unwrap();
        assert_eq!(output.status.success(), pass, "{rule}: {error}");
        if !pass {
            assert!(
                error.contains("E_EXPORT_RULE") && error.contains(rule),
                "{error}"
            );
            assert!(output.stdout.is_empty() && !self.0.join("kit").exists());
            return Value::Null;
        }
        serde_json::from_slice(&output.stdout).unwrap()
    }
}

impl Drop for Project {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn only_supported_port_assertions_are_delivered_with_symbolic_ranges() {
    let project = Project::create("partial", TOP);
    for rule in ["internal", "response", "seen", "committed", "missing"] {
        project.export(rule, false);
    }
    let manifest = project.export("pipeline", true);
    let report = &manifest["verification"];
    assert_eq!(report["execution"], "not_run");
    assert_eq!(report["status"], "partial");
    assert_eq!(report["required"], json!(["pipeline"]));
    assert_eq!(report["file"], "checks.sv");
    assert_eq!(manifest["compile_order"], json!(["design.sv"]));
    let checks = fs::read_to_string(project.0.join("kit/checks.sv")).unwrap();
    let design = fs::read_to_string(project.0.join("kit/design.sv")).unwrap();
    assert!(!design.contains("xumi_hit"));
    assert!(!checks.contains("N_UNVERIFIED_PARAMS"));
    let rules = report["rules"].as_array().unwrap();
    assert_eq!(rules.len(), 8);
    let mut line = 1;
    for row in rules {
        let name = row["name"].as_str().unwrap();
        assert_eq!(row["definition"], "sampler");
        if matches!(name, "pipeline" | "held" | "short" | "masked") {
            assert_eq!(row["status"], "exported");
            let module = format!("XumiCheck_{name}");
            assert_eq!(row["module"], module);
            assert_eq!(row["first_line"], line);
            let last = row["last_line"].as_u64().unwrap() as usize;
            let text = checks
                .lines()
                .skip(line - 1)
                .take(last - line + 1)
                .collect::<Vec<_>>()
                .join("\n");
            assert!(text.starts_with(&format!("module {module} #(")));
            assert!(text.contains("parameter W") && text.contains("parameter D"));
            assert!(text.contains("!rst_n || flush") && text.contains("&& run"));
            match name {
                "pipeline" => assert!(text.contains("$unsigned(D)") && text.contains("4096")),
                "masked" => assert!(
                    text.contains("$unsigned(MASK)") && text.contains("XUMI_INVALID_CONSTANT_FIT")
                ),
                "held" => assert!(text.contains("xumi$age") && text.contains("xumi$past")),
                _ => assert!(text.contains("|| (1'b1 && (run))")),
            }
            line = last + 1;
        } else {
            assert_eq!(row["status"], "unsupported");
            assert!(row["module"].is_null() && row["reason"].is_string());
        }
    }
    assert_eq!(line, checks.lines().count() + 1);
}

#[test]
fn monitor_pin_collision_is_rejected_before_publication() {
    let project = Project::create("collision", &TOP.replace("run", "xumi_hit"));
    project.export("pipeline", false);
}

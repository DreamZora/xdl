//! Direct CLI tests. Only the Xumi process is needed here. The separate
//! stage55eda experiment checks the actual HDL implementation and synthesis.
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

#[path = "fixtures/bank.rs"]
mod bank;

struct Bank(PathBuf);

impl Bank {
    fn new(label: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("xumi bind {label} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let source = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/stage54bind");
        fs::copy(source.join("Bank.xum"), dir.join("Bank.xum")).unwrap();
        bank::copy_package(&source, &dir.join("package"));
        Self(dir)
    }

    fn cmd(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0)
            .env_clear()
            .env("PATH", "/nonexistent")
            .args(["Bank.xum", "--extension", "package"]);
        cmd
    }

    fn run(&self, args: &[&str]) -> String {
        let result = self.cmd().args(args).output().unwrap();
        assert!(
            result.status.success(),
            "{args:?}: {}",
            String::from_utf8_lossy(&result.stderr)
        );
        String::from_utf8(result.stdout).unwrap()
    }

    fn manifest(&self) -> PathBuf {
        self.0.join("package/package.toml")
    }

    fn reject(&self, args: &[&str], code: &str) -> String {
        let Output {
            status,
            stdout,
            stderr,
        } = self.cmd().args(args).output().unwrap();
        let text = String::from_utf8(stderr).unwrap();
        assert!(
            !status.success()
                && stdout.is_empty()
                && text.contains(code)
                && !text.contains("panicked"),
            "{args:?}: {text}"
        );
        text
    }
}

impl Drop for Bank {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn a_physical_request_preserves_the_logical_rtl_diagnostic() {
    let bank = Bank::new("target_error");
    fs::write(
        bank.0.join("Bank.xum"),
        include_str!("../examples/clocks/both.xum"),
    )
    .unwrap();
    let expected = bank.reject(&["--emit", "sv"], "Bank.xum:4:10: E_TARGET:");
    for request in [
        ["--emit", "binding"],
        ["--emit", "v"],
        ["--emit", "sv"],
        ["--events", "-"],
    ] {
        let actual = bank.reject(&["--device", "lab", request[0], request[1]], "E_TARGET");
        assert_eq!(actual, expected);
    }
}

#[cfg(not(feature = "full-product"))]
#[test]
fn the_original_package_requires_full_product() {
    let sample = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/stage54bind");
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(sample)
        .args([
            "Bank.xum",
            "--extension",
            "local",
            "--device",
            "lab",
            "--emit",
            "binding",
        ])
        .output()
        .unwrap();
    assert_eq!(result.status.code(), Some(1));
    assert!(result.stdout.is_empty());
    let reason = String::from_utf8(result.stderr).unwrap();
    for expected in ["Multiply.xum", "E_CALL", "umul/2"] {
        assert!(reason.contains(expected), "{reason}");
    }
}

#[test]
fn opt_in_physical_views_match_report_and_share_the_logical_state_machine() {
    let bank = Bank::new("views");
    let ordinary = bank.run(&["--emit", "v"]);
    assert!(!ordinary.contains("LabReg"));
    let report: Value =
        serde_json::from_str(&bank.run(&["--device", "lab", "--emit", "binding"])).unwrap();
    assert_eq!(report["physical_verification"], "not_run");
    let sites = &report["instances"];
    assert_eq!(sites.as_object().unwrap().len(), 3);
    let left = &sites["Bank.left.stage"];
    let right = &sites["Bank.right.stage"];
    assert_eq!(left["definition"], right["definition"]);
    assert_ne!(left["physical"], right["physical"]);
    assert_eq!(left["clock"]["root_port"], "clk");
    for (lang, field) in [("sv", "sv_line"), ("v", "rtl_line")] {
        let rtl = bank.run(&["--device", "lab", "--emit", lang]);
        let line = left[field].as_u64().unwrap() as usize;
        let physical = rtl.lines().nth(line - 1).unwrap();
        assert!(physical.contains("LabReg physical(") && physical.contains("// xumi:"));
        let hash = Sha256::digest(&rtl)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>();
        assert_eq!(report["sha256"][format!("bound.{lang}")], hash);
        let bare = bank.run(&["--device", "lab", "--emit", lang, "--no-source-comments"]);
        assert!(bare.contains("LabReg physical(") && !bare.contains("xumi:"));
        assert_eq!(
            rtl,
            bank.run(&[
                "--device",
                "lab",
                "--select",
                "local.cells.reg",
                "--emit",
                lang
            ])
        );
    }
    assert_eq!(ordinary, bank.run(&["--emit", "v"]));
}

#[test]
fn logical_and_bound_connections_locate_each_port_in_each_rendering() {
    fn points_to(rtl: &str, span: &Value, name: &str) -> bool {
        let offset = |key: &str| span[key].as_u64().unwrap() as usize - 1;
        rtl.lines()
            .nth(offset("line"))
            .and_then(|s| s.get(offset("column")..offset("end_column")))
            == Some(name)
    }
    let bank = Bank::new("locate");
    for options in [&[][..], &["--no-source-comments"][..]] {
        let output = |kind, device| {
            let mut args = vec!["--emit", kind];
            if device {
                args.extend(["--device", "lab"]);
            }
            args.extend(options);
            bank.run(&args)
        };
        let report: Value = serde_json::from_str(&output("binding", true)).unwrap();
        for lang in ["v", "sv"] {
            let model = output(lang, false);
            let bound = output(lang, true);
            for site in report["instances"].as_object().unwrap().values() {
                let original = site["connections"].as_object().unwrap();
                let emitted = site["bound_connections"].as_object().unwrap();
                assert_eq!(original.len(), emitted.len());
                for (name, span) in original {
                    let token = span[lang]["name"].as_str().unwrap();
                    assert!(points_to(&model, &span[lang], token));
                    assert_eq!(emitted[name][lang]["name"], token);
                    assert!(points_to(&bound, &emitted[name][lang], token));
                }
            }
            // Reusing the model row after replacing the leaf would miss this pin.
            let site = &report["instances"]["Bank.right.stage"];
            assert!(!points_to(
                &bound,
                &site["connections"]["data"][lang],
                "data"
            ));
            assert_eq!(
                site["bound_connections"],
                report["instances"]["Bank.left.stage"]["bound_connections"]
            );
        }
    }
}

#[test]
fn ambiguity_requires_an_explicit_applicable_choice() {
    let bank = Bank::new("choices");
    let path = bank.manifest();
    let mut text = fs::read_to_string(&path).unwrap();
    let duplicate = text
        [text.find("[bindings.reg]").unwrap()..text.find("[bindings.gate]").unwrap()]
        .replace("bindings.reg", "bindings.alt")
        .replace("LabReg", "AltReg");
    text.push_str(&format!("\n{duplicate}"));
    fs::write(path, text).unwrap();
    let message = bank.reject(&["--device", "lab"], "E_SELECT");
    for token in [
        "local.cells.alt",
        "local.cells.reg",
        "Bank.left.stage",
        "Bank.right.stage",
    ] {
        assert!(message.contains(token), "{message}");
    }
    bank.reject(
        &[
            "--device",
            "lab",
            "--select",
            "local.cells.alt",
            "--select",
            "local.cells.reg",
        ],
        "E_SELECT",
    );
    assert!(bank
        .run(&["--device", "lab", "--select", "local.cells.alt"])
        .contains("AltReg physical("));
    bank.reject(
        &[
            "--device",
            "lab",
            "--select",
            "local.cells.reg",
            "--select",
            "other.impl",
        ],
        "E_SELECT",
    );
    bank.reject(
        &[
            "--device",
            "lab",
            "--select",
            "local.cells.reg",
            "--select",
            "local.cells.reg",
        ],
        "E_SELECT",
    );
    bank.reject(&["--device", "wrong"], "E_SELECT");
}

#[test]
fn declarations_cannot_override_elaborated_behavior_or_silently_emit_generic_gates() {
    let bank = Bank::new("behavior");
    let path = bank.manifest();
    let text = fs::read_to_string(&path).unwrap();
    for (before, after, code) in [
        ("latency = 1", "latency = 2", "E_CONTRACT"),
        ("state_bits = 1", "state_bits = 2", "E_CONTRACT"),
        ("rising", "falling", "E_CONTRACT"),
        ("reset_value = 0", "reset_value = 1", "E_CONTRACT"),
        ("polarity = \"high\"", "polarity = \"low\"", "E_CONTRACT"),
        ("y = [\"flags\"]", "y = []", "E_CONTRACT"),
        ("W = 2", "W = 3", "E_SELECT"),
        ("D = \"data\"", "D = \"enable\"", "E_PIN"),
        ("cell = \"LabReg\"", "cell = \"Bank\"", "E_PIN"),
    ] {
        assert!(text.contains(before));
        fs::write(&path, text.replacen(before, after, 1)).unwrap();
        bank.reject(&["--device", "lab", "--sim", "-"], code);
        bank.reject(&["--device", "lab", "--emit", "sv"], code);
    }
    fs::write(&path, text).unwrap();
    for kind in [
        "map",
        "netmap",
        "gates",
        "rtlil",
        "ir",
        "timing",
        "sources",
        "source-graph",
        "extension-lock",
    ] {
        bank.reject(&["--device", "lab", "--emit", kind], "E_SELECT");
    }
    bank.reject(&["--emit", "binding"], "E_SELECT");
    bank.reject(&["--select", "local.cells.reg"], "E_SELECT");
    bank.reject(&["--device", "lab", "--sim-rtl"], "E_SELECT");
}

#[test]
fn dormant_inputs_and_lock_are_never_writable_outputs() {
    let bank = Bank::new("lock");
    let model = bank.0.join("package/LabReg.v");
    let text = fs::read(&model).unwrap();
    bank.run(&["--emit", "extension-lock", "-o", "lock.json"]);
    let args = ["--extension-lock", "lock.json", "--emit", "v"];
    let first = bank.run(&args);
    bank.reject(
        &["--extension-lock", "lock.json", "-o", "lock.json"],
        "E_LOCK",
    );
    bank.reject(&["-o", "package/package.toml"], "E_EXTENSION");
    bank.reject(&["-o", "package/LabReg.v"], "E_EXTENSION");
    assert_eq!(fs::read(&model).unwrap(), text);
    fs::write(&model, b"changed").unwrap();
    bank.reject(&args, "E_LOCK");
    fs::write(&model, text).unwrap();
    assert_eq!(first, bank.run(&args));
}

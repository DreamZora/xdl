//! Exercise source and model provenance without requiring an EDA installation.
#[path = "fixtures/bank.rs"]
mod bank;

use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};

fn digest(data: &[u8]) -> String {
    Sha256::digest(data)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

struct Bank(PathBuf);

impl Bank {
    fn new(label: &str) -> Self {
        let dir =
            std::env::temp_dir().join(format!("xumi native bind {label} {}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let example = Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/stage54bind");
        fs::copy(example.join("Bank.xum"), dir.join("Bank.xum")).unwrap();
        bank::copy_package(&example, &dir.join("local"));
        Self(dir)
    }

    fn cli(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0).env_clear().env("PATH", "/missing");
        cmd
    }

    fn bind(&self, args: &[&str]) -> Output {
        self.cli()
            .args([
                "bind",
                "Bank.xum",
                "--extension",
                "local",
                "--device",
                "lab",
                "--out",
                "new files",
            ])
            .args(args)
            .output()
            .unwrap()
    }

    fn reject(&self, args: &[&str], code: &str) {
        let result = self.bind(args);
        let err = String::from_utf8(result.stderr).unwrap();
        assert_eq!(result.status.code(), Some(1), "{err}");
        assert!(result.stdout.is_empty() && err.contains(code), "{err}");
    }
}

impl Drop for Bank {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn bundle_preserves_both_logical_and_physical_outputs() {
    let bank = Bank::new("bundle");
    let result = bank.bind(&["--select", "local.cells.reg"]);
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let out = bank.0.join("new files");
    let record = fs::read(out.join("binding.json")).unwrap();
    let report: Value = serde_json::from_slice(&record).unwrap();
    let base = |args: &[&str]| {
        let built = bank
            .cli()
            .args(["Bank.xum", "--extension", "local"])
            .args(args)
            .output()
            .unwrap();
        assert!(built.status.success());
        built.stdout
    };
    let original: Value =
        serde_json::from_slice(&base(&["--device", "lab", "--emit", "binding"])).unwrap();
    assert_eq!(original["format"], "xumi-cell-bindings-v1");
    assert_eq!(report["format"], "xumi-physical-bind-v1");
    assert_eq!(report["physical_verification"], "not_run");
    for field in ["lock", "instances", "sources"] {
        assert_eq!(report[field], original[field]);
    }
    for (lang, hashes) in [("v", "sha256"), ("sv", "sv_sha256")] {
        for (stem, args) in [
            ("model", vec!["--emit", lang]),
            ("bound", vec!["--emit", lang, "--device", "lab"]),
        ] {
            let name = format!("{stem}.{lang}");
            let bytes = fs::read(out.join(&name)).unwrap();
            assert_eq!(bytes, base(&args));
            assert_eq!(report[hashes][&name], digest(&bytes));
        }
    }
    bank.reject(&[], "E_OUTPUT");
    assert_eq!(fs::read(out.join("binding.json")).unwrap(), record);
}

#[test]
fn external_model_is_required_and_checked_even_without_simulation() {
    let bank = Bank::new("external");
    let path = bank.0.join("local/package.toml");
    let input = bank.0.join("outside model.v");
    fs::rename(bank.0.join("local/LabReg.v"), &input).unwrap();
    let data = fs::read(&input).unwrap();
    let hash = digest(&data);
    let manifest = fs::read_to_string(&path)
        .unwrap()
        .replace("reg_model = \"LabReg.v\"\n", "")
        .replace(
            "model = \"reg_model\"",
            &format!("model_sha256 = \"{hash}\""),
        );
    fs::write(path, manifest).unwrap();
    let model = "local.cells.reg=outside model.v";
    bank.reject(&[], "E_MODEL");
    bank.reject(&["--model", model, "--verify"], "E_SIM");
    bank.reject(&["--model", model, "--model", model], "E_MODEL");
    bank.reject(&["--model", model, "--model", "extra=model.v"], "E_MODEL");
    fs::write(&input, "changed").unwrap();
    bank.reject(&["--model", model], "changed model");
    let out = bank.0.join("new files");
    assert!(!out.exists());
    fs::write(&input, &data).unwrap();
    let result = bank.bind(&["--model", model]);
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let report: Value =
        serde_json::from_slice(&fs::read(out.join("binding.json")).unwrap()).unwrap();
    let id = report["instances"]["Bank.left.stage"]["definition"]
        .as_str()
        .unwrap();
    let selected = &report["definitions"][id]["model"];
    assert_eq!(selected["sha256"], hash);
    assert_eq!(
        fs::read(out.join(selected["file"].as_str().unwrap())).unwrap(),
        data
    );
}

//! Negative tests do not require EDA tools. The real mapping consumes the same
//! profile with independently instantiated, signed full products.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

const TARGET: &str = include_str!("../experiments/stage52mapping/up5k.toml");

struct Work(PathBuf);

impl Work {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "xumi mapping {} {}",
            std::process::id(),
            std::thread::current().name().unwrap()
        ));
        fs::create_dir(&path).unwrap();
        fs::write(path.join("profile.toml"), TARGET).unwrap();
        fs::write(
            path.join("child.xum"),
            "module Child(in x:uint[8],in y:uint[8],out z:uint[16]) {drive z=smul(x,y)}",
        )
        .unwrap();
        fs::write(path.join("top.xum"),
            "module Top(in a:uint[8],in b:uint[8],in c:uint[8],out u:uint[16],out v:uint[16]) {\n\
             inst left = Child(x=a,y=b) inst right = Child(x=b,y=c) drive u=left.z drive v=right.z }").unwrap();
        Self(path)
    }

    fn command(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&self.0).args([
            "mapping",
            "top.xum",
            "--lib",
            "child.xum",
            "--target",
            "profile.toml",
            "--require",
            "product",
            "--out",
            "output dir",
        ]);
        cmd
    }

    fn reject(&self, out: Output, expected: &str) {
        assert_eq!(out.status.code(), Some(1), "{out:?}");
        assert!(out.stdout.is_empty());
        let err = String::from_utf8_lossy(&out.stderr);
        assert!(
            err.starts_with("E_MAPPING:") && err.contains(expected),
            "{err}"
        );
        assert!(!self.0.join("output dir").exists());
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn reject_unsafe_profiles_and_unsupported_uses_before_tool_launch() {
    let work = Work::new();
    work.reject(work.command().output().unwrap(), "missing --yosys");
    let mut cmd = work.command();
    cmd.args(["--yosys", "absent-yosys", "--abc", "absent-abc"]);
    for (from, to, reason) in [
        ("synth_ice40", "synth_ice40; clean", "synthesis pass"),
        ("-dsp", "-top", "invalid product option"),
        ("B_SIGNED", "A_SIGNED", "sign parameters"),
        ("8, 8", "8, 0", "shapes"),
        ("8, 8", "7, 8", "child.xum:1:"),
        ("smul", "umul", "unsupported product smul"),
    ] {
        fs::write(work.0.join("profile.toml"), TARGET.replace(from, to)).unwrap();
        work.reject(cmd.output().unwrap(), reason);
    }
    let profile = TARGET.replace("version = 1","version = 2")+
        "\n[capabilities.product.lowering]\nbefore='coarse'\nmaps=['+/../outside.v']\ndefines=[]\n";
    fs::write(work.0.join("profile.toml"), profile).unwrap();
    work.reject(cmd.output().unwrap(), "lowering");
    fs::write(work.0.join("profile.toml"), TARGET).unwrap();
    work.reject(cmd.output().unwrap(), "absent-yosys");
    work.reject(
        cmd.args(["--require", "ram"]).output().unwrap(),
        "lacks capability ram",
    );
}

#[test]
#[ignore = "set XUMI_YOSYS and XUMI_ABC to explicit tool paths"]
fn check_distinct_instances_of_one_signed_product() {
    let work = Work::new();
    let mut cmd = work.command();
    for (arg, var) in [("--yosys", "XUMI_YOSYS"), ("--abc", "XUMI_ABC")] {
        cmd.arg(arg).arg(
            PathBuf::from(std::env::var_os(var).unwrap())
                .canonicalize()
                .unwrap(),
        );
    }
    let out = cmd.output().unwrap();
    assert!(out.status.success(), "{out:?}");
    let report: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(report["cells"]["SB_MAC16"], 2);
    assert_eq!(report["matches"]["product"].as_object().unwrap().len(), 2);
    let rows = report["operations"]["product"].as_array().unwrap();
    assert_eq!(rows.len(), 2);
    for path in ["Top.left", "Top.right"] {
        assert!(rows
            .iter()
            .any(|r| r["instance"] == path && r["source"] == "child.xum" && r["op"] == "smul"));
    }
}

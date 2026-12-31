//! Export checks need neither a tool search path nor Liberty models.
use serde_json::Value;
use std::fs;
use std::path::PathBuf;
use std::process::Command;

fn timing(args: &[&str], code: i32) -> Value {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .args(args)
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(code), "{output:?}");
    serde_json::from_slice(if code == 0 {
        &output.stdout
    } else {
        &output.stderr
    })
    .unwrap()
}

struct Archive(PathBuf);
impl Drop for Archive {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn single_clock_export_preserves_the_canonical_per_bit_sdc() {
    let archive =
        Archive(std::env::temp_dir().join(format!("xumi timing check {}", std::process::id())));
    fs::create_dir(&archive.0).unwrap();
    let dir = archive.0.to_str().unwrap();
    let summary = timing(
        &[
            "timing",
            "examples/stage10/xumi.toml",
            "--export-only",
            "--out",
            dir,
        ],
        0,
    );
    assert_eq!(summary["status"], "not_run");
    let sdc = archive.0.join("design.sdc");
    let text = fs::read_to_string(&sdc).unwrap();
    assert_eq!(text.lines().count(), 29);
    assert!(
        text.starts_with("create_clock -name clk -period 10 -waveform {0 5} [get_ports {clk}]\n")
    );
    for (port, width, direction, min, max) in [
        ("lhs", 4, "input", "0.1", "0.2"),
        ("rhs", 4, "input", "0.1", "0.2"),
        ("sum", 5, "output", "-0.05", "0.15"),
    ] {
        for bit in 0..width {
            for (mode, value) in [("min", min), ("max", max)] {
                let expected=format!("set_{direction}_delay -clock clk -{mode} {value} [get_ports {{{port}[{bit}]}}]");
                assert!(text.lines().any(|line| line == expected), "{expected}");
            }
        }
    }
    assert!(text.ends_with("set_load 0.05 [get_ports {sum[0] sum[1] sum[2] sum[3] sum[4]}]\n"));
    fs::write(&sdc, "exit 0\n").unwrap();
    let rejected = timing(
        &[
            "timing",
            "examples/stage10/xumi.toml",
            "--export-only",
            "--out",
            dir,
            "--check-sdc",
            sdc.to_str().unwrap(),
        ],
        2,
    );
    assert_eq!(rejected["code"], "E_SDC");
    assert_eq!(fs::read_to_string(&sdc).unwrap(), "exit 0\n");
    fs::write(sdc, text).unwrap();
    let verify = timing(
        &[
            "timing",
            "examples/stage10/xumi.toml",
            "--export-only",
            "--verify-report",
            archive.0.join("report.json").to_str().unwrap(),
        ],
        0,
    );
    assert_eq!(verify["verified"], true);
}

#[test]
fn no_implicit_clock_relations_or_external_tool_paths() {
    let report = timing(
        &[
            "timing",
            "examples/stage10/PipeAdd.xum",
            "--target",
            "examples/stage10/xumi.toml",
            "--timing",
            "examples/stage10/p10.xumt",
            "--export-only",
            "--out",
            "unused",
        ],
        2,
    );
    assert_eq!(report["code"], "E_BUDGET");
    assert!(report["error"].as_str().unwrap().contains("lhs"));
    let report = timing(
        &[
            "timing",
            "examples/clocks/level.xum",
            "--target",
            "examples/stage10/xumi.toml",
            "--timing",
            "experiments/stage24/generated.xumt",
            "--export-only",
            "--out",
            "unused",
        ],
        2,
    );
    assert_eq!(report["code"], "E_CLOCK");
    let report = timing(
        &[
            "clockpaths",
            "examples/clocks/level.xum",
            "--target",
            "examples/stage10/xumi.toml",
            "--relation",
            "experiments/stage24/generated.toml",
            "--liberty",
            "models",
            "--out",
            "unused",
        ],
        2,
    );
    assert_eq!(report["code"], "E_INPUT");
    assert!(report["error"].as_str().unwrap().contains("--sta"));
}

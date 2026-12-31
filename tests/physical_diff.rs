//! Public input contract. Real tool runs are in experiments/stage135/recheck.py.
use std::fs;
use std::process::Command;

const CONFIG: &str = "experiments/stage135/hx1k.toml";
const TIMING: &str = "experiments/stage112/ports.xumt";

fn rejected(args: &[&str], expected: &str) {
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .args(args)
        .output()
        .unwrap();
    assert!(!result.status.success());
    assert!(result.stdout.is_empty());
    let err = String::from_utf8(result.stderr).unwrap();
    assert!(err.contains(expected), "{err}");
}

#[test]
fn refuse_to_compare_different_constraints_before_invoking_tools() {
    let root = std::env::temp_dir().join(format!("xumi physical {}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let clocks = root.join("new.xumt");
    let limits = fs::read_to_string(TIMING).unwrap();
    for different in [
        limits.replace("40ns", "20ns"),
        limits.replace("max 0.2ns", "max 0.3ns"),
    ] {
        fs::write(&clocks, different).unwrap();
        rejected(
            &[
                "diff",
                "experiments/stage112/before/try1.xum",
                "experiments/stage112/after/try1.xum",
                "--image",
                "DATA=experiments/stage36a/data.hex",
                "--target",
                CONFIG,
                "--toolchain",
                "not-selected.toml",
                "--physical-out",
                root.to_str().unwrap(),
                "--old",
                "--timing",
                TIMING,
                "--new",
                "--timing",
                clocks.to_str().unwrap(),
            ],
            "E_PHYSICAL_TIMING: different clock or I/O constraints",
        );
    }
    fs::remove_file(clocks).unwrap();
    fs::remove_dir(root).unwrap();
}

#[test]
fn target_selection_does_not_authorize_tool_discovery() {
    rejected(
        &["physical", "check", CONFIG, "--toolchain", "absent.toml"],
        "E_PHYSICAL_CONFIG: absent.toml",
    );
    rejected(
        &[
            "diff",
            "examples/clocks/rising.xum",
            "examples/clocks/rising.xum",
            "--target",
            CONFIG,
        ],
        "--toolchain",
    );
}

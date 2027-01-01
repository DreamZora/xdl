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

#[test]
fn restore_checks_configuration_on_the_supplied_wiring_before_publication() {
    use serde_json::{json, Value};

    // A minimal one-tile layout. Actual device inventories are checked by
    // the boardless task; this test isolates the CLI and one LUT bit.
    let root = std::env::temp_dir().join(format!("xumi restore {}", std::process::id()));
    fs::create_dir(&root).unwrap();
    let layout =
        include_str!("../experiments/stage135/tiles.toml").replace("[56, 160, 16]", "[0, 1, 0]");
    fs::write(root.join("tiles.toml"), layout).unwrap();
    let routed = json!({"modules":{"top":{
        "settings":{"arch.type":"hx1k","arch.package":"tq144","place":"1","route":"1"},
        "netnames":{},
        "cells":{"lut":{
            "type":"ICESTORM_LC","attributes":{"NEXTPNR_BEL":"X1/Y1/lc0"},
            "connections":{"I0":[],"I1":[],"I2":[],"I3":[]},
            "parameters":{"DFF_ENABLE":"0","CARRY_ENABLE":"0","SET_NORESET":"0",
                          "ASYNC_SR":"0","LUT_INIT":"0000000000000001"}
        }}
    }}});
    let graph = root.join("routing.json");
    fs::write(&graph, routed.to_string()).unwrap();
    let blank = format!(
        ".device 1k\n.logic_tile 1 1\n{}",
        ("0".repeat(54) + "\n").repeat(16)
    );
    let mut valid = blank.clone();
    // LUT input 0000 occupies column 36 + offset 4 of row zero.
    let bit = valid.find("\n0").unwrap() + 1 + 36 + 4;
    valid.replace_range(bit..bit + 1, "1");
    fs::write(root.join("source.asc"), &valid).unwrap();
    let decoded = root.join("decoded.asc");
    fs::write(&decoded, &blank).unwrap();
    let output = root.join("restored.json");
    let run = |input: &str, dest: &str| {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&root)
            .env_clear()
            .args([
                "physical",
                "restore",
                "tiles.toml",
                "routing.json",
                "source.asc",
                input,
                "-o",
                dest,
            ])
            .output()
            .unwrap()
    };
    let fail = |input, dest, message: &str| {
        let result = run(input, dest);
        assert_eq!(result.status.code(), Some(1), "{result:?}");
        assert!(result.stdout.is_empty());
        let error = String::from_utf8(result.stderr).unwrap();
        assert!(error.contains(message), "{error}");
    };
    fail("decoded.asc", "restored.json", "bitstream changed tile");
    fail("source.asc", "restored.json", "separate source");
    fs::write(&decoded, valid).unwrap();
    fs::write(&graph, r#"{"modules":{},"modules":{}}"#).unwrap();
    fail("decoded.asc", "restored.json", "duplicate key");
    fs::write(&graph, "not JSON").unwrap();
    fail("decoded.asc", "restored.json", "E_PHYSICAL_BITS");
    let mut stale = routed.clone();
    stale["modules"]["top"]["cells"]["lut"]["parameters"]["LUT_INIT"] = json!("0000000000000000");
    fs::write(&graph, stale.to_string()).unwrap();
    fail("decoded.asc", "restored.json", "LUT address 0");
    fs::write(&graph, routed.to_string()).unwrap();
    fail("decoded.asc", "routing.json", "E_IO");
    assert_eq!(fs::read_to_string(&graph).unwrap(), routed.to_string());
    assert!(!output.exists());

    let result = run("decoded.asc", "restored.json");
    assert!(result.status.success(), "{result:?}");
    let receipt: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(receipt["logic_cells"], 1);
    assert_eq!(receipt["lut_bits"], 16);
    assert_eq!(receipt["routing"], "nextpnr");
    assert_eq!(receipt["independent_routing"], false);
    assert_eq!(receipt["functional_replay"], "not_run");
    assert_eq!(receipt["board"], "not_run");
    fail("decoded.asc", "restored.json", "E_IO");
    assert_eq!(
        serde_json::from_slice::<Value>(&fs::read(output).unwrap()).unwrap(),
        routed
    );
    fs::remove_dir_all(root).unwrap();
}

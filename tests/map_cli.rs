use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::process::{Command, Output, Stdio};

const ADDER: &str = "examples/adder/next.xum";

fn cli(args: &[&str]) -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
    cmd.args(args);
    cmd
}

fn success(output: Output) -> Value {
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    assert!(output.stderr.is_empty());
    serde_json::from_slice(&output.stdout).unwrap()
}

fn failure(output: Output, message: &str) {
    assert_eq!(output.status.code(), Some(1));
    assert!(output.stdout.is_empty());
    let error = String::from_utf8(output.stderr).unwrap();
    assert!(error.contains(message), "{error}");
}

fn session(args: &[&str], request: Value) -> Value {
    let mut child = cli(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    writeln!(child.stdin.take().unwrap(), "{request}").unwrap();
    success(child.wait_with_output().unwrap())
}

#[test]
fn map_with_no_comments_matches_both_sessions() {
    let expected = success(
        cli(&[ADDER, "-P", "W=9", "--emit", "map", "--no-source-comments"])
            .output()
            .unwrap(),
    );
    assert_eq!(expected["format"], "xumi-rtl-map-v1");
    let legacy = session(
        &[ADDER, "--session"],
        json!({
            "emit":"map", "params":{"W":9}, "no_source_comments":true
        }),
    );
    let v1 = session(
        &["--session-v1"],
        json!({
            "version":1, "top":ADDER, "emit":["map"], "params":{"W":9}, "no_source_comments":true
        }),
    );
    assert_eq!(legacy["map"], expected);
    assert_eq!(v1["artifacts"]["map"], expected);
}

#[test]
fn dual_edge_map_obeys_the_same_simulation_opt_in_as_rtl() {
    let args = &["examples/clocks/both.xum", "--emit", "map"];
    failure(cli(args).output().unwrap(), "E_TARGET");
    let map = success(cli(args).arg("--sim-rtl").output().unwrap());
    assert_eq!(map["format"], "xumi-rtl-map-v1");
}

#[test]
fn verification_rejects_missing_repeated_and_conflicting_options_before_io() {
    for options in [
        &["--verify-sv", "file"][..],
        &["--verify-map", "a", "--verify-map", "b"],
        &["--verify-map", "a", "--verify-v", "v", "--verify-v", "v"],
        &["--verify-map", "a", "--emit", "sv"],
        &["--verify-map", "a", "--session"],
        &["--verify-map", "a", "-o", "b"],
        &["--verify-map", "a", "--sim", "-"],
    ] {
        failure(
            cli(&["missing.xum"]).args(options).output().unwrap(),
            "--verify",
        );
    }
}

#[test]
fn verify_saved_map_and_actual_bytes_as_separate_checks() {
    let dir = std::env::temp_dir().join(format!("xumi-map-cli-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let input = dir.join("Adder.xum");
    fs::copy(ADDER, &input).unwrap();
    let run = |args: &[&str]| {
        cli(&["Adder.xum", "--no-source-comments"])
            .current_dir(&dir)
            .args(args)
            .output()
            .unwrap()
    };
    for target in ["map", "sv", "v"] {
        let output = run(&["--emit", target, "-o", target]);
        assert!(output.status.success(), "{output:?}");
    }
    let verify = ["--verify-map", "map"];
    let all = [
        "--verify-map",
        "map",
        "--verify-sv",
        "sv",
        "--verify-v",
        "v",
    ];
    assert_eq!(
        success(run(&all)),
        json!({"ok":true, "top":"Adder", "verified":["map","sv","v"]})
    );
    failure(
        run(&["--verify-map", "map", "--verify-sv", "v"]),
        "E_STALE_RTL",
    );
    failure(run(&["--verify-map", "map", "-P", "W=12"]), "E_STALE_MAP");

    let sv = dir.join("sv");
    let bytes = fs::read(&sv).unwrap();
    fs::write(&sv, &bytes[..bytes.len() - 1]).unwrap();
    failure(run(&all), "found EOF");
    let mut dirty = bytes.clone();
    let line2 = dirty.iter().position(|&b| b == b'\n').unwrap() + 1;
    dirty[line2] = 255;
    fs::write(&sv, dirty).unwrap();
    failure(run(&all), "sv:2:1: E_STALE_RTL");
    assert_eq!(success(run(&verify))["verified"], json!(["map"]));
    fs::write(&sv, bytes).unwrap();

    let path = dir.join("map");
    let mut map: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    map["format"] = json!("invalid");
    fs::write(&path, map.to_string()).unwrap();
    failure(run(&all), "E_STALE_MAP");
    fs::write(&path, "{").unwrap();
    failure(run(&verify), "E_STALE_MAP");
    fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn reject_ambiguous_objects_even_when_the_last_value_matches() {
    let map = std::env::temp_dir().join(format!("xumi-map-keys-{}.json", std::process::id()));
    let args = &[
        "examples/blink/next.xum",
        "-P",
        "CLK_HZ=1237940039285380274899124224",
    ];
    let original = success(cli(args).args(["--emit", "map"]).output().unwrap());
    let verify = |text: &str| {
        fs::write(&map, text).unwrap();
        cli(args).arg("--verify-map").arg(&map).output().unwrap()
    };
    // Move top to the front and escape its key. The large parameter must
    // survive, including when nested in a definition or timing report.
    let mut reordered = original.clone();
    let top = reordered.as_object_mut().unwrap().remove("top").unwrap();
    let valid = format!(r#"{{"\u0074op":{top},{}"#, &reordered.to_string()[1..]);
    assert_eq!(success(verify(&valid))["ok"], true);
    for invalid in [
        valid.replacen('{', r#"{"top":"stale","#, 1),
        valid.replacen(r#""options":{"#, r#""options":{"sim_rtl":true,"#, 1),
        valid.replacen(r#""CLK_HZ":"#, r#""CLK_\u0048Z":0,"CLK_HZ":"#, 1),
    ] {
        assert_eq!(serde_json::from_str::<Value>(&invalid).unwrap(), original);
        failure(verify(&invalid), "duplicate key");
    }
    failure(
        verify(r#"{"x":[{"\u0022":false,"\"":null}]}"#),
        "duplicate key",
    );
    fs::remove_file(map).unwrap();
}

#[test]
fn direct_targets_match_sessions_without_invoking_external_tools() {
    let targets = ["netmap", "rtlil", "gates"];
    let batch = session(
        &["--session-v1"],
        json!({"version":1, "top":ADDER, "emit":targets, "no_source_comments":true}),
    );
    let map = &batch["artifacts"]["netmap"];
    assert_eq!(map["format"], "xumi-netmap-v1");
    assert_eq!(map["outputs"].as_object().unwrap().len(), 4);
    for target in targets {
        let output = cli(&[ADDER, "--emit", target, "--no-source-comments"])
            .env("PATH", "")
            .output()
            .unwrap();
        let expected = if target == "netmap" {
            success(output)
        } else {
            assert!(output.status.success());
            let text = String::from_utf8(output.stdout).unwrap();
            assert!(!text.contains("\\src "));
            assert_eq!(map["outputs"][target]["lines"], text.lines().count());
            json!(text)
        };
        let live = session(
            &[ADDER, "--session"],
            json!({"emit":target,"no_source_comments":true}),
        );
        assert_eq!(live[target], expected);
        assert_eq!(batch["artifacts"][target], expected);
        failure(
            cli(&[ADDER, "--emit", target, "--sim-rtl"])
                .output()
                .unwrap(),
            "--sim-rtl",
        );
        failure(
            cli(&["examples/clocks/both.xum", "--emit", target])
                .output()
                .unwrap(),
            "E_TARGET",
        );
    }
}

#[test]
fn netlist_verification_requires_the_extended_map_and_exact_file() {
    let dir = std::env::temp_dir().join(format!("xumi-netmap-{}", std::process::id()));
    fs::create_dir_all(&dir).unwrap();
    fs::copy(ADDER, dir.join("input.xum")).unwrap();
    let run = |args: &[&str]| {
        cli(&["input.xum"])
            .current_dir(&dir)
            .args(args)
            .output()
            .unwrap()
    };
    for target in ["netmap", "map", "gates", "rtlil"] {
        assert!(run(&["--emit", target, "-o", target]).status.success());
    }
    let args = [
        "--verify-map",
        "netmap",
        "--verify-rtlil",
        "rtlil",
        "--verify-gates",
        "gates",
    ];
    assert_eq!(
        success(run(&args))["verified"],
        json!(["map", "gates", "rtlil"])
    );
    failure(
        run(&["--verify-map", "map", "--verify-gates", "gates"]),
        "E_STALE_MAP",
    );
    failure(
        run(&["--verify-map", "netmap", "--verify-rtlil", "gates"]),
        "E_STALE_RTL",
    );
    failure(
        run(&["--verify-map", "netmap", "--no-source-comments"]),
        "E_STALE_MAP",
    );
    let mut bad: Value = serde_json::from_slice(&fs::read(dir.join("netmap")).unwrap()).unwrap();
    bad["definitions"]["Adder"]["signals"]["a"]["gates"]["line"] = json!(0);
    fs::write(dir.join("netmap"), bad.to_string()).unwrap();
    failure(run(&args), "E_STALE_MAP");
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn combined_requests_are_order_independent_without_merging_the_maps() {
    let input = ["--session-v1"];
    let expected = ["map", "netmap", "sv", "v", "gates", "rtlil"];
    let mut singles = json!({});
    for target in expected {
        let reply = session(&input, json!({"version":1,"top":ADDER,"emit":[target]}));
        singles[target] = reply["artifacts"][target].clone();
    }
    for emit in [
        expected,
        ["gates", "sv", "map", "rtlil", "netmap", "v"],
        ["netmap", "map", "v", "sv", "gates", "rtlil"],
    ] {
        let reply = session(&input, json!({"version":1,"top":ADDER,"emit":emit}));
        assert_eq!(reply["artifacts"], singles);
    }
}

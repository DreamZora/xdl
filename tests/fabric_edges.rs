//! Change only the sampling edge in one live file. Device mode, emitted
//! selector bit and all timing evidence must agree with a new process.
use serde_json::Value;
use std::{
    fs,
    io::{BufRead, BufReader, Write},
    process::{Command, Stdio},
};

const DEVICE: &str = include_str!("../experiments/stage189/edges/device.toml");
const RISE: &str = include_str!("../experiments/stage189/sample/one.xum");
const FALL: &str = include_str!("../experiments/stage189/edges/one.xum");
const PINS: &str = include_str!("../experiments/stage189/sample/pins.json");

#[test]
fn a_live_edge_edit_must_change_the_written_mode_before_reusing_timing() {
    let dir = std::env::temp_dir().join(format!("xumi-edge-edit-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::create_dir(dir.join("part")).unwrap();
    fs::write(dir.join("part/device.toml"), DEVICE).unwrap();
    fs::write(dir.join("pins.json"), PINS).unwrap();
    let cli = || {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_xumi"));
        cmd.current_dir(&dir).env_clear();
        cmd
    };
    let compilation = cli()
        .args(["device", "compile", "part", "--out", "packed"])
        .output()
        .unwrap();
    assert!(
        compilation.status.success(),
        "{}",
        String::from_utf8_lossy(&compilation.stderr)
    );
    fs::remove_dir_all(dir.join("part")).unwrap();
    let mut child = cli()
        .args(["implement", "--session", "--device-data", "packed"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    let mut replies = BufReader::new(child.stdout.take().unwrap()).lines();
    let source = dir.join("one.xum");
    assert_eq!(RISE.replace("pipe = rising", "pipe = falling"), FALL);
    for (step, text, expected) in [(0, RISE, 0x0fu8), (1, FALL, 0x1f), (2, RISE, 0x0f)] {
        fs::write(&source, text).unwrap();
        let hot = format!("hot-{step}");
        let clean = format!("new-{step}");
        let options = [
            "one.xum",
            "--pins",
            "pins.json",
            "--opt",
            "timing-3",
            "--out",
        ];
        let request =
            serde_json::to_string(&[options.as_slice(), &[hot.as_str()]].concat()).unwrap();
        writeln!(input, "{request}").unwrap();
        let report: Value = serde_json::from_str(&replies.next().unwrap().unwrap()).unwrap();
        assert_eq!(report["status"], "ok", "{report}");
        assert_eq!(report["incremental"]["device_index_reused"], step != 0);
        assert_eq!(report["incremental"]["timing"]["reused_paths"], 0);
        assert_eq!(
            fs::read(dir.join(&hot).join("image.bit")).unwrap(),
            [expected]
        );
        let fresh = cli()
            .args(["implement", "--device-data", "packed"])
            .args(options)
            .arg(&clean)
            .output()
            .unwrap();
        assert!(
            fresh.status.success(),
            "{}",
            String::from_utf8_lossy(&fresh.stderr)
        );
        let independent: Value = serde_json::from_slice(&fresh.stdout).unwrap();
        for file in ["image.bit", "circuit.json", "layout.json"] {
            assert_eq!(
                fs::read(dir.join(&hot).join(file)).unwrap(),
                fs::read(dir.join(&clean).join(file)).unwrap(),
                "{step} {file}"
            );
        }
        for field in [
            "constraints",
            "optimization",
            "timing_analysis",
            "resources",
        ] {
            assert_eq!(report[field], independent[field], "{step} {field}");
        }
    }
    drop(input);
    assert!(child.wait().unwrap().success());
    assert!(replies.next().is_none());
    fs::remove_dir_all(dir).unwrap();
}

//! Compare the actual configuration byte with the preregistered physical
//! diagram, independently of the solver's chosen layout and channel report.
use serde_json::{json, Value};
use std::{
    fs,
    path::Path,
    process::{Command, Output},
};
use xumi::fabric::{description::compile, profile::Profile};

const DEVICE: &str = include_str!("../experiments/stage185/channels/device.toml");
const TOP: &str = include_str!("../experiments/stage185/channels/bypass.xum");
const PINS: &str = include_str!("../experiments/stage185/channels/pins.json");

fn implement(root: &Path, data: &str, profile: Profile, dest: &str) -> Output {
    fs::write(root.join("device.toml"), data).unwrap();
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(root)
        .args([
            "implement",
            "bypass.xum",
            "--pins",
            "pins.json",
            "--device-data",
            ".",
            "--opt",
            profile.as_str(),
            "--out",
            dest,
        ])
        .output()
        .unwrap()
}

fn output(byte: u8, input: bool) -> Option<bool> {
    let north = byte & 1 != 0 && byte & 2 != 0;
    let south = byte & 4 != 0 && byte & 8 != 0;
    (north ^ south).then_some(input)
}

fn replay(root: &Path, data: &str, profile: Profile, dest: &str, expected: u8) -> Value {
    let result = implement(root, data, profile, dest);
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    let bytes = fs::read(root.join(dest).join("image.bit")).unwrap();
    assert_eq!(bytes, [expected]);
    let byte = bytes[0];
    for input in [false, true] {
        assert_eq!(output(byte, input), Some(input));
        for bit in 0..4 {
            if byte & (1 << bit) != 0 {
                assert_eq!(output(byte ^ (1 << bit), input), None);
            }
        }
    }
    let report: Value = serde_json::from_slice(&result.stdout).unwrap();
    assert_eq!(report["timing_analysis"]["scenarios"]["status"], "met");
    let optimization = &report["optimization"];
    let candidates = optimization["candidates"].as_array().unwrap();
    assert_eq!(candidates.len(), 2);
    for row in candidates {
        assert_eq!(row["occupied"], json!({"tracks":2}));
        assert_eq!(row["area"], "1/4");
        assert_eq!(row["timing"], "2/25");
    }
    assert_eq!(candidates[0]["score"], candidates[1]["score"]);
    let north = byte & 1 != 0;
    assert_eq!(
        optimization["winner"],
        candidates[usize::from(!north)]["key"]
    );
    assert_eq!(
        optimization["runner_up"],
        candidates[usize::from(north)]["key"]
    );
    report
}

#[test]
fn default_branch_changes_the_tied_winner_without_changing_pool_or_timing() {
    let dir = std::env::temp_dir().join(format!("xumi-channels-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::write(dir.join("bypass.xum"), TOP).unwrap();
    fs::write(dir.join("pins.json"), PINS).unwrap();
    for profile in Profile::ALL {
        let report = replay(&dir, DEVICE, profile, profile.as_str(), 0x0c);
        let opt = &report["optimization"];
        assert_eq!(opt["peak_basis"], "local_channels");
        assert_eq!(opt["decided_by"], "peak");
        let rows = &opt["candidates"];
        for (i, name, peak, used, total) in [
            (0usize, "upper", "2/3", json!({"upper":2,"lower":0}), 5),
            (1usize, "lower", "1/2", json!({"upper":0,"lower":1}), 4),
        ] {
            let channels = &rows[i]["channels"];
            assert_eq!(rows[i]["peak"], peak);
            assert_eq!(channels["used"], used);
            assert_eq!(channels["limiting"], json!([name]));
            assert_eq!(
                channels["coverage"],
                json!({
                    "device_wires":8,"declared_wires":5,"energized_wires":total,"covered_energized_wires":total-3
                })
            );
        }
        assert_eq!(
            report["device_bindings"]["channels"]["upper"]["region"],
            "north"
        );
    }

    let p = Profile::Balanced2;
    let disconnected = DEVICE.replace("bits = 8", "bits = 8\nones = [4]");
    let clear = replay(&dir, &disconnected, p, "disconnected", 0x13);
    let north = &clear["optimization"]["candidates"][0];
    assert_eq!(north["peak"], "1/3");
    assert_eq!(north["channels"]["used"]["upper"], 1);

    let (head, rest) = DEVICE.split_once("[channels.upper]").unwrap();
    let (_, tail) = rest.split_once("[recipe]").unwrap();
    let legacy = format!("{}[recipe]{tail}", head.replace(", \"channels\"", ""));
    let prior = replay(&dir, &legacy, p, "legacy", 0x03);
    assert_eq!(prior["optimization"]["peak_basis"], "legacy_pool");
    assert_eq!(prior["optimization"]["decided_by"], "key");
    assert!(prior["optimization"]["candidates"][0]
        .get("channels")
        .is_none());

    let error = implement(&dir, &DEVICE.replace("tracks=8", "tracks=1"), p, "full");
    assert!(!error.status.success());
    assert!(String::from_utf8_lossy(&error.stderr).contains("pool tracks"));
    assert!(!dir.join("full").exists());
    replay(&dir, DEVICE, p, "restored", 0x0c);
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn channel_definitions_must_resolve_distinct_conductors_in_a_declared_region() {
    for (before, after, reason) in [
        ("capacity = 3", "capacity = 0", "capacity"),
        ("capacity = 3", "capacity = 4", "capacity"),
        ("region = \"north\"", "region = \"other\"", "unknown region"),
        (
            "\"stub\", \"n_spare\"]",
            "\"stub\", \"stub\"]",
            "duplicate wire",
        ),
        (
            "\"stub\", \"n_spare\"]",
            "\"stub\", \"alien\"]",
            "unknown wire",
        ),
    ] {
        let error = compile(&DEVICE.replace(before, after)).unwrap_err();
        assert!(error.contains("upper") && error.contains(reason), "{error}");
    }
    compile(DEVICE).unwrap();
}

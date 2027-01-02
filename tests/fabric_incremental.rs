//! Physical edits through the actual driver. The three-pad byte is read as a
//! truth table and three selectors, independently of the placement report.
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fmt::Write as _,
    fs,
    io::Write as _,
    path::{Path, PathBuf},
    process::{Command, Stdio},
};

const DEVICE: &str = include_str!("../experiments/stage184/description/device.toml");
const PINS: &str = include_str!("../experiments/stage184/description/examples/pins.json");
const XOR: &str = include_str!("../experiments/stage184/description/examples/demo.xum");

fn fixture(name: &str) -> PathBuf {
    let root = std::env::temp_dir().join(format!("xumi-edits-{name}-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    fs::write(root.join("part/device.toml"), DEVICE).unwrap();
    fs::write(root.join("pins.json"), PINS).unwrap();
    fs::write(root.join("demo.xum"), XOR).unwrap();
    fs::write(root.join("and.xum"), XOR.replace('^', "&")).unwrap();
    root
}

fn request(top: &str, out: &str, flags: &[&str]) -> Vec<String> {
    [top, "--pins", "pins.json", "--out", out]
        .into_iter()
        .chain(flags.iter().copied())
        .map(str::to_owned)
        .collect()
}

fn once(root: &Path, args: Vec<String>, error: Option<&str>) -> Value {
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(root)
        .args(["implement", "--device-data", "part"])
        .args(&args)
        .output()
        .unwrap();
    let message = String::from_utf8_lossy(&output.stderr);
    assert_eq!(
        output.status.success(),
        error.is_none(),
        "{args:?}: {message}"
    );
    if let Some(error) = error {
        assert!(message.contains(error), "{message}");
        assert!(output.stdout.is_empty());
        assert!(!root.join(&args[4]).exists());
        Value::Null
    } else {
        serde_json::from_slice(&output.stdout).unwrap()
    }
}

fn session(root: &Path, requests: &[Vec<String>]) -> Vec<Value> {
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(root)
        .args(["implement", "--session", "--device-data", "part"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    writeln!(input, "not JSON").unwrap();
    for args in requests {
        writeln!(input, "{}", json!(args)).unwrap();
    }
    drop(input);
    let output = child.wait_with_output().unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    let mut replies = serde_json::Deserializer::from_slice(&output.stdout).into_iter::<Value>();
    assert_eq!(replies.next().unwrap().unwrap()["status"], "failed");
    let results = replies.map(Result::unwrap).collect::<Vec<_>>();
    assert_eq!(results.len(), requests.len(), "{results:?}");
    results
}

fn checksum(bytes: impl AsRef<[u8]>) -> String {
    let mut result = String::new();
    for b in Sha256::digest(bytes) {
        write!(result, "{b:02x}").unwrap();
    }
    result
}

#[test]
fn edits_rebind_sources_and_recover_the_last_publication() {
    let root = fixture("truth");
    fs::write(root.join("lines.xum"), format!("\n\n{XOR}")).unwrap();
    fs::write(root.join("invalid.xum"), "module demo(").unwrap();
    fs::write(
        root.join("xumi.toml"),
        "version=1\ntop='demo'\nsource='demo.xum'\n",
    )
    .unwrap();
    let replies = session(
        &root,
        &[
            request("xumi.toml", "one", &["--checkpoint"]),
            request("lines.xum", "two", &[]),
            request("and.xum", "three", &[]),
            request("invalid.xum", "retry", &[]),
            request("demo.xum", "three", &[]),
            request("and.xum", "retry", &[]),
            request("demo.xum", "four", &[]),
            request("demo.xum", "newseed", &["--seed", "2"]),
            request("demo.xum", "bad", &["--threads", "2"]),
            request("demo.xum", "still", &["--seed", "2"]),
        ],
    );
    for (i, top, out, expected) in [
        (0, "xumi.toml", "one", 0x6e),
        (1, "lines.xum", "two", 0x6e),
        (2, "and.xum", "three", 0x1e),
        (5, "and.xum", "retry", 0x1e),
        (6, "demo.xum", "four", 0x6e),
    ] {
        let receipt = &replies[i];
        assert_eq!(receipt["status"], "ok", "{receipt}");
        assert_eq!(receipt["incremental"]["device_index_reused"], i != 0);
        if i != 0 {
            assert_eq!(receipt["incremental"]["action"], "reuse", "{receipt}");
            assert_eq!(receipt["incremental"]["reused_edges"], 3);
        }
        let path = root.join(out);
        assert_eq!(path.join("checkpoint.json").exists(), i == 0);
        assert_eq!(fs::read(path.join("image.bit")).unwrap(), [expected]);
        let clean = format!("{out}-clean");
        let reference = once(&root, request(top, &clean, &[]), None);
        for file in ["layout.json", "circuit.json", "image.bit"] {
            assert_eq!(
                fs::read(path.join(file)).unwrap(),
                fs::read(root.join(&clean).join(file)).unwrap()
            );
        }
        for key in [
            "timing_analysis",
            "sources",
            "constraints",
            "pins",
            "resources",
        ] {
            assert_eq!(receipt[key], reference[key], "{out}: {key}");
        }
    }
    for i in [3, 4, 8] {
        assert_eq!(replies[i]["status"], "failed");
    }
    assert_eq!(
        replies[2]["incremental"]["changed_parameter_bits"]["cell"],
        3
    );
    assert_eq!(
        replies[5]["incremental"]["definitions_reused"],
        json!(["demo"])
    );
    assert_eq!(
        replies[6]["incremental"]["changed_parameter_bits"]["cell"],
        3
    );
    assert_eq!(replies[7]["incremental"]["invalidated"], json!(["seed"]));
    assert_eq!(replies[9]["incremental"]["action"], "reuse");
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn checkpoint_is_a_proposal_not_a_trusted_answer() {
    let root = fixture("resume");
    once(&root, request("demo.xum", "first", &["--checkpoint"]), None);
    let saved = fs::read(root.join("first/checkpoint.json")).unwrap();
    let good: Value = serde_json::from_slice(&saved).unwrap();
    let path = root.join("moved.json");
    let resume = ["--resume", "moved.json"];
    let bad = || {
        once(
            &root,
            request("demo.xum", "again", &resume),
            Some("E_CHECKPOINT"),
        );
    };
    fs::write(&path, &saved[..saved.len() / 2]).unwrap();
    bad();
    for key in ["version", "sha256"] {
        let mut altered = good.clone();
        altered[key] = if key == "version" {
            json!(99)
        } else {
            json!("bad")
        };
        fs::write(&path, altered.to_string()).unwrap();
        bad();
    }
    for field in ["index", "outputs", "edge"] {
        let mut altered = good.clone();
        let input = &mut altered["payload"]["state"]["proposal"]["cells"]["a"];
        match field {
            "index" => input["index"] = json!(4_000_000u32),
            "outputs" => input["outputs"]["O"] = json!([]),
            _ => input["outputs"]["O"][0]["invert"] = json!(true),
        }
        // Deliberately supply a matching transport checksum for a bad route.
        altered["sha256"] = json!(checksum(altered["payload"].to_string()));
        fs::write(&path, altered.to_string()).unwrap();
        let reply = session(
            &root,
            &[
                request("demo.xum", "start", &[]),
                request("demo.xum", "again", &resume),
                request("and.xum", "after", &[]),
            ],
        );
        assert_eq!(reply[1]["status"], "failed");
        let message = reply[1]["error"].as_str().unwrap();
        assert!(
            message.contains("E_CHECKPOINT") && !message.contains("integrity"),
            "{message}"
        );
        assert_eq!(reply[2]["incremental"]["action"], "reuse");
        assert!(!root.join("again").exists());
        for out in ["start", "after"] {
            fs::remove_dir_all(root.join(out)).unwrap();
        }
    }
    fs::write(&path, saved).unwrap();
    let packet = DEVICE.replace("frames = [{source", "frames = [\n{prefix = [165], source");
    fs::write(root.join("part/device.toml"), packet).unwrap();
    let result = once(&root, request("and.xum", "again", &resume), None);
    assert_eq!(result["incremental"]["action"], "reuse");
    assert_eq!(
        fs::read(root.join("again/image.bit")).unwrap(),
        [0xa5, 0x1e]
    );
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn parallel_switch_order_delay_and_missing_edge_invalidate_the_old_path() {
    let root = fixture("switches");
    let dev = root.join("part/device.toml");
    let negative = r#"
[[switches]]
name = "opposite"
from = "east"
to = "south"
invert = true
delay_ps = 3
writes = [{bit = 7, value = true}]
"#;
    let original = format!("{DEVICE}{negative}");
    fs::write(&dev, &original).unwrap();
    once(&root, request("demo.xum", "one", &["--checkpoint"]), None);
    let resume = ["--resume", "one/checkpoint.json"];
    let (declarations, switches) = DEVICE.split_once("[[switches]]").unwrap();
    let reordered = format!("{declarations}{negative}\n[[switches]]{switches}");
    let delayed = DEVICE.replacen("delay_ps = 7", "delay_ps = 110", 1);
    for (output, replacement) in [("moved", reordered), ("corner", delayed)] {
        fs::write(&dev, replacement).unwrap();
        let receipt = once(&root, request("demo.xum", output, &resume), None);
        assert_eq!(receipt["incremental"]["invalidated"], json!(["device"]));
        let reference = once(
            &root,
            request("demo.xum", &format!("{output}-full"), &[]),
            None,
        );
        assert_eq!(receipt["timing_analysis"], reference["timing_analysis"]);
        assert_eq!(
            fs::read(root.join(output).join("image.bit")).unwrap(),
            [0x6e]
        );
    }
    let missing = format!(
        "{declarations}{negative}\n[[switches]]{}",
        switches.split_once("[[switches]]").unwrap().1
    );
    fs::write(&dev, missing).unwrap();
    once(
        &root,
        request("demo.xum", "retry", &resume),
        Some("E_IMPLEMENT"),
    );
    fs::write(&dev, original).unwrap();
    let receipt = once(&root, request("demo.xum", "retry", &resume), None);
    assert_eq!(receipt["incremental"]["action"], "reuse");
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn ranked_relocation_rechecks_every_cover_and_keeps_new_provenance() {
    let root = fixture("ranked-lines");
    let lanes = Path::new("experiments/stage185/hardware/lanes");
    fs::copy(lanes.join("device.toml"), root.join("part/device.toml")).unwrap();
    fs::copy(lanes.join("pins.json"), root.join("pins.json")).unwrap();
    let source = fs::read_to_string(lanes.join("lanes.xum")).unwrap();
    let moved = format!("// moved\n\n{source}");
    for (file, code) in [
        ("old.xum", source.clone()),
        ("note.xum", moved.clone()),
        ("edit.xum", moved.replace("a ^ b", "a & b")),
        ("bad.xum", moved.replace("1000ps", "339ps")),
    ] {
        fs::write(root.join(file), code).unwrap();
    }
    let flags = ["--opt", "area-3"];
    let replies = session(
        &root,
        &[
            request("old.xum", "one", &["--opt", "area-3", "--checkpoint"]),
            request("note.xum", "two", &flags),
            request("bad.xum", "bad", &flags),
            request("old.xum", "undo", &flags),
            request("edit.xum", "and", &flags),
            request("old.xum", "again", &flags),
            request(
                "note.xum",
                "reloaded",
                &["--opt", "area-3", "--resume", "one/checkpoint.json"],
            ),
        ],
    );
    assert_eq!(replies[2]["status"], "failed");
    assert!(!root.join("bad").exists());
    for (i, file, dir, byte) in [
        (0, "old.xum", "one", 0x6e),
        (1, "note.xum", "two", 0x6e),
        (3, "old.xum", "undo", 0x6e),
        (4, "edit.xum", "and", 0x1e),
        (5, "old.xum", "again", 0x6e),
        (6, "note.xum", "reloaded", 0x6e),
    ] {
        let fresh = once(&root, request(file, &format!("fresh-{dir}"), &flags), None);
        let reply = &replies[i];
        assert_eq!(reply["status"], "ok", "{reply}");
        for key in [
            "optimization",
            "sources",
            "constraints",
            "timing_analysis",
            "resources",
            "pins",
        ] {
            assert_eq!(reply[key], fresh[key], "{dir}: {key}");
        }
        assert_eq!(
            reply["optimization"]["candidates"]
                .as_array()
                .unwrap()
                .len(),
            9
        );
        let mut bits = [0; 9];
        bits[1] = byte;
        assert_eq!(fs::read(root.join(dir).join("image.bit")).unwrap(), bits);
        let work = &reply["incremental"];
        if matches!(i, 1 | 3) {
            assert_eq!(work["action"], "reuse", "{work}");
            assert_eq!(work["definitions_rebuilt"], json!(["lanes"]));
            assert_eq!(work["timing"]["reused_corners"], json!(["bench"]));
            assert_eq!(work["transfer"]["reused_frames"], 1);
        } else if i != 0 {
            assert_eq!(work["action"], "rebuild", "{work}");
            assert_eq!(work["invalidated"], json!(["ranking"]));
        }
    }
    let line = |i: usize| {
        replies[i]["constraints"]["clocks"][0]["declared_at"]["line"]
            .as_u64()
            .unwrap()
    };
    assert_eq!(line(1), line(0) + 2);
    let saved: Value =
        serde_json::from_slice(&fs::read(root.join("one/checkpoint.json")).unwrap()).unwrap();
    assert!(saved["payload"]["state"]["proposal"]
        .get("ranked")
        .is_none());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn rerank_profiles_and_change_timing_requirements() {
    let root = fixture("profiles");
    let lanes = Path::new("experiments/stage185/hardware/lanes");
    for file in ["device.toml", "lanes.xum", "pins.json"] {
        fs::copy(
            lanes.join(file),
            root.join(if file == "device.toml" {
                "part/device.toml"
            } else {
                file
            }),
        )
        .unwrap();
    }
    let source = fs::read_to_string(root.join("lanes.xum")).unwrap();
    fs::write(root.join("relaxed.xum"), source.replace("1000ps", "2000ps")).unwrap();
    let replies = session(
        &root,
        &[
            request("lanes.xum", "one", &["--opt", "area-3"]),
            request("lanes.xum", "two", &["--opt", "timing-3"]),
            request("relaxed.xum", "three", &["--opt", "timing-3"]),
            request("relaxed.xum", "repeat", &["--opt", "timing-3"]),
        ],
    );
    assert_eq!(
        replies[1]["incremental"]["invalidated"],
        json!(["opt"]),
        "{replies:?}"
    );
    assert_eq!(replies[2]["incremental"]["invalidated"], json!(["timing"]));
    assert_eq!(replies[3]["incremental"]["action"], "reuse");
    assert_eq!(replies[3]["optimization"], replies[2]["optimization"]);
    for (dir, index) in [("one", 1), ("two", 4)] {
        let mut bytes = [0; 9];
        bytes[index] = 0x6e;
        assert_eq!(fs::read(root.join(dir).join("image.bit")).unwrap(), bytes);
    }
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn branch_solver_preserves_a_trunk_and_rolls_back_an_unreachable_load() {
    let root = fixture("branches");
    fs::remove_file(root.join("part/device.toml")).unwrap();
    // The first two bits select a -> trunk -> q. s can either take b
    // (third bit) or the trunk (fourth). No branch leads from b to q.
    let graph = [
        0u32, 4, 3, 1, 1, 4, 2, 3, 1, 3, 1, 3, 3, 1, 5, 4, 3, 3, 1, 7,
    ]
    .into_iter()
    .flat_map(u32::to_le_bytes)
    .collect::<Vec<_>>();
    let device = json!({
        "schema":1,"part":"fan","package":"four","revision":"1",
        "wires":5,"bits":8,"ones":[], "lut_inputs":2, "switches_sha256":checksum(&graph),
        "recipe":{"order":"msb","crc":"ccitt_false","frames":[{"source":[0,1]}]},
        "sites":[
            {"name":"A","kind":"input","x":0,"y":0,"pad":"1","resources":[1],"pins":{"O":0}},
            {"name":"B","kind":"input","x":0,"y":1,"pad":"2","resources":[2],"pins":{"O":1}},
            {"name":"Q","kind":"output","x":2,"y":0,"pad":"3","resources":[3],"pins":{"I":2}},
            {"name":"S","kind":"output","x":2,"y":1,"pad":"4","resources":[4],"pins":{"I":3}}
        ]
    });
    let pins = json!({"part":"fan","package":"four","pins":{"a":"1","b":"2","q":"3","s":"4"}});
    fs::write(root.join("part/device.json"), device.to_string()).unwrap();
    fs::write(root.join("part/switches.bin"), graph).unwrap();
    fs::write(root.join("pins.json"), pins.to_string()).unwrap();
    let mut swapped = pins;
    swapped["pins"]["q"] = json!("4");
    swapped["pins"]["s"] = json!("3");
    fs::write(root.join("swapped.json"), swapped.to_string()).unwrap();
    for (name, q, s) in [("begin", "a", "b"), ("fan", "a", "a"), ("fail", "b", "b")] {
        fs::write(root.join(format!("{name}.xum")),format!(
            "module fan(in a: bit, in b: bit, out q: bit, out s: bit) {{\n drive q = {q}\n drive s = {s}\n}}\n"
        )).unwrap();
    }
    let branch = ["--solver", "branch", "--threads", "2"];
    let mut other = request("fan.xum", "swapped", &branch);
    other[2] = "swapped.json".into();
    let replies = session(
        &root,
        &[
            request("begin.xum", "first", &branch),
            request("fan.xum", "edited", &branch),
            request("fail.xum", "fault", &branch),
            request("fan.xum", "recovered", &branch),
            other,
            request("fan.xum", "solver", &["--solver", "negotiated"]),
        ],
    );
    assert_eq!(replies[1]["incremental"]["action"], "repair", "{replies:?}");
    assert_eq!(replies[1]["router"]["reused_edges"], 2);
    assert_eq!(replies[1]["router"]["reused_sinks"], 1);
    assert_eq!(replies[1]["router"]["searched_sinks"], 1);
    assert_eq!(replies[2]["status"], "failed");
    assert!(!root.join("fault").exists());
    assert_eq!(replies[3]["incremental"]["action"], "reuse");
    assert_eq!(replies[4]["incremental"]["invalidated"], json!(["pins"]));
    assert_eq!(
        replies[5]["incremental"]["invalidated"],
        json!(["pins", "solver"])
    );
    for (dir, byte) in [
        ("first", 0xe0),
        ("edited", 0xd0),
        ("recovered", 0xd0),
        ("swapped", 0xd0),
        ("solver", 0xd0),
    ] {
        assert_eq!(fs::read(root.join(dir).join("image.bit")).unwrap(), [byte]);
    }
    let reference = once(&root, request("fan.xum", "full", &branch), None);
    assert_eq!(replies[1]["timing_analysis"], reference["timing_analysis"]);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn resident_transfer_reuses_only_unchanged_records_after_publication() {
    let root = fixture("packets");
    let part = DEVICE
        .replace("bits = 8", "bits = 16")
        .replace("ones = [0]", "ones = [0, 8]")
        .replace(
            "{source = [0, 1]}",
            "{reset=true,source=[0,1]}, {reset=true,source=[8,1]}",
        );
    fs::write(root.join("part/device.toml"), part).unwrap();
    fs::write(root.join("line.xum"), format!("\n{XOR}")).unwrap();
    let steps = [
        request("demo.xum", "start", &["--checkpoint"]),
        request("line.xum", "same", &[]),
        request("and.xum", "changed", &[]),
        request("demo.xum", "same", &[]),
        request("demo.xum", "restored", &[]),
        request("demo.xum", "other", &["--seed", "41"]),
        request("and.xum", "resumed", &["--resume", "start/checkpoint.json"]),
    ];
    let replies = session(&root, &steps);
    assert_eq!(replies[3]["status"], "failed");
    for (i, byte, hits) in [
        (0, 0x6e, 0),
        (1, 0x6e, 2),
        (2, 0x1e, 1),
        (4, 0x6e, 1),
        (5, 0x6e, 0),
        (6, 0x1e, 0),
    ] {
        let inc = &replies[i]["incremental"];
        let transfer = &inc["transfer"];
        let timing = &inc["timing"];
        if matches!(i, 1 | 2 | 4) {
            assert_eq!(timing["action"], "reuse");
            assert_eq!(
                timing["reused_paths"],
                replies[i]["timing_analysis"]["paths"]
                    .as_array()
                    .unwrap()
                    .len()
            );
            assert_eq!(timing["recomputed_paths"], 0);
        } else {
            assert_eq!(timing["action"], "recompute");
            assert_eq!(timing["reused_paths"], 0);
        }
        assert_eq!(transfer["reused_frames"], hits, "{}", replies[i]);
        assert_eq!(transfer["rebuilt_frames"], 2 - hits);
        let image = fs::read(root.join(&steps[i][4]).join("image.bit")).unwrap();
        assert_eq!(image, [byte, 0x80]);
        let clean = format!("clean-{i}");
        let mut args = steps[i].clone();
        args[4] = clean.clone();
        if i != 5 {
            args.truncate(5);
        }
        let reference = once(&root, args, None);
        assert_eq!(fs::read(root.join(clean).join("image.bit")).unwrap(), image);
        assert_eq!(reference["timing_analysis"], replies[i]["timing_analysis"]);
        assert_eq!(reference["sources"], replies[i]["sources"]);
    }
    let state: Value =
        serde_json::from_slice(&fs::read(root.join("start/checkpoint.json")).unwrap()).unwrap();
    let saved = &state["payload"]["state"]["proposal"];
    assert!(saved.get("frames").is_none() && saved.get("timing").is_none());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn a_compiled_span_still_tracks_each_independently_reset_packet() {
    let root = fixture("span");
    let raw = include_str!("../experiments/stage191/span/device.toml");
    fs::write(root.join("part/device.toml"), raw).unwrap();
    let output = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(&root)
        .args(["device", "compile", "part", "--out", "handoff"])
        .output()
        .unwrap();
    assert!(
        output.status.success(),
        "{}",
        String::from_utf8_lossy(&output.stderr)
    );
    fs::remove_file(root.join("part/device.toml")).unwrap();
    fs::rename(
        root.join("handoff/device.pir.json"),
        root.join("part/device.pir.json"),
    )
    .unwrap();
    fs::write(root.join("changed.xum"), XOR.replace("a ^ b", "a & !b")).unwrap();
    let steps = [
        request("demo.xum", "before", &[]),
        request("changed.xum", "after", &[]),
        request("demo.xum", "undo", &[]),
    ];
    let replies = session(&root, &steps);
    let original = fs::read(root.join("before/image.bit")).unwrap();
    assert_eq!(original[312233], 0x6e);
    let lut_name = |folder: &str| {
        let netlist: Value =
            serde_json::from_slice(&fs::read(root.join(folder).join("circuit.json")).unwrap())
                .unwrap();
        netlist["cells"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["kind"] == "lut")
            .unwrap()["name"]
            .clone()
    };
    assert_ne!(lut_name("before"), lut_name("after"));
    for i in [1, 2] {
        let inc = &replies[i]["incremental"];
        assert_eq!(inc["action"], "reuse", "{inc}");
        assert_eq!(inc["reused_edges"], 3);
        assert_eq!(inc["changed_parameter_bits"]["cell"], 1);
        assert_eq!(inc["timing"]["action"], "recompute");
        assert_eq!(inc["timing"]["reused_paths"], 0);
        let report = &inc["transfer"];
        assert_eq!(report["first_rebuilt_frame"], 630, "{report}");
        assert_eq!(report["reused_frames"], 1259);
        assert_eq!(report["rebuilt_frames"], 1);
    }
    let clean = once(&root, request("changed.xum", "clean", &[]), None);
    assert_eq!(clean["timing_analysis"], replies[1]["timing_analysis"]);
    for file in ["circuit.json", "layout.json"] {
        assert_eq!(
            fs::read(root.join("after").join(file)).unwrap(),
            fs::read(root.join("clean").join(file)).unwrap()
        );
    }
    let edited = fs::read(root.join("after/image.bit")).unwrap();
    assert_eq!(edited[312233], 0x4e);
    assert_eq!(edited, fs::read(root.join("clean/image.bit")).unwrap());
    assert_eq!(original, fs::read(root.join("undo/image.bit")).unwrap());
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn mixed_cuts_follow_named_endpoints_across_parameter_edits() {
    let root = fixture("mixed-cuts");
    fs::write(
        root.join("part/device.toml"),
        include_str!("../experiments/stage187/logic/scarce/feedback/device.toml"),
    )
    .unwrap();
    fs::write(
        root.join("pins.json"),
        include_str!("../experiments/stage190/reset/output_shadow/divider.json"),
    )
    .unwrap();
    fs::write(
        root.join("divider.xum"),
        include_str!("../experiments/stage190/reset/output_shadow/divider.xum"),
    )
    .unwrap();
    let keys = [3, 0, 2, 1, 3];
    let edits = keys
        .iter()
        .enumerate()
        .map(|(i, key)| {
            request(
                "divider.xum",
                &format!("hot{i}"),
                &["-P", &format!("KEY={key}"), "--checkpoint"],
            )
        })
        .collect::<Vec<_>>();
    let replies = session(&root, &edits);
    let mut prior = Vec::new();
    let mut renamed = false;
    for (i, key) in keys.into_iter().enumerate() {
        let param = format!("KEY={key}");
        let clean = format!("clean{i}");
        let reference = once(&root, request("divider.xum", &clean, &["-P", &param]), None);
        let read = |out: &str, file: &str| fs::read(root.join(out).join(file)).unwrap();
        assert_eq!(read(&clean, "image.bit"), (1u16 << key).to_le_bytes());
        let circuit: xumi::fabric::Circuit =
            serde_json::from_slice(&read(&clean, "circuit.json")).unwrap();
        let fixed = circuit
            .cells
            .into_iter()
            .filter(|c| c.kind.starts_with("truth:") && c.name.starts_with("$lut"))
            .map(|c| c.name)
            .collect::<Vec<_>>();
        assert_eq!(replies[i]["status"], "ok", "{}", replies[i]);
        if i > 0 {
            renamed |= fixed != prior;
            let disk = format!("disk{i}");
            let path = format!("hot{}/checkpoint.json", i - 1);
            let resumed = once(
                &root,
                request("divider.xum", &disk, &["-P", &param, "--resume", &path]),
                None,
            );
            for (out, receipt) in [(format!("hot{i}"), &replies[i]), (disk, &resumed)] {
                let work = &receipt["incremental"];
                assert_eq!(work["action"], "reuse", "{out}: {work}");
                assert_eq!(work["reused_sites"], 56);
                assert_eq!(work["rewired_sinks"], json!([]));
                let changes = work["changed_parameter_bits"].as_object().unwrap();
                assert_eq!(changes.len(), 1);
                assert_eq!(changes.values().next().unwrap(), 2);
                for file in ["circuit.json", "layout.json", "image.bit"] {
                    assert_eq!(read(&out, file), read(&clean, file), "{out}: {file}");
                }
                assert_eq!(receipt["timing_analysis"], reference["timing_analysis"]);
            }
        }
        prior = fixed;
    }
    assert!(renamed);

    let original: Value =
        serde_json::from_slice(&fs::read(root.join("hot0/checkpoint.json")).unwrap()).unwrap();
    for fault in ["state", "function", "fanout"] {
        let mut bad = original.clone();
        let cells = bad["payload"]["state"]["proposal"]["cells"]
            .as_object_mut()
            .unwrap();
        match fault {
            "state" => {
                let state = cells.remove("lit").unwrap();
                cells.insert("other".into(), state);
            }
            "function" => {
                let gate = cells
                    .values_mut()
                    .find(|cell| cell["site"] == "terminal")
                    .unwrap();
                gate["kind"] = json!("truth:0000");
            }
            _ => {
                let toggle = cells
                    .iter()
                    .find(|(_, cell)| cell["site"] == "toggle")
                    .unwrap()
                    .0
                    .clone();
                cells.get_mut("lit$output_shadow").unwrap()["inputs"]["EN"] = json!([toggle, "O"]);
            }
        }
        bad["sha256"] = json!(checksum(bad["payload"].to_string()));
        fs::write(root.join("bad.json"), bad.to_string()).unwrap();
        let resume = ["-P", "KEY=3", "--resume", "bad.json"];
        once(
            &root,
            request("divider.xum", "failed", &resume),
            Some("E_CHECKPOINT"),
        );
        let changed = once(
            &root,
            request(
                "divider.xum",
                fault,
                &["-P", "KEY=0", "--resume", "bad.json"],
            ),
            None,
        );
        assert_eq!(changed["incremental"]["action"], "rebuild");
    }
    fs::remove_dir_all(root).unwrap();
}

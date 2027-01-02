//! Public inspection checks use hand-derived facts from the stage 184 diagram
//! and the stage 185 nine-lane timing table, not expectations from a report.
use serde_json::{json, Value};
use std::{
    fs,
    path::{Path, PathBuf},
    process::{Command, Output},
};

const DEVICE: &str = include_str!("../experiments/stage184/description/device.toml");
const LANES: &str = include_str!("../experiments/stage185/hardware/lanes/lanes.xum");

fn directory(name: &str) -> PathBuf {
    let root = std::env::temp_dir().join(format!("xumi-inspect-{name}-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    root
}

fn run(root: &Path, args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .env_clear()
        .current_dir(root)
        .args(args)
        .output()
        .unwrap()
}

fn cli(root: &Path, args: &[&str]) -> Value {
    let out = run(root, args);
    assert!(
        out.status.success(),
        "{args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}

fn reject(root: &Path, args: &[&str], reason: &str) {
    let out = run(root, args);
    let error = String::from_utf8_lossy(&out.stderr);
    assert_eq!(out.status.code(), Some(1), "{error}");
    assert!(error.contains(reason), "{error}");
    assert!(out.stdout.is_empty());
}

#[test]
fn named_queries_follow_addressing_and_parallel_switches_after_reordering() {
    let root = directory("queries");
    let device = root.join("part/device.toml");
    fs::write(&device, DEVICE).unwrap();
    let summary = cli(&root, &["device", "inspect", "part"]);
    assert_eq!(summary["modes"]["lookup"]["role"], "logic");
    let query = |dir: &str| {
        cli(
            &root,
            &[
                "device", "inspect", dir, "--site", "cell", "--bit", "1", "--switch", "a", "--bit",
                "4", "--bit", "0",
            ],
        )
    };
    let first = query("part");
    let rows = &first["matches"];
    assert_eq!(
        rows[0]["ports"]["I0"],
        json!({"pin":"low","wire":"south","wire_id":2})
    );
    assert_eq!(
        rows[0]["function"]["nodes"][0]["address"],
        json!(["high", "low"])
    );
    assert_eq!(rows[0]["resources"], json!(["core"]));
    assert_eq!(rows[0]["mode_line"], summary["modes"]["lookup"]["line"]);
    assert_eq!(rows[1]["owners"][0]["site"], "cell");
    assert_eq!(rows[1]["owners"][0]["line"], rows[0]["line"]);
    assert!(rows[0]["line"].as_u64().unwrap() > 1);
    assert_eq!(rows[1]["owners"][0]["parameter"], 1);
    assert_eq!(rows[1]["owners"][0]["value_if_one"], true);
    assert_eq!(rows[2]["from"], "east");
    assert_eq!(rows[2]["to"], "south");
    assert_eq!(rows[2]["delay_ps"], 7);
    assert_eq!(rows[3]["owners"][0]["switch"], "a");
    assert_eq!(rows[4]["default"], true);
    cli(&root, &["device", "compile", "part", "--out", "packed"]);
    fs::remove_file(&device).unwrap();
    assert_eq!(query("packed")["matches"], first["matches"]);

    let other = r#"[[switches]]
name="reverse"
from="east"
to="south"
invert=true
delay_ps=33
writes=[{bit=7,value=false}]
"#;
    let swapped = DEVICE.replace(r#"["high", "low"]"#, r#"["low", "high"]"#);
    for (text, original_index) in [
        (format!("{swapped}\n{other}"), 0),
        (
            swapped.replacen("[[switches]]", &format!("{other}[[switches]]"), 1),
            1,
        ),
    ] {
        fs::write(&device, text).unwrap();
        let result = cli(
            &root,
            &[
                "device", "inspect", "part", "--switch", "reverse", "--switch", "a", "--bit", "1",
            ],
        );
        let rows = &result["matches"];
        assert_eq!(rows[0]["delay_ps"], 33);
        assert_eq!(rows[0]["invert"], true);
        assert_eq!(rows[0]["writes"], json!([{"bit":7,"value":false}]));
        assert_eq!(rows[1]["index"], original_index);
        assert_eq!(rows[1]["invert"], false);
        assert_eq!(rows[1]["delay_ps"], 7);
        assert_eq!(rows[2]["owners"][0]["parameter"], 2);
    }
    for (flag, value, msg) in [
        ("--site", "absent", "unknown site"),
        ("--switch", "absent", "unknown switch"),
        ("--bit", "8", "bit 8 outside"),
    ] {
        reject(&root, &["device", "inspect", "part", flag, value], msg);
    }
    fs::write(&device, DEVICE.replace("0, 2, 1, 3", "0, 2, 1")).unwrap();
    reject(
        &root,
        &["device", "inspect", "part", "--switch", "a"],
        "4 offsets",
    );
    fs::write(&device, DEVICE).unwrap();
    assert_eq!(query("part"), first);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn raw_image_queries_need_no_design_and_preserve_the_request_order() {
    let root = directory("image");
    let device = root.join("part/device.toml");
    let image = root.join("raw.bit");
    fs::write(&device, DEVICE).unwrap();
    let query = |dir: &str| {
        cli(
            &root,
            &[
                "device", "inspect", dir, "--image", "raw.bit", "--site", "cell", "--bit", "1",
                "--switch", "a", "--bit", "0", "--bit", "1",
            ],
        )
    };
    let plain = cli(&root, &["device", "inspect", "part", "--site", "cell"]);
    assert!(plain.get("image").is_none());
    assert!(plain["matches"][0].get("values").is_none());

    fs::write(&image, [0x6e]).unwrap();
    let first = query("part");
    assert_eq!(
        first["image"],
        json!({"bytes":1,"packets":1,"skipped":0,"trimmed_bytes":0})
    );
    let rows = &first["matches"];
    assert_eq!(rows[0]["values"], json!([false, true, true, false]));
    assert_eq!(rows[0]["compatible"], true);
    assert_eq!(rows[1]["owners"][0]["parameter"], 1);
    assert_eq!(rows[1]["value"], true);
    assert_eq!(rows[1]["sent"], true);
    assert_eq!(rows[2]["compatible"], true);
    assert_eq!(rows[3]["default"], true);
    assert_eq!(rows[3]["value"], false);
    assert_eq!(rows[4], rows[1]);

    cli(&root, &["device", "compile", "part", "--out", "packed"]);
    fs::remove_file(device).unwrap();
    fs::write(&image, [0x4e]).unwrap();
    assert_eq!(
        query("packed")["matches"][0]["values"],
        json!([false, true, false, false])
    );
    fs::write(&image, [0x66]).unwrap();
    assert_eq!(query("packed")["matches"][2]["compatible"], false);

    let args = ["device", "inspect", "packed", "--image", "raw.bit"];
    for malformed in [&[][..], &[0x6eu8, 0]] {
        fs::write(&image, malformed).unwrap();
        reject(&root, &args, "E_DEVICE_INSPECT: raw.bit");
    }
    fs::write(&image, [0x6e]).unwrap();
    let restored = cli(&root, &args);
    assert_eq!(restored["image"], first["image"]);
    assert_eq!(restored["matches"], json!([]));
    assert_eq!(restored["modes"]["lookup"]["role"], "logic");
    for (flag, value, reason) in [
        ("--image", "raw.bit", "unexpected --image"),
        ("--site", "absent", "unknown site"),
        ("--bit", "8", "bit 8 outside"),
    ] {
        reject(&root, &[args.as_slice(), &[flag, value]].concat(), reason);
    }
    assert_eq!(query("packed")["matches"], *rows);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn incoming_switches_are_not_drivers_until_the_layout_is_known() {
    let root = directory("wire");
    let source = DEVICE.replace("north", "2");
    fs::write(
        root.join("part/device.toml"),
        format!(
            r#"{source}
[[switches]]
name="negative"
from="east"
to="south"
invert=true
writes=[{{bit=4,value=true}},{{bit=7,value=false}}]
[[switches]]
name="second"
from="west"
to="south"
writes=[{{bit=7,value=true}}]
"#
        ),
    )
    .unwrap();
    let args = [
        "device",
        "inspect",
        "part",
        "--image",
        "raw.bit",
        "--wire",
        "2",
        "--bit",
        "4",
        "--wire",
        "south",
        "--wire-id",
        "2",
    ];
    for (byte, count) in [(0x6e, 2), (0x66, 0), (0x67, 1), (0x6f, 2)] {
        fs::write(root.join("raw.bit"), [byte]).unwrap();
        let result = cli(&root, &args);
        let rows = &result["matches"];
        assert_eq!(rows[0]["wire_id"], 3);
        assert_eq!(rows[0]["incoming"][0]["switch"], "b");
        assert_eq!(rows[1]["owners"].as_array().unwrap().len(), 2);
        assert_eq!(rows[2], rows[3]);
        assert_eq!(rows[2]["compatible_count"], count);
        let edges = rows[2]["incoming"].as_array().unwrap();
        assert_eq!(edges.len(), 3);
        assert_eq!(edges[1]["switch"], "negative");
        assert_eq!(edges[1]["invert"], true);
        assert_eq!(edges[2]["from"], "west");
        if byte == 0x6f {
            assert_eq!(
                edges[1]["conflict"],
                json!({"bit":7,"expected":false,"actual":true,"sent":true})
            );
        }
    }
    reject(
        &root,
        &["device", "inspect", "part", "--wire-id", "x"],
        "invalid wire id",
    );
    reject(
        &root,
        &[
            "device", "inspect", "part", "--bit", "9", "--wire", "missing",
        ],
        "bit 9 outside",
    );
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn trimmed_zero_is_distinct_from_a_transmitted_zero() {
    let root = directory("trimmed");
    let device = DEVICE
        .replace("bits = 8", "bits = 16")
        .replace("source = [0, 1]", "source = [0, 2], length=1, trim=true");
    fs::write(
        root.join("part/device.toml"),
        format!(
            "zero_reset = \"cleared by the fixture\"\n{}",
            device.replace("bit = 4", "bit = 8")
        ),
    )
    .unwrap();
    // One-byte length, one transmitted byte, one trailing zero trimmed.
    fs::write(root.join("raw.bit"), [1, 0x6e]).unwrap();
    let report = cli(
        &root,
        &[
            "device", "inspect", "part", "--image", "raw.bit", "--bit", "7", "--bit", "8",
            "--wire", "south",
        ],
    );
    assert_eq!(report["image"]["trimmed_bytes"], 1);
    let bits = &report["matches"];
    assert_eq!(bits[0]["value"], false);
    assert_eq!(bits[0]["sent"], true);
    assert_eq!(bits[1]["value"], false);
    assert_eq!(bits[1]["sent"], false);
    assert_eq!(
        bits[2]["incoming"][0]["conflict"],
        json!({"bit":8,"expected":true,"actual":false,"sent":false})
    );
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn compact_image_has_complementary_fields_and_inactive_modes() {
    let root = directory("compact-image");
    // No switches. Row 0 is duplicated at bits 0 and 1 with opposite polarities;
    // row 1 uses negative polarity. The site's separate enable is bit 7.
    let metadata = json!({
        "schema":1,"part":"compact","package":"demo","revision":"v1",
        "wires":3,"bits":8,"ones":[],"lut_inputs":2,
        "switches_sha256":"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "recipe":{"order":"lsb","crc":"x25","frames":[{"source":[0,1]}]},
        "sites":[{"name":"cell","kind":"lut","x":0,"y":0,"resources":[1],
                  "pins":{"I0":0,"I1":1,"O":2},"writes":[15],"params":[[1,2],[4],[7],[9]]}]
    });
    fs::write(root.join("part/device.json"), metadata.to_string()).unwrap();
    fs::write(root.join("part/switches.bin"), []).unwrap();
    for (byte, compatible, row_zero) in [
        (0x95, true, Some(true)),
        (0x17, false, None),
        (0x16, false, Some(false)),
    ] {
        fs::write(root.join("raw.bit"), [byte]).unwrap();
        let result = cli(
            &root,
            &[
                "device", "inspect", "part", "--image", "raw.bit", "--site", "cell",
            ],
        );
        let site = &result["matches"][0];
        assert_eq!(site["compatible"], compatible);
        assert_eq!(site["values"], json!([row_zero, false, false, true]));
    }
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn saved_reports_distinguish_hard_failures_from_a_runner_up_or_witness() {
    let root = directory("reports");
    let input = Path::new("experiments/stage185/hardware/lanes");
    fs::copy(input.join("device.toml"), root.join("part/device.toml")).unwrap();
    fs::copy(input.join("pins.json"), root.join("pins.json")).unwrap();
    let implement = |period: u32, out: &str| {
        fs::write(
            root.join("lanes.xum"),
            LANES.replace("1000ps", &format!("{period}ps")),
        )
        .unwrap();
        run(
            &root,
            &[
                "implement",
                "lanes.xum",
                "--device-data",
                "part",
                "--pins",
                "pins.json",
                "--opt",
                "area-3",
                "--out",
                out,
            ],
        )
    };
    for (period, dir) in [(1000, "regular"), (900, "tight")] {
        let out = implement(period, dir);
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        fs::rename(
            root.join(dir).join("report.json"),
            root.join(format!("{dir}.json")),
        )
        .unwrap();
        fs::remove_dir_all(root.join(dir)).unwrap();
    }
    let failure = implement(339, "rejected");
    assert!(!failure.status.success());
    assert!(!root.join("rejected").exists());
    fs::write(root.join("failure.log"), failure.stderr).unwrap();
    fs::write(root.join("lanes.xum"), LANES).unwrap();
    let plain = cli(
        &root,
        &[
            "implement",
            "lanes.xum",
            "--device-data",
            "part",
            "--pins",
            "pins.json",
            "--out",
            "plain",
        ],
    );
    assert_eq!(plain["timing"], "not_verified");
    fs::remove_dir_all(root.join("part")).unwrap();
    fs::remove_file(root.join("lanes.xum")).unwrap();
    fs::remove_file(root.join("pins.json")).unwrap();

    let inspect = |file: &str| cli(&root, &["device", "inspect", "--report", file]);
    let report = inspect("regular.json");
    let selection = &report["selection"];
    assert_eq!(selection["source"], "cli");
    assert_eq!(selection["criteria"], json!(["area", "timing"]));
    assert_eq!(selection["decided_by"], "score");
    assert_eq!(selection["counts"]["candidates"], 9);
    assert_eq!(selection["winner"]["occupied"]["tracks"], 15);
    assert_eq!(selection["winner"]["score"], json!(["3/20", "99/100"]));
    assert!(selection["winner"]["sites"]
        .as_array()
        .unwrap()
        .contains(&json!("lane1")));
    assert!(selection["winner"]["routes"]
        .as_array()
        .unwrap()
        .iter()
        .any(|pair| pair[1].as_array().unwrap().contains(&json!("q1"))));
    assert_eq!(selection["runner_up"]["occupied"]["tracks"], 17);
    assert_eq!(
        selection["winner_minus_runner_up"]["occupied"]["tracks"],
        -2
    );
    let tight = inspect("tight.json");
    assert_eq!(tight["selection"]["winner"]["occupied"]["tracks"], 17);
    assert_eq!(tight["selection"]["counts"]["rejected"], 1);
    assert!(tight["selection"]["rejections"]
        .as_array()
        .unwrap()
        .iter()
        .any(|item| item["reason"].as_str().unwrap().contains("-90 ps")));
    let failed = inspect("failure.log");
    assert_eq!(failed["status"], "no_eligible_candidate");
    assert!(failed["selection"]["winner"].is_null());
    assert_eq!(failed["selection"]["witness"]["worst_slack_ps"], "-1");
    for output in [&failed, &report] {
        let selected = &output["selection"];
        assert_eq!(selected["layouts_exhaustive"], true);
        assert!(selected["search_trials"]["site"].as_u64().unwrap() >= 26);
        assert!(selected["search_trials"]["edge"].as_u64().unwrap() >= 27);
        assert!(selected["mapping_failures"]
            .as_array()
            .unwrap()
            .iter()
            .any(|e| e.as_str().unwrap().contains("compact-swap")));
        assert!(selected["search_conflicts"]
            .as_array()
            .unwrap()
            .iter()
            .any(|row| row["mapping"] == "compact"
                && row["reason"].as_str().unwrap().contains("no path")));
    }
    let unranked = inspect("plain/report.json");
    assert!(unranked["selection"].is_null());
    assert_eq!(unranked["timing"], "not_verified");
    let raw = fs::read_to_string(root.join("regular.json")).unwrap();
    let mut bad: Value = serde_json::from_str(&raw).unwrap();
    bad["optimization"]["winner"] = json!("absent");
    for (text, reason) in [
        (bad.to_string(), "winner not found"),
        (
            raw.replacen('{', r#"{"schema":1,"#, 1),
            "duplicate JSON key",
        ),
        (raw[..raw.len() - 1].to_owned(), "E_DEVICE_REPORT"),
    ] {
        fs::write(root.join("bad.json"), text).unwrap();
        reject(
            &root,
            &["device", "inspect", "--report", "bad.json"],
            reason,
        );
    }
    assert_eq!(inspect("regular.json"), report);
    fs::remove_dir_all(root).unwrap();
}

#[test]
fn compare_published_positions_switches_and_actual_bytes_on_one_graph() {
    let root = directory("physical-diff");
    let input = Path::new("experiments/stage185/hardware/lanes");
    for name in ["device.toml", "pins.json"] {
        fs::copy(input.join(name), root.join("part").join(name)).unwrap();
    }
    cli(&root, &["device", "compile", "part", "--out", "compiled"]);
    for (out, source, device, policy) in [
        ("area", LANES.to_owned(), "part", "area-3"),
        ("time", LANES.to_owned(), "compiled", "timing-3"),
        ("truth", LANES.replace("a ^ b", "a & b"), "part", "area-3"),
        (
            "other",
            LANES.replace("module lanes", "module other"),
            "part",
            "area-3",
        ),
    ] {
        fs::write(root.join("lanes.xum"), source).unwrap();
        cli(
            &root,
            &[
                "implement",
                "lanes.xum",
                "--device-data",
                device,
                "--pins",
                "part/pins.json",
                "--opt",
                policy,
                "--out",
                out,
            ],
        );
    }
    fs::remove_file(root.join("lanes.xum")).unwrap();
    fs::remove_file(root.join("part/pins.json")).unwrap();
    let args = ["device", "diff", "part", "area", "time"];
    let first = cli(&root, &args);
    assert_eq!(first["before"]["profile"], "area-3");
    assert_eq!(first["after"]["profile"], "timing-3");
    assert_eq!(first["image"]["changed_bytes"], 2);
    assert_eq!(first["sites"][0]["site"], "lane1");
    assert!(first["sites"][0]["after"].is_null());
    assert_eq!(first["sites"][1]["site"], "lane4");
    assert!(first["sites"][1]["before"].is_null());
    assert_eq!(first["switches"]["removed"], json!(["a1", "b1", "q1"]));
    assert_eq!(first["switches"]["added"], json!(["a4", "b4", "q4"]));
    let reverse = cli(&root, &["device", "diff", "compiled", "time", "area"]);
    assert_eq!(reverse["switches"]["added"], first["switches"]["removed"]);
    let same = cli(&root, &["device", "diff", "part", "time", "time"]);
    assert_eq!(same["sites"], json!([]));
    assert_eq!(same["image"]["changed_bytes"], 0);
    let truth = cli(&root, &["device", "diff", "part", "area", "truth"]);
    assert_eq!(truth["sites"][0]["changed_parameter_bits"], 3);
    assert_eq!(truth["image"]["changed_bytes"], 1);
    reject(
        &root,
        &["device", "diff", "part", "area", "other"],
        "different top",
    );
    reject(
        &root,
        &[
            "device",
            "diff",
            "part",
            "area",
            "time",
            "--instance",
            "lan",
        ],
        "lan",
    );
    for name in ["layout.json", "image.bit"] {
        let path = root.join("time").join(name);
        let restored = fs::read(&path).unwrap();
        fs::copy(root.join("area").join(name), &path).unwrap();
        reject(&root, &args, "does not match");
        fs::write(&path, &restored[..restored.len() - 1]).unwrap();
        reject(&root, &args, "does not match");
        fs::write(&path, restored).unwrap();
    }
    let report = root.join("time/report.json");
    let original = fs::read_to_string(&report).unwrap();
    fs::write(&report, original.replacen('{', r#"{"schema":1,"#, 1)).unwrap();
    reject(&root, &args, "duplicate JSON key");
    // A matching manifest digest is insufficient: re-encoding the
    // submitted placement must yield these bytes on the original graph.
    let mut altered: Value = serde_json::from_str(&original).unwrap();
    let other: Value =
        serde_json::from_slice(&fs::read(root.join("area/report.json")).unwrap()).unwrap();
    for (file, key, reason) in [
        ("image.bit", "image_sha256", "reconstructed configuration"),
        (
            "layout.json",
            "layout_sha256",
            "reconstructed configuration",
        ),
    ] {
        let path = root.join("time").join(file);
        let data = fs::read(&path).unwrap();
        fs::copy(root.join("area").join(file), &path).unwrap();
        altered[key] = other[key].clone();
        fs::write(&report, altered.to_string()).unwrap();
        reject(&root, &args, reason);
        fs::write(&path, data).unwrap();
        altered = serde_json::from_str(&original).unwrap();
    }
    fs::write(&report, original).unwrap();
    let part = root.join("part/device.toml");
    let text = fs::read_to_string(&part).unwrap();
    fs::write(&part, text.replace("q1 = [15, 890]", "q1 = [15, 891]")).unwrap();
    reject(&root, &args, "different device data");
    fs::write(&part, text).unwrap();
    assert_eq!(first, cli(&root, &args));
    fs::remove_dir_all(root).unwrap();
}

//! Run the public native CLI. The source draft and stimulus are user inputs;
//! no precompiled design or generated stimulus is required.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Work(PathBuf);
impl Work {
    fn new(name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("xdl assist {name} {}", std::process::id()));
        fs::create_dir(&root).unwrap();
        Self(root)
    }
    fn write(&self, file: &str, data: &str) -> String {
        let path = self.0.join(file);
        fs::write(&path, data).unwrap();
        path.to_str().unwrap().to_owned()
    }
}
impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn cli(status: i32, args: &[&str]) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_xdl"))
        .args(args)
        .output()
        .unwrap();
    assert_eq!(
        out.status.code(),
        Some(status),
        "{}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let result: Value = serde_json::from_slice(&out.stdout).unwrap();
    if args[0] == "assist" {
        assert_eq!(result["format"], "xdl-assist-v1");
    }
    result
}

#[test]
fn complete_changes_capture_offline_replay_and_stale_baseline() {
    let temp = Work::new("changes");
    let root = "experiments/stage128trace/assist";
    let top_text = fs::read_to_string(format!("{root}/top.xdl")).unwrap();
    let top = temp.write("top.xdl", &top_text);
    let vectors = format!("{root}/vectors.jsonl");
    let bundle = temp.0.join("failure.json");
    let bundle = bundle.to_str().unwrap();
    let base = ["assist", &top, "--sim", &vectors];
    let report = cli(1, &[base.as_slice(), &["--capture", bundle]].concat());
    let old = &report["simulation"];
    assert_eq!(old["differences"], 6);
    assert_eq!(old["observations"], 8);
    assert_eq!(
        old["first"],
        json!({"sample":2,"phase":"after","signal":"left","bits":"0x4","expected":2,"actual":6})
    );
    assert_eq!(report["reproduced"], true);
    let baseline = temp.write("baseline.json", &report.to_string());
    let patch = |file: &str, status| {
        cli(
            status,
            &[
                base.as_slice(),
                &[
                    "--baseline",
                    &baseline,
                    "--replace",
                    &format!("{top}={root}/{file}.xdl"),
                ],
            ]
            .concat(),
        )
    };
    let partial = patch("partial", 1);
    assert_eq!(partial["simulation"], *old);
    let candidate = &partial["candidate"];
    assert_eq!(candidate["differences"], 3);
    assert_eq!(candidate["changed_but_wrong"], 2);
    for (group, pins, bits) in [
        ("resolved", 4, 7),
        ("remaining", 2, 3),
        ("introduced", 1, 2),
    ] {
        assert_eq!(candidate[group]["count"], pins);
        assert_eq!(candidate["bits"][group]["count"], bits);
    }
    assert_eq!(candidate["introduced"]["first"]["sample"], 1);
    assert_eq!(candidate["bits"]["introduced"]["first"]["sample"], 1);
    let fixed = patch("fix", 0);
    assert_eq!(fixed["candidate"]["differences"], 0);
    assert_eq!(
        fixed["candidate"]["resolved_witnesses"],
        json!([0, 1, 2, 3, 4, 5])
    );
    let exists = cli(2, &[base.as_slice(), &["--capture", &top]].concat());
    assert_eq!(exists["diagnostic"]["code"], "E_IO");
    assert_eq!(fs::read_to_string(&top).unwrap(), top_text);
    temp.write("top.xdl", &format!("{top_text}\n"));
    assert_eq!(patch("fix", 2)["diagnostic"]["code"], "E_STALE");
    assert_eq!(
        cli(1, &["--replay-bundle", bundle, "--verify-files"])["diagnostic"]["code"],
        "E_STALE"
    );
    fs::remove_file(&top).unwrap();
    assert_eq!(
        cli(0, &["--replay-bundle", bundle])["diagnostic"],
        report["diagnostic"]
    );
}

#[test]
fn query_follows_shared_private_state_and_imports() {
    let work = Work::new("library");
    let source = include_str!("../examples/imports/AlarmPanel.xdl").replace(
        r#"import Alerts from "alerts.xdl""#,
        "import events.alerts as Alerts",
    );
    let top = work.write("panel.xdl", &source);
    let result = cli(
        0,
        &[
            "assist",
            &top,
            "--library",
            "events.alerts=examples/imports/alerts.xdl",
            "-P",
            "W=9",
            "--path",
            "AlarmPanel.supply.flags.held",
            "--sample",
            "3",
            "--bit",
            "7",
        ],
    );
    let query = &result["query"];
    assert_eq!(query["parameters"]["W"], 9);
    assert_eq!(query["source"]["library"], "Alerts");
    assert_eq!(query["source"]["public"], false);
    assert_eq!(
        query["other_instances"],
        json!(["AlarmPanel.heat.flags.held"])
    );
    assert_eq!(query["matching_imports"][0]["library"], "Alerts");
    let outputs = query["possible_outputs"].as_array().unwrap();
    assert!(!outputs.is_empty());
    assert!(outputs
        .iter()
        .all(|o| o["bits"] == "0x80" && o["path"] == "AlarmPanel.power_pending"));
}

#[test]
fn both_phases_are_counted_and_invalid_late_rows_never_pass() {
    let work = Work::new("phases");
    let vectors=concat!(
        "{\"inputs\":{\"rst\":1,\"enable\":0,\"clear\":0},\"expect\":{\"value\":0}}\n",
        "{\"inputs\":{\"rst\":0,\"enable\":1,\"clear\":0},\"before\":{\"value\":2},\"expect\":{\"value\":3}}\n");
    let path = work.write("run.jsonl", vectors);
    let args = [
        "assist",
        "examples/counter/next.xdl",
        "--sim",
        &path,
        "--witnesses",
        "1",
        "--limit",
        "1",
    ];
    let result = cli(1, &args);
    let sim = &result["simulation"];
    assert_eq!(sim["first"]["phase"], "before");
    assert_eq!(sim["observations"], 3);
    assert_eq!(sim["differences"], 2);
    assert_eq!(sim["omitted_groups"], 1);
    assert_eq!(sim["witnesses"][0]["stops"], json!(["limit"]));
    work.write(
        "run.jsonl",
        &format!("{vectors}{}\n", r#"{"inputs":{},"inputs":{}}"#),
    );
    let error = cli(2, &args);
    assert_eq!(error["diagnostic"]["code"], "E_VECTOR");
    assert_eq!(error["diagnostic"]["event"]["index"], 3);
}

#[test]
fn events_keep_null_separate_from_wrong_bits_and_follow_the_last_edge() {
    let work = Work::new("events");
    let path = work.write(
        "events.jsonl",
        r#"{"inputs":{"clk":0,"rst_n":1,"enable":1,"d":1},"expect":{"q":0}}
{"inputs":{"clk":1,"rst_n":1,"enable":1,"d":1},"expect":{"q":0}}
{"inputs":{"clk":1,"rst_n":1,"enable":1,"d":0},"expect":{"q":1}}
{"inputs":{"clk":0,"rst_n":0,"enable":1,"d":1},"expect":{"q":1}}
{"inputs":{"clk":1,"rst_n":0,"enable":1,"d":1},"expect":{"q":0}}
"#,
    );
    let top = "examples/clocks/rising.xdl";
    let result = cli(
        1,
        &[
            "assist",
            top,
            "--events",
            &path,
            "--event",
            "3",
            "--path",
            "q",
            "--replace",
            &format!("{top}={top}"),
        ],
    );
    assert_eq!(result["simulation"]["projected_unknown"], 1);
    assert_eq!(result["simulation"]["first"]["bits"], Value::Null);
    assert_eq!(result["query"]["rows"][1]["update"]["event"], 2);
    assert_eq!(result["candidate"]["bits"]["unknown_observations"], 1);
    assert_eq!(result["candidate"]["bits"]["remaining"]["count"], 1);
}

#[test]
fn workspace_lock_and_image_scope_are_checked_for_the_draft() {
    let work = Work::new("workspace");
    fs::create_dir(work.0.join("table")).unwrap();
    for name in [
        "Pair.xdl",
        "xdl.toml",
        "code.hex",
        "table/xdl.toml",
        "table/Table.xdl",
        "table/data words.mem",
    ] {
        fs::copy(
            format!("experiments/stage31editor/fixture/{name}"),
            work.0.join(name),
        )
        .unwrap();
    }
    let manifest = work.0.join("xdl.toml");
    let manifest = manifest.to_str().unwrap();
    let events = work.write(
        "test.jsonl",
        r#"{"inputs":{"clk":0,"rst":0,"addr":1},"expect":{"code":2,"data":3}}"#,
    );
    let args = ["assist", manifest, "--events", &events, "--path", "data"];
    assert_eq!(cli(2, &args)["diagnostic"]["code"], "E_LOCK");
    cli(0, &["project", manifest, "--write-lock"]);
    let report = cli(0, &args);
    assert_eq!(report["images"]["DATA"]["path"], "table/data words.mem");
    let boundary = &report["query"]["rows"].as_array().unwrap().last().unwrap()["boundary"];
    assert_eq!(boundary["image"], "DATA");
    assert_eq!(boundary["init"]["line"], 3);
    let source = work.0.join("table/Table.xdl");
    let draft = work.write(
        "draft.xdl",
        &fs::read_to_string(&source)
            .unwrap()
            .replace("init DATA", "init CODE"),
    );
    // Every word fits, but CODE belongs to the parent, not Table.
    let changed = cli(
        2,
        &[
            args.as_slice(),
            &["--replace", &format!("{}={draft}", source.display())],
        ]
        .concat(),
    );
    assert_eq!(changed["diagnostic"]["code"], "E_IMAGE");
    assert_eq!(changed["diagnostic"]["unit"], "table");
    let baseline = work.write("old.json", &report.to_string());
    let saved = fs::read_to_string(manifest).unwrap();
    work.write("xdl.toml", &format!("{saved}\n"));
    assert_eq!(
        cli(2, &[args.as_slice(), &["--baseline", &baseline]].concat())["diagnostic"]["code"],
        "E_STALE"
    );
    work.write("code.hex", "01\n02\n04\n");
    assert_eq!(cli(2, &args)["diagnostic"]["code"], "E_LOCK");
}

#[test]
fn review_follows_both_callers_and_checks_budget_even_when_outputs_match() {
    let temp = Work::new("review-pair");
    let project = "experiments/stage124/ports/xdl.toml";
    let root = "experiments/stage156";
    let plan = format!("{root}/review.json");
    let args = ["assist", project, "--review", &plan, "--path", "left"];
    let base = cli(0, &args);
    let context = &base["review"]["context"];
    assert_eq!(context["signals"]["readout.a.sample"]["width"], 7);
    assert!(context["signals"].get("readout.busy").is_none());
    let lines = context["lines"].as_array().unwrap();
    assert!(lines
        .iter()
        .any(|l| l["text"].as_str().unwrap().contains("next sample = din")));
    assert!(lines.iter().any(|l| l["text"]
        .as_str()
        .unwrap()
        .contains("inst a = sample_stage")));
    let report = temp.write("base.json", &base.to_string());
    let leaf = "experiments/stage124/ports/sample_stage.xdl";
    let add = format!("{leaf}={root}/add.xdl");
    let duplicate = format!("{leaf}={root}/duplicate.xdl");
    let check = |status: i32, extra: &[&str]| {
        cli(
            status,
            &[args.as_slice(), &["--baseline", &report], extra].concat(),
        )["review"]
            .clone()
    };
    let local = check(0, &["--replace", &add, "--limit", "1"]);
    assert_eq!(local["context"]["truncated"], true);
    assert_eq!(local["impacted_outputs"], json!(["left", "right"]));
    assert_eq!(local["selection"]["selected"], json!(["adjustments"]));
    assert_eq!(local["selection"]["deferred"], json!(["activity"]));
    assert_eq!(local["diff"]["new"]["metrics"]["register_bits"], 14);
    assert_eq!(local["wiring"]["checked"], 2);

    let top = "experiments/stage124/ports/readout.xdl";
    let original = fs::read_to_string(top).unwrap();
    let swapped = temp.write(
        "wrong.xdl",
        &original.replace("din = first", "din = second"),
    );
    let both = check(
        1,
        &[
            "--replace",
            &add,
            "--replace",
            &format!("{top}={swapped}"),
            "--full",
        ],
    );
    assert_eq!(both["overlays"].as_object().unwrap().len(), 2);
    assert_eq!(both["wiring"]["diagnostic"]["code"], "E_WIRING");
    assert_eq!(
        both["tests"]["adjustments"]["diagnostic"]["event"]["index"],
        2
    );
    assert_eq!(both["tests"]["activity"]["status"], "passed");
    assert_eq!(both["draft"], "discarded");

    let expensive = check(1, &["--replace", &duplicate, "--full"]);
    assert_eq!(
        expensive["budget"]["violations"],
        json!([{"metric":"register_bits","max":14,"actual":28}])
    );
    for t in ["activity", "adjustments"] {
        assert_eq!(expensive["tests"][t]["status"], "passed");
    }
    let full = check(0, &["--replace", &add, "--full"]);
    assert_eq!(full["selection"]["deferred"], json!([]));
    assert_eq!(full["tests"]["adjustments"], local["tests"]["adjustments"]);
    assert_eq!(full["tests"]["activity"]["checked"], 2);
    assert_eq!(fs::read_to_string(top).unwrap(), original);
}

#[test]
fn review_pins_all_cases_and_distinguishes_a_local_pass_from_a_full_pass() {
    let t = Work::new("review-stale");
    let source="module top(in a:bit, in b:bit, out left:bit, out right:bit){drive left = b drive right = b}";
    let top = t.write("top.xdl", source);
    let fixed = t.write("draft.xdl", &source.replace("left = b", "left = a"));
    let patch = format!("{top}={fixed}");
    let vector = r#"{"inputs":{"a":0,"b":1},"expect":{"left":0,"right":1}}"#;
    t.write("first.jsonl", vector);
    t.write(
        "deferred.jsonl",
        &vector.replace("\"right\":1", "\"right\":0"),
    );
    let plan = t.write(
        "plan.json",
        r#"{"tests":[
        {"name":"first","outputs":["left"],"events":"first.jsonl"},
        {"name":"second","outputs":["right"],"sim":"deferred.jsonl"}]}"#,
    );
    let args = ["assist", &top, "--review", &plan];
    let snapshot = t.write("base.json", &cli(0, &args).to_string());
    let review = [
        args.as_slice(),
        &["--baseline", &snapshot, "--replace", &patch],
    ]
    .concat();
    let local = cli(0, &review);
    assert_eq!(local["review"]["selection"]["scope"], "focused");
    assert_eq!(local["review"]["tests"]["first"]["checked"], 1);
    let full = cli(1, &[review.as_slice(), &["--full"]].concat());
    assert_eq!(
        full["review"]["tests"]["second"]["diagnostic"]["event"]["signal"],
        "right"
    );
    t.write("deferred.jsonl", vector);
    assert_eq!(cli(2, &review)["diagnostic"]["code"], "E_STALE");
    t.write("base.json", &cli(0, &args).to_string());
    t.write("top.xdl", &format!("{source}\n"));
    assert_eq!(cli(2, &review)["diagnostic"]["code"], "E_STALE");
    t.write("top.xdl", source);
    assert_eq!(
        cli(0, &[review.as_slice(), &["--full"]].concat())["review"]["status"],
        "checked"
    );
}

#[cfg(feature = "native")]
#[test]
fn stream_review_probes_the_replacement_instead_of_the_saved_file() {
    let temp = Work::new("draft-stream");
    let original = fs::read_to_string("experiments/stage150/pair.xdl").unwrap();
    let src = temp.write("pair.xdl", &original);
    let wrong = temp.write("short.xdl", &original.replace("pos = 3", "pos = 2"));
    let spec = fs::read_to_string("experiments/stage150/pair.json").unwrap();
    temp.write("wiring.json", &spec);
    let mut row = json!({"inputs":{"rst":1},"expect":{}});
    for port in ["a", "b"] {
        row["inputs"][format!("{port}_data")] = json!(0);
        row["inputs"][format!("{port}_valid")] = json!(0);
        row["expect"][format!("{port}_ready")] = json!(1);
    }
    for port in ["x", "y"] {
        row["inputs"][format!("{port}_ready")] = json!(1);
        row["expect"][format!("{port}_data")] = json!(0);
        row["expect"][format!("{port}_valid")] = json!(0);
    }
    temp.write("reset.jsonl", &row.to_string());
    let plan = temp.write(
        "tests.json",
        r#"{"tests":[{"name":"reset","sim":"reset.jsonl"}],"wiring":"wiring.json"}"#,
    );
    let args = [
        "assist",
        &src,
        "--library-root",
        "stdlib",
        "--review",
        &plan,
    ];
    let baseline = temp.write("base.json", &cli(0, &args).to_string());
    let check = |candidate: &str, code| {
        cli(
            code,
            &[
                args.as_slice(),
                &[
                    "--baseline",
                    &baseline,
                    "--replace",
                    &format!("{src}={candidate}"),
                ],
            ]
            .concat(),
        )["review"]
            .clone()
    };
    let broken = check(&wrong, 1);
    assert_eq!(broken["tests"]["reset"]["status"], "passed", "{broken}");
    assert_eq!(broken["wiring"]["diagnostic"]["code"], "E_WIRING");
    let fixed = check(&temp.write("fixed.xdl", &(original + "\n")), 0);
    assert_eq!(fixed["wiring"]["status"], "matched", "{fixed}");
    assert!(fixed["wiring"]["stream"].is_object());
    assert_eq!(fixed["wiring"]["unchecked_changes"], json!([]));
}

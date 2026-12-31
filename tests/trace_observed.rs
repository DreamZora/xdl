use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Inputs(PathBuf);
impl Inputs {
    fn new(test: &str) -> Self {
        let p = std::env::temp_dir().join(format!("xumi-observe-{}-{test}", std::process::id()));
        fs::create_dir(&p).unwrap();
        Self(p)
    }
    fn put(&self, file: &str, text: &str) -> String {
        let p = self.0.join(file);
        fs::write(&p, text).unwrap();
        p.into_os_string().into_string().unwrap()
    }
}
impl Drop for Inputs {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn run(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("trace")
        .args(args)
        .arg("--json")
        .output()
        .unwrap()
}
fn ok(args: &[&str]) -> Value {
    let out = run(args);
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}
fn reject(args: &[&str], message: &str) {
    let out = run(args);
    assert!(!out.status.success() && out.stdout.is_empty());
    assert!(
        String::from_utf8_lossy(&out.stderr).contains(message),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
}
fn row<'a>(result: &'a Value, path: &str) -> &'a Value {
    result["rows"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["path"] == path)
        .unwrap()
}

const LANES: &str = "experiments/stage161/lanes.xum";
const EVENTS: &str = "experiments/stage161/lanes.jsonl";
const WRITES: &str = "experiments/stage161/writes.json";

#[test]
fn dual_clock_lane_ownership_and_cancellation() {
    let r = ok(&[
        LANES,
        "--events",
        EVENTS,
        "--sample",
        "10",
        "--path",
        "q",
        "--history",
        "9",
        "--reference",
        WRITES,
    ]);
    assert_eq!(r["scope"], "observed");
    assert_eq!(r["query"]["observed"], 165);
    assert_eq!(r["clocks"][0]["action"], "hold");
    assert_eq!(r["clocks"][1]["action"], "reset");
    let port = row(&r, "lanes.sampled");
    assert_eq!(port["read"]["sample"], 8);
    assert_eq!(port["read"]["edge"], "falling");
    assert_eq!(port["read"]["address"], 1);
    let writes = port["writes"].as_array().unwrap();
    assert_eq!(writes.len(), 2);
    for (w, (sample, bits, owner)) in writes.iter().zip([(6, "0xf", 2), (4, "0xf0", 1)]) {
        assert_eq!(w["sample"], sample);
        assert_eq!(w["bits"], bits);
        assert_eq!(w["owner"]["actual"], owner);
        assert_eq!(w["clock"]["edge"], "rising");
    }
    assert!(r["reference"]
        .as_array()
        .unwrap()
        .iter()
        .all(|x| x["status"] == "matched"));
    let r = ok(&[
        LANES,
        "--events",
        EVENTS,
        "--sample",
        "8",
        "--phase",
        "before",
        "--path",
        "q",
        "--bit",
        "7",
        "--history",
        "4",
        "--reference",
        WRITES,
    ]);
    assert_eq!(r["query"]["observed"], json!({"known":240,"value":160}));
    assert_eq!(r["reference"][2]["status"], "outside_history");
    let port = row(&r, "lanes.sampled");
    assert_eq!(port["read"]["sample"], 5);
    assert_eq!(port["writes"][0]["bits"], "0x80");
    assert_eq!(port["writes"][0]["sample"], 4);
}

#[test]
fn history_limits_and_unknown_selectors_never_invent_a_branch_or_write() {
    let r = ok(&[
        LANES,
        "--events",
        EVENTS,
        "--sample",
        "1",
        "--path",
        "choose",
        "--reference",
        WRITES,
    ]);
    assert_eq!(r["rows"][0]["choices"][0]["selected"], "unknown");
    assert!(r["stopped"]
        .as_array()
        .unwrap()
        .contains(&json!("unknown_control")));
    assert_eq!(r["rows"][0]["value"], json!({"known":0,"value":0}));
    let r = ok(&[
        LANES,
        "--events",
        EVENTS,
        "--sample",
        "8",
        "--path",
        "q",
        "--history",
        "2",
        "--reference",
        WRITES,
    ]);
    assert_eq!(r["reference"][0]["status"], "outside_history");
    assert_eq!(r["reference"][3]["status"], "outside_history");
    assert_eq!(
        row(&r, "lanes.sampled")["remaining"],
        json!({"bits":"0xf0","source":"history"})
    );
    let r = ok(&[
        LANES, "--events", EVENTS, "--sample", "8", "--path", "q", "--limit", "1",
    ]);
    assert_eq!(r["reference"], json!([]));
    assert_eq!(r["stopped"], json!(["limit"]));
}

#[test]
fn missing_write_wrong_tag_and_wrong_mask_are_not_equivalent() {
    let tmp = Inputs::new("memory");
    let path=tmp.put("requirements.json",&json!([
        {"sample":4,"path":"store","address":1,"value":171,"mask":240,"owner":{"path":"source","value":2}},
        {"sample":6,"path":"store","address":1,"value":5,"mask":7},
        {"sample":8,"path":"store","address":1,"value":66},
        {"sample":9,"path":"store","address":1,"value":1},
        {"sample":10,"path":"store","address":1,"value":71}
    ]).to_string());
    let args = [
        LANES,
        "--events",
        EVENTS,
        "--sample",
        "10",
        "--path",
        "choose",
        "--history",
        "9",
        "--reference",
        &path,
    ];
    let r = ok(&args);
    for (item, expected) in r["reference"].as_array().unwrap().iter().zip([
        "wrong_owner",
        "wrong_mask",
        "wrong_address",
        "missing_write",
        "cancelled",
    ]) {
        assert_eq!(item["status"], expected);
    }
    tmp.put(
        "requirements.json",
        r#"[{"sample":1,"path":"q","value":0}]"#,
    );
    reject(&args, "E_REFERENCE");
    tmp.put(
        "requirements.json",
        r#"[{"sample":1,"path":"store","address":1,"address":2,"value":0}]"#,
    );
    reject(&args, "E_REFERENCE");
    let bad = tmp.put(
        "collision.jsonl",
        &fs::read_to_string(EVENTS)
            .unwrap()
            .replace("\"addr\":2", "\"addr\":1"),
    );
    reject(
        &[LANES, "--events", &bad, "--sample", "10", "--path", "q"],
        "E_RAM_COLLISION",
    );
}

#[test]
fn actual_mux_choice_not_equality_distinguishes_hold_and_write() {
    let tmp = Inputs::new("selection");
    let top = tmp.put(
        "slot.xum",
        r#"
      module slot(in clk:clock, in rst:bit, in en:bit, in d:uint[8], out q:uint[8]){
        sync rising(clk) reset high(rst){
          reg saved:uint[8]=0
          let old=saved
          next saved=en ? d : old
          drive q=saved
        }
      }
    "#,
    );
    let data = tmp.put(
        "stim.jsonl",
        r#"{"inputs":{"rst":1,"en":0,"d":0}}
{"inputs":{"rst":0,"en":1,"d":0}}
{"inputs":{"rst":0,"en":0,"d":8}}
"#,
    );
    let r = ok(&[&top, "--sim", &data, "--sample", "3", "--path", "q"]);
    let saved = row(&r, "slot.saved");
    assert_eq!(saved["update"]["effect"], "hold");
    assert_eq!(saved["latest"]["sample"], 2);
    assert_eq!(saved["choices"][0]["selected"], "else");
    assert_eq!(row(&r, "slot.en")["via"], "control");
    assert!(r["rows"]
        .as_array()
        .unwrap()
        .iter()
        .all(|v| v["sample"] != 3 || v["path"] != "slot.d"));
    let reference = tmp.put(
        "tx.json",
        r#"[
        {"sample":2,"path":"saved","value":0,"transaction":"a"},
        {"sample":3,"path":"saved","value":8,"transaction":"b"}
    ]"#,
    );
    let r = ok(&[
        &top,
        "--sim",
        &data,
        "--sample",
        "3",
        "--path",
        "q",
        "--reference",
        &reference,
    ]);
    assert_eq!(r["reference"][0]["status"], "matched");
    assert_eq!(r["reference"][1]["status"], "missing_write");
    assert_eq!(row(&r, "slot.saved")["latest"]["transaction"], "a");
    reject(
        &[
            &top, "--sim", &data, "--sample", "1", "--phase", "before", "--path", "q",
        ],
        "no before",
    );
}

#[test]
fn compact_review_is_a_query_not_a_substitute_for_measurements() {
    let tmp = Inputs::new("compact");
    let mut report = json!({"format":"xumi-assist-v1","review":{"context":{"first":{
        "kind":"sample","phase":"after","index":2,"signal":"left","expected":0,"actual":127,
        "inputs":{"first":127,"second":4,"rst":0}
    }}}});
    let file = tmp.put("report.json", &report.to_string());
    let args = [
        "experiments/stage124/ports/readout.xum",
        "--lib",
        "experiments/stage124/ports/activity.xum",
        "--lib",
        "experiments/stage124/ports/sample_stage.xum",
        "-P",
        "W=7",
        "--mismatch",
        &file,
        "--sim",
        "experiments/stage156/adjustments.jsonl",
    ];
    let r = ok(&args);
    assert_eq!(r["query"]["bits"], "0x7f");
    assert_eq!(row(&r, "readout.first")["value"], 127);
    assert_eq!(row(&r, "readout.a.din")["driver"]["line"], 7);
    report["review"]["context"]["first"]["inputs"]["second"] = json!(1);
    tmp.put("report.json", &report.to_string());
    reject(&args, "E_STALE");
    tmp.put(
        "report.json",
        "E_MISMATCH: sample 2 phase=after signal=left expected=0 actual=42 inputs={}",
    );
    reject(&args, "E_STALE");
}

#[test]
fn synchronization_stages_read_pre_edge_state_across_stopped_clocks() {
    let r = ok(&[
        "examples/clocks/level.xum",
        "--events",
        "examples/clocks/level.jsonl",
        "--path",
        "seen_out",
        "--sample",
        "17",
        "--history",
        "16",
    ]);
    let stages = &row(&r, "LevelBridge.sampled")["stages"];
    assert_eq!(stages[0]["sample"], 17);
    assert_eq!(stages[1]["sample"], 14);
    assert_eq!(row(&r, "LevelBridge.held")["latest"]["sample"], 6);
    assert_eq!(row(&r, "LevelBridge.data_in")["phase"], "before");
}

#[test]
fn simultaneous_read_old_and_read_new_do_not_share_the_same_write() {
    let tmp = Inputs::new("forward");
    let src = include_str!("../examples/storage/ram.xum");
    let events = tmp.put(
        "events.jsonl",
        r#"{"inputs":{"clk":0,"rst":1,"re":0,"raddr":0,"we":0,"waddr":0,"wdata":0,"mask":0}}
{"inputs":{"clk":1,"rst":1,"re":0,"raddr":0,"we":0,"waddr":0,"wdata":0,"mask":0}}
{"inputs":{"clk":0,"rst":0,"re":0,"raddr":0,"we":1,"waddr":0,"wdata":5,"mask":255}}
{"inputs":{"clk":1,"rst":0,"re":0,"raddr":0,"we":1,"waddr":0,"wdata":5,"mask":255}}
{"inputs":{"clk":0,"rst":0,"re":1,"raddr":0,"we":1,"waddr":0,"wdata":7,"mask":255}}
{"inputs":{"clk":1,"rst":0,"re":1,"raddr":0,"we":1,"waddr":0,"wdata":7,"mask":255}}
"#,
    );
    for (mode, want, edge) in [
        ("read_old(cells, raddr, re)", 5, 4),
        ("read_new(cells, raddr, re)", 7, 6),
        ("read_now(cells, raddr)", 7, 6),
    ] {
        let top = tmp.put("Ram.xum", &src.replace("read_old(cells, raddr, re)", mode));
        let r = ok(&[
            &top,
            "--events",
            &events,
            "--path",
            "q",
            "--sample",
            "6",
            "--history",
            "5",
        ]);
        assert_eq!(r["query"]["observed"], want);
        assert_eq!(row(&r, "Ram.result")["writes"][0]["sample"], edge);
    }
}

#[test]
fn missing_ram_write_preserves_disabled_control_but_never_invents_data() {
    let tmp = Inputs::new("disabled");
    let input = include_str!("../experiments/stage161/lanes.jsonl");
    let modified = input.replace(
        r#""source":2,"addr":1,"save":1"#,
        r#""source":2,"addr":1,"save":0"#,
    );
    let events = tmp.put("drop.jsonl", &modified);
    let r = ok(&[
        LANES,
        "--events",
        &events,
        "--sample",
        "8",
        "--path",
        "q",
        "--history",
        "7",
        "--reference",
        WRITES,
    ]);
    assert_eq!(r["reference"][1]["status"], "missing_write");
    assert_eq!(row(&r, "lanes.accept_data")["value"], 0);
    assert_eq!(row(&r, "lanes.save")["sample"], 6);
    let q = row(&r, "lanes.sampled");
    assert_eq!(q["writes"].as_array().unwrap().len(), 1);
    assert_eq!(
        q["remaining"],
        json!({"bits":"0xf","source":"uninitialized"})
    );
}

#[test]
fn trace_accepts_an_event_diagnostic_with_an_unknown_port() {
    let tmp = Inputs::new("mismatch");
    let events = tmp.put(
        "events.jsonl",
        &include_str!("../experiments/stage161/lanes.jsonl").replacen("\"q\":null", "\"q\":255", 1),
    );
    let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .args([LANES, "--events", &events])
        .output()
        .unwrap();
    assert!(!result.status.success());
    let error = tmp.put("error", &String::from_utf8(result.stderr).unwrap());
    let r = ok(&[LANES, "--events", &events, "--mismatch", &error]);
    assert_eq!(r["query"]["sample"], 1);
    assert_eq!(r["query"]["observed"], json!({"value":0,"known":0}));
    assert_eq!(r["query"]["projected_unknown"], true);
    reject(
        &[LANES, "--sim", &events, "--mismatch", &error],
        "E_MISMATCH",
    );
}

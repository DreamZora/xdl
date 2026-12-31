//! Compare actual observations with independent values, including the first
//! wrong phase, reset-delimited transaction identities and offline replay.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Output};

struct Case(PathBuf);

impl Drop for Case {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

impl Case {
    fn new(name: &str, old: &str, new: &str, input: &str) -> Self {
        let case =
            Self(std::env::temp_dir().join(format!("xumi-diff-{name}-{}", std::process::id())));
        fs::create_dir(&case.0).unwrap();
        case.write("old.xum", old);
        case.write("new.xum", new);
        case.write("rows", input);
        case
    }

    fn write(&self, path: &str, text: &str) {
        fs::write(self.0.join(path), text).unwrap();
    }

    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(&self.0)
            .arg("diff")
            .args(args)
            .arg("--json")
            .output()
            .unwrap()
    }

    fn report(&self, args: &[&str]) -> Value {
        let result = self.run(args);
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stderr)
        );
        let report: Value = serde_json::from_slice(&result.stdout).unwrap();
        assert_eq!(report["format"], "xumi-diff-v1");
        report
    }

    fn fail(&self, args: &[&str], error: &str) {
        let out = self.run(args);
        assert_eq!(out.status.code(), Some(1));
        assert!(out.stdout.is_empty());
        let actual = String::from_utf8(out.stderr).unwrap();
        assert!(actual.contains(error), "{actual}");
    }
}

const SHIFT: &str =
    "module sender(in clk:clock,in rst:bit,in v:bit,in d:uint[8],out mark:bit,out q:uint[8]){
    sync rising(clk) reset high(rst){
        reg first:uint[8]=0
        reg valid:bit=0
        reg second:uint[8]=0
        reg delayed:bit=0
        next first=d next second=first next valid=v next delayed=valid
        drive q=first drive mark=valid
    }
}";

const INPUT: &str = r#"{"inputs":{"rst":1,"v":0,"d":0},"expect":{"q":0,"mark":0}}
{"inputs":{"rst":0,"v":1,"d":77}}
{"inputs":{"rst":0,"v":0,"d":0},"before":{"q":77,"mark":1}}
{"inputs":{"rst":0,"v":0,"d":0}}
"#;

#[test]
fn phase_before_uses_current_inputs_and_precommit_state() {
    let new = SHIFT.replace("drive q=first", "drive q=v ? first : 0");
    let case = Case::new("before", SHIFT, &new, INPUT);
    let report = case.report(&[
        "old.xum",
        "new.xum",
        "--sim",
        "rows",
        "--state",
        "first",
        "--transaction",
        "mark:q",
    ]);
    let b = &report["behavior"];
    let diff = &b["first_difference"];
    assert_eq!(diff["index"], 3);
    assert_eq!(diff["phase"], "before");
    assert_eq!(diff["old"], 77);
    assert_eq!(diff["new"], 0);
    assert_eq!(diff["inputs"]["v"], 0);
    assert_eq!(diff["old_source"]["line"], 8);
    assert_eq!(b["checked_old"], 2);
    assert_eq!(b["after"]["status"], "matching");
    assert_eq!(b["state"]["status"], "matching");
    assert_eq!(
        b["transactions"][0]["first_difference"]["old"],
        json!({"q":77})
    );
}

#[test]
fn a_shift_is_not_a_payload_mismatch_and_a_reset_breaks_pairing() {
    let late = SHIFT.replace(
        "drive q=first drive mark=valid",
        "drive q=second drive mark=delayed",
    );
    let case = Case::new("shifts", SHIFT, &late, INPUT);
    let args = [
        "old.xum",
        "new.xum",
        "--sim",
        "rows",
        "--delay",
        "q=1",
        "--transaction",
        "mark:q",
    ];
    let report = case.report(&args);
    let b = &report["behavior"];
    assert_eq!(b["first_difference"]["index"], 2);
    assert_eq!(b["delays"]["q"]["status"], "matching");
    assert_eq!(b["delays"]["q"]["compared"], 2);
    assert_eq!(b["delays"]["q"]["tail"], 1);
    assert_eq!(b["transactions"][0]["status"], "matching");
    assert_eq!(b["transactions"][0]["first_shift"], json!([3, 4]));
    let window = INPUT.lines().take(3).collect::<Vec<_>>().join("\n");
    case.write("rows", &format!("{window}\n{INPUT}"));
    let report = case.report(&args);
    let tx = &report["behavior"]["transactions"][0];
    assert_eq!(tx["status"], "unmatched");
    assert_eq!(tx["unmatched_old"], 1);
    assert_eq!(tx["first_unmatched"]["index"], 3);
    assert_eq!(tx["first_unmatched"]["reason"], "reset");
    assert_eq!(tx["first_shift"], json!([6, 7]));
    assert_eq!(report["behavior"]["delays"]["q"]["compared"], 3);
}

#[test]
fn unknown_ports_compare_their_bit_masks_instead_of_two_nulls() {
    let old = "module word(in clk:clock,in d:bit @r,out q:uint[2] @r){
        domain r=rising(clk) reset none
        sync r {reg s:uint[2] next s=cat(bit_at(s,0),d) drive q=s}
    }";
    let new = old.replace("cat(bit_at(s,0),d)", "cat(d,bit_at(s,0))");
    let case = Case::new(
        "masks",
        old,
        &new,
        r#"{"inputs":{"clk":0,"d":1},"expect":{"q":null}}
{"inputs":{"clk":1,"d":1},"expect":{"q":null}}"#,
    );
    let report = case.report(&["old.xum", "new.xum", "--events", "rows"]);
    let b = &report["behavior"];
    assert_eq!(b["before"]["status"], "unknown");
    assert_eq!(b["after"]["unknown"], 2);
    let diff = &b["first_difference"];
    assert_eq!(diff["index"], 2);
    assert_eq!(diff["old"], json!({"known":1,"value":1,"width":2}));
    assert_eq!(diff["new"], json!({"known":2,"value":2,"width":2}));
}

#[test]
fn multicycle_reset_stalls_and_simultaneous_edges_use_only_the_selected_clock() {
    let pair = "module pair(in a:clock,in b:clock,in rst:reset,out x:bit @p,out y:bit @n){
        domain p = rising(a) reset async_sync high(rst)
        domain n = falling(b) reset async_sync high(rst)
        sync p { reg first:bit=1 next first=1 drive x=first }
        sync n { reg second:bit=1 next second=0 drive y=second }
    }";
    let rows = [
        "011", "100", "100", "010", "100", "010", "100", "100", "010",
    ]
    .into_iter()
    .map(|levels| {
        let [a, b, rst] = levels.as_bytes() else {
            unreachable!()
        };
        json!({"inputs":{"a":a-48,"b":b-48,"rst":rst-48}}).to_string()
    })
    .collect::<Vec<_>>()
    .join("\n");
    let case = Case::new("domains", pair, pair, &rows);
    let args = [
        "old.xum",
        "new.xum",
        "--events",
        "rows",
        "--transaction",
        "x:x",
    ];
    case.fail(&args, "ambiguous clock");
    let report = case.report(&[&args[..], &["--clock", "a"]].concat());
    let b = &report["behavior"];
    assert_eq!(b["transactions"][0]["old"], 1);
    assert_eq!(b["transactions"][0]["status"], "matching");
    assert_eq!(b["before"]["unknown"], 2);
}

#[test]
fn bundle_replays_offline_and_live_repair_must_keep_old_inputs() {
    let source = "import box.cells
    module top[W:pos=8](in d:uint[W],out q:uint[W]) {
        inst unit=cells.pass[W=W](d=d)
        drive q=unit.q
    }";
    let case = Case::new(
        "closure",
        source,
        &source.replace("q=unit.q", "q=unit.q ^ 1"),
        r#"{"inputs":{"d":340282366920938463463374607431768211456}}
{"inputs":{"d":4}}
{"inputs":{"d":6}}"#,
    );
    fs::create_dir(case.0.join("box")).unwrap();
    case.write(
        "box/cells.xum",
        r#"library cells {export pass from "pass.xum"}"#,
    );
    case.write(
        "box/pass.xum",
        "module pass[W:pos=8](in d:uint[W],out q:uint[W]) {drive q=d}",
    );
    let common = ["old.xum", "new.xum", "--library-root", ".", "-P", "W=129"];
    let args = [
        &common[..],
        &[
            "--sim",
            "rows",
            "--capture",
            "case.json",
            "--state",
            "unit.q",
        ],
    ]
    .concat();
    let before = case.report(&args);
    assert_eq!(
        before["behavior"]["first_difference"]["new"].to_string(),
        "340282366920938463463374607431768211457"
    );
    case.fail(&args, "E_BUNDLE");
    case.write("rows", "invalid");
    case.write("new.xum", source);
    let edited = [&common[..], &["--replay-bundle", "case.json"]].concat();
    let after = case.report(&edited);
    assert_eq!(after["behavior"]["baseline_verified"], true);
    assert_eq!(after["behavior"]["rows"], 3);
    assert_eq!(after["behavior"]["different"], false);
    case.write("old.xum", &format!("// changed\n{source}"));
    case.fail(&edited, "E_STALE");
    fs::remove_dir_all(case.0.join("box")).unwrap();
    let offline = ["--replay-bundle", "case.json"];
    let replay = case.report(&offline);
    assert_eq!(replay["behavior"]["reproduced"], true);
    assert_eq!(
        replay["behavior"]["first_difference"],
        before["behavior"]["first_difference"]
    );
    let mut bundle: Value =
        serde_json::from_slice(&fs::read(case.0.join("case.json")).unwrap()).unwrap();
    bundle["case"]["stimulus"] = json!("{}");
    case.write("case.json", &bundle.to_string());
    case.fail(&offline, "E_BUNDLE");
}

#[test]
fn vector_or_contract_errors_never_emit_an_incomplete_comparison() {
    let case = Case::new("strict", SHIFT, SHIFT, INPUT);
    let args = ["old.xum", "new.xum", "--sim", "rows"];
    for (option, arg, error) in [
        ("--events", "rows", "conflicting"),
        ("--transaction", "q:mark", "one bit"),
        ("--delay", "v=1", "requires an output"),
        ("--observe", "none", "expected output"),
        ("--state", "missing", "E_PROBE"),
    ] {
        case.fail(&[&args[..], &[option, arg]].concat(), error);
    }
    case.write("rows", &INPUT.replace("\"q\":77", "\"q\":11"));
    case.fail(
        &[&args[..], &["--capture", "failure"]].concat(),
        "sample 3: old: E_MISMATCH",
    );
    let replay = case.report(&["--replay-bundle", "failure"]);
    assert!(replay["behavior"]["error"]
        .as_str()
        .unwrap()
        .contains("expected=11 actual=77"));
    case.write("rows", r#"{"inputs":{"rst":1,"d":4,"d":1,"v":0}}"#);
    case.fail(&args, "duplicate port");
    case.write("rows", &format!("{INPUT}invalid"));
    case.fail(&args, "sample 5: E_VECTOR");
    case.write("rows", INPUT);
    let ok = case.report(&args);
    assert_eq!(ok["changed"], false);
    assert_eq!(ok["behavior"]["different"], false);
}

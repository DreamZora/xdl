//! A display limit never changes which pins, tests or budgets are checked.
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;
use std::process::Command;

struct Work(PathBuf);
impl Work {
    fn new(task: &str) -> Self {
        let path = std::env::temp_dir().join(format!("review {task} {}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn write(&self, name: &str, text: &str) -> String {
        let path = self.0.join(name);
        fs::write(&path, text).unwrap();
        path.to_str().unwrap().to_owned()
    }
}

impl Drop for Work {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn assist(code: i32, args: &[&str]) -> Value {
    let out = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("assist")
        .args(args)
        .output()
        .unwrap();
    assert_eq!(
        out.status.code(),
        Some(code),
        "{}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    serde_json::from_slice(&out.stdout).unwrap()
}

#[cfg(all(feature = "named-data", feature = "static-generate"))]
#[test]
fn fused_array_views_keep_their_own_driver_lines() {
    let w = Work::new("views");
    let plan = w.write(
        "plan.json",
        r#"{"tests":[{"name":"reset","sim":"sample.jsonl"}]}"#,
    );
    w.write(
        "sample.jsonl",
        r#"{"inputs":{"rst":1,"take":0,"a":1,"b":2,"mask":0},"expect":{"q":0,"carry":0}}"#,
    );
    let result = assist(
        0,
        &[
            "experiments/stage144/Trial.xum",
            "-P",
            "N=4",
            "--review",
            &plan,
            "--path",
            "row$gen$2",
        ],
    );
    let context = &result["review"]["context"];
    assert_eq!(context["signals"]["Trial.row$gen$2"]["array_view"], true);
    assert!(context["lines"]
        .as_array()
        .unwrap()
        .iter()
        .any(|row| row["text"].as_str().unwrap().contains("array_set(row[i]")));
}

#[test]
fn compact_context_can_be_expanded_or_replaced_without_changing_checks() {
    let w = Work::new("compact");
    let plan = "experiments/stage156/review.json";
    let args = [
        "experiments/stage124/ports/xumi.toml",
        "--review",
        plan,
        "--compact",
    ];
    let first = assist(0, &[args.as_slice(), &["--limit", "1"]].concat());
    let brief = &first["review"]["context"];
    assert_eq!(brief["truncated"], true);
    assert_eq!(brief["first"]["test"], "adjustments");
    assert_eq!(brief["first"]["index"], 2);
    assert_eq!(brief["first"]["phase"], "after");
    assert_eq!(brief["first"]["bits"], "0x7f");
    assert_eq!(brief["history"]["stopped"], json!(["limit"]));
    let base = w.write("snapshot", &first.to_string());
    let resume = [args.as_slice(), &["--baseline", &base]].concat();
    let expanded = assist(0, &[resume.as_slice(), &["--history", "4"]].concat());
    assert_eq!(expanded["snapshot"], first["snapshot"]);
    let context = &expanded["review"]["context"];
    assert_eq!(context["truncated"], false);
    assert_eq!(context["first"], brief["first"]);
    assert_eq!(context["roots"], json!(["readout.left"]));
    assert_eq!(
        context["signals"]["readout.a.sample"]["control"],
        json!(["readout.a.clk", "readout.a.rst"])
    );
    assert_eq!(
        context["signals"]["readout.a.sample"]["data"],
        json!(["readout.a.din"])
    );
    assert!(context["lines"]
        .as_object()
        .unwrap()
        .values()
        .flat_map(|lines| lines.as_array().unwrap())
        .any(|row| row[0] == 4 && row[1].as_str().unwrap().contains("next sample = din")));

    let patch = "experiments/stage124/ports/sample_stage.xum=experiments/stage156/add.xum";
    let fixed = assist(
        0,
        &[resume.as_slice(), &["--replace", patch, "--limit", "1"]].concat(),
    );
    let preview = &fixed["review"];
    assert_eq!(preview["context"]["first"], Value::Null);
    assert_eq!(preview["selection"]["deferred"], json!(["activity"]));
    assert_eq!(preview["wiring"]["checked"], 2);
    let changes = &preview["diff"]["changes"];
    assert_eq!(preview["diff"]["format"], "xumi-diff-compact-v1");
    assert_eq!(
        changes[0]["paths"],
        json!(["readout.a.sample", "readout.b.sample"])
    );
    let plain = assist(
        0,
        &[&args[..3], &["--baseline", &base, "--replace", patch]].concat(),
    );
    assert_eq!(plain["review"]["diff"]["format"], "xumi-diff-v1");
    assert_eq!(
        plain["review"]["diff"]["changes"].as_array().unwrap().len(),
        2
    );
    for name in ["selection", "impacted_outputs", "budget", "wiring", "tests"] {
        assert_eq!(plain["review"][name], preview[name]);
    }
}

#[test]
fn first_is_bound_to_the_actual_draft_and_plan_order_not_sorted_test_names() {
    let w = Work::new("draft");
    let src = "module gate(in sel:bit,in data:bit,out q:bit){ drive q = sel ? data : 0 }";
    let top = w.write("gate.xum", src);
    let wrong = w.write("bad.xum", &src.replace("sel ? data : 0", "sel ? 0 : data"));
    let plan = w.write(
        "plan.json",
        r#"{"tests":[{"name":"z","sim":"both"},{"name":"a","sim":"low"}]}"#,
    );
    w.write("both", r#"{"inputs":{"sel":1,"data":1},"expect":{"q":1}}"#);
    w.write("low", r#"{"inputs":{"sel":0,"data":1},"expect":{"q":0}}"#);
    let args = [&top[..], "--review", &plan, "--compact"];
    let base = w.write("start", &assist(0, &args).to_string());
    let replacement = format!("{top}={wrong}");
    let draft = [
        args.as_slice(),
        &["--replace", &replacement, "--baseline", &base],
    ]
    .concat();
    let changed = assist(1, &draft);
    let view = &changed["review"]["context"];
    assert_eq!(view["first"]["test"], "z");
    assert_eq!(view["first"]["actual"], 0);
    assert_eq!(view["first"]["expected"], 1);
    assert_eq!(view["signals"]["gate.q"]["control"], json!(["gate.sel"]));
    assert_eq!(view["signals"]["gate.q"]["data"], json!(["gate.data"]));
    assert!(view["lines"][&top][0][1]
        .as_str()
        .unwrap()
        .contains("sel ? 0 : data"));
    w.write("low", "{}");
    assert_eq!(assist(2, &draft)["diagnostic"]["code"], "E_STALE");
}

#[test]
fn event_history_distinguishes_unknown_and_does_not_advance_on_idle_clocks() {
    let w = Work::new("events");
    let plan = w.write(
        "plan.json",
        r#"{"tests":[{"name":"idle","events":"events"}]}"#,
    );
    let event = r#"{"inputs":{"clk":0,"rst_n":1,"enable":1,"d":1},"expect":{"q":0}}"#;
    w.write("events", event);
    let args = ["examples/clocks/rising.xum", "--review", &plan, "--compact"];
    let unknown = assist(0, &args);
    let first = &unknown["review"]["context"]["first"];
    assert_eq!(first["kind"], "event");
    assert_eq!(first["actual"], Value::Null);
    assert_eq!(first["bits"], Value::Null);
    w.write(
        "events",
        r#"{"inputs":{"clk":0,"rst_n":1,"enable":1,"d":1}}
{"inputs":{"clk":1,"rst_n":1,"enable":1,"d":1}}
{"inputs":{"clk":1,"rst_n":1,"enable":1,"d":0},"expect":{"q":0}}"#,
    );
    let known = assist(0, &args);
    let ctx = &known["review"]["context"];
    assert_eq!(ctx["first"]["index"], 3);
    assert_eq!(ctx["first"]["bits"], "0x1");
    let register = &ctx["history"]["rows"][1];
    assert_eq!(register[0], "EdgeSample.sample");
    assert_eq!(register[6]["event"], 2);
    assert_eq!(register[6]["action"], "capture");
}

#[test]
fn resident_review_consumes_the_same_snapshot_and_reports_invalid_history() {
    use std::io::Write;
    use std::process::Stdio;
    let project = "experiments/stage124/ports/xumi.toml";
    let plan = "experiments/stage156/review.json";
    let cli = assist(0, &[project, "--review", plan, "--compact"]);
    let mut child = Command::new(env!("CARGO_BIN_EXE_xumi"))
        .arg("--session-v1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    for req in [
        json!({"plan":plan,"history":1}),
        json!({"plan":plan,"compact":true,"history":33}),
        json!({"plan":plan,"compact":true,"history":1,"baseline":cli["snapshot"]}),
        json!({"plan":plan,"compact":true,"limit":1,"baseline":cli["snapshot"]}),
    ] {
        writeln!(input, "{}", json!({"top":project,"version":1,"review":req})).unwrap();
    }
    drop(input);
    let output = child.wait_with_output().unwrap();
    assert_eq!(output.status.code(), Some(1));
    let replies: Vec<_> = serde_json::Deserializer::from_slice(&output.stdout)
        .into_iter::<Value>()
        .map(Result::unwrap)
        .collect();
    assert_eq!(replies.len(), 4);
    for r in &replies[..2] {
        assert_eq!(r["diagnostic"]["code"], "E_REQUEST");
    }
    assert_eq!(replies[2]["review"], cli["review"]);
    assert_eq!(replies[3]["review"]["context"]["truncated"], true);
    assert_eq!(replies[3]["snapshot"], cli["snapshot"]);
}

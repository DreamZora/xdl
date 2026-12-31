//! Read-only in-design checks have their own state, not register outputs.
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::project::{Build, Project};
use xumi::sim::Values;
use xumi::verification::Sampling;

fn row<const N: usize>(pins: [(&str, u32); N]) -> xumi::Result<Values> {
    Ok(pins
        .into_iter()
        .map(|(k, v)| (k.to_owned(), v.into()))
        .collect())
}

const TOP: &str = "module Top(in clk:clock,in rst:bit,in a:bit,in b:bit,out q:bit) {
  sync rising(clk) reset high(rst) {
    inst left = Leaf(c=clk,r=rst,d=a)
    inst right = Leaf(c=clk,r=rst,d=b)
    drive q = left.y & right.y
  }
}";
const LEAF: &str = "module Leaf[D:pos=1](in c:clock,in r:bit,in d:bit,out y:bit) {
  sync rising(c) reset high(r) { reg x:bit=0 next x=d drive y=x }
  verify rising(c) before reset high(r) {
    assert old: x == past(d,D)
    assume idle: !d
    assert zero: !y
    cover activity: x
  }
}";

fn pair(project: &mut Project, leaf: &str) -> xumi::Result<Build> {
    project.build(
        &BTreeMap::from([("top".into(), TOP.into()), ("leaf".into(), leaf.into())]),
        "top",
        &Values::new(),
    )
}

fn paired_run(b: &Build, mode: Sampling) -> Value {
    b.verify_vectors(
        mode,
        [(1, 0), (0, 1), (0, 0), (0, 1)].map(|(r, v)| row([("rst", r), ("a", 0), ("b", v)])),
    )
    .unwrap()
}

#[test]
fn renamed_pins_and_child_state_are_local_even_after_an_assumption_failure() {
    let mut project = Project::default();
    let original = pair(&mut project, LEAF).unwrap();
    let report = paired_run(&original, Sampling::Sim);
    assert_eq!(report["first"]["row"], 2);
    assert_eq!(report["first"]["status"], "assumption_failed");
    assert_eq!(report["status"], "failed");
    assert_eq!(report["rules"][2]["status"], "bounded_pass");
    assert_eq!(report["rules"][3]["status"], "uncovered");
    let right = &report["rules"][6];
    assert_eq!(right["instance"], "Top.right");
    assert_eq!(right["first"]["source"], "leaf");
    assert_eq!(right["first"]["row"], 3);
    assert_eq!(right["first"]["values"], json!({"x":1,"y":1,"d":0}));
    assert_eq!(right["first"]["history"]["past(d, 1)"], 1);
    assert_eq!(report["rules"][5]["assumption_violations"], 2);
    assert_eq!(report["rules"][7]["hits"], 1);
    #[cfg(feature = "llvm-orc")]
    {
        let mut jit = paired_run(&original, Sampling::Orc);
        assert_eq!(jit["engine"], "orc");
        jit["engine"] = json!("interpreter");
        assert_eq!(report, jit);
    }
    let error = pair(&mut project, &LEAF.replace("past(d,D)", "past(bad,D)")).unwrap_err();
    assert_eq!(error.code, "E_VERIFY");
    assert_eq!(error.source.as_deref(), Some("leaf"));
    assert_eq!(error.at.line, 4);
    let edited = pair(&mut project, &LEAF.replace("!y", "y == x")).unwrap();
    assert_eq!(
        paired_run(&edited, Sampling::Sim)["status"],
        "assumption_failed"
    );
    assert_eq!(edited.dump(), original.dump());
    for target in ["v", "sv", "rtlil", "gates"] {
        assert_eq!(
            edited.rtl(target, true, false).unwrap(),
            original.rtl(target, true, false).unwrap()
        );
    }
    let restored = pair(&mut project, LEAF).unwrap();
    assert_eq!(paired_run(&restored, Sampling::Sim), report);
    assert_eq!(restored.verification_ir(), original.verification_ir());
}

fn checked(text: &str) -> xumi::Result<Build> {
    Project::default().build(
        &BTreeMap::from([("test".into(), text.into())]),
        "test",
        &Values::new(),
    )
}

#[test]
fn bad_clock_control_history_type_or_rule_name_rejected_without_simulation() {
    for (before, after, code) in [
        ("verify rising", "verify falling", "E_VERIFY"),
        ("before reset high", "before reset low", "E_VERIFY"),
        ("past(d,D)", "past(d,0)", "E_VERIFY"),
        ("past(d,D)", "past(d,4097)", "E_VERIFY"),
        ("past(d,D)", "past(d,d)", "E_CONST"),
        ("past(d,D)", "past(!d,D)", "E_VERIFY"),
        ("assert zero: !y", "assert zero: y == 2", "E_RANGE"),
        ("assert zero: !y", "assert zero: y within 1", "E_VERIFY"),
        (
            "assert zero: !y",
            "assert zero: y when d within 4097",
            "E_VERIFY",
        ),
        ("cover activity", "cover zero", "E_DUP"),
    ] {
        let e = checked(&LEAF.replace(before, after)).unwrap_err();
        assert_eq!(e.code, code, "{after}: {e:?}");
    }
}

#[test]
fn window_pauses_not_ages_and_reset_or_cancel_clear_pending_and_history() {
    let design = checked(
        "module Window(in c:clock,in r:bit,in run:bit,in drop:bit,in ok:bit,
      in req:bit,in ack:bit,out y:bit) {
        sync rising(c) reset high(r) { drive y=ack }
        verify rising(c) before reset high(r) enable(run) cancel(drop) require(ok) {
            assert due: y when req within 1
            assert held: stable(req) when past(req,1)
        }
    }",
    )
    .unwrap();
    let run = |rows: &[(u32, u32, u32, u32, u32, u32)]| {
        design
            .verify_vectors(
                Sampling::Sim,
                rows.iter().map(|&(r, en, d, p, q, a)| {
                    row([
                        ("r", r),
                        ("run", en),
                        ("drop", d),
                        ("ok", p),
                        ("req", q),
                        ("ack", a),
                    ])
                }),
            )
            .unwrap()
    };
    let reset = (1, 1, 0, 1, 0, 0);
    let ask = (0, 1, 0, 1, 1, 0);
    let pause = (0, 0, 0, 0, 0, 0);
    let idle = (0, 1, 0, 1, 0, 0);
    let stop = (0, 0, 1, 0, 0, 0);
    let lost = (0, 1, 0, 0, 1, 0);
    let late = run(&[reset, ask, pause, idle]);
    assert_eq!(late["first"]["name"], "due");
    assert_eq!(late["first"]["trigger"], 2);
    assert_eq!(late["first"]["row"], 4);
    assert_eq!(late["rules"][0]["paused"], 1);
    assert_eq!(late["rules"][1]["failures"], 1);
    let lost = run(&[reset, ask, pause, lost]);
    assert_eq!(lost["status"], "assumption_failed");
    assert_eq!(lost["rules"][0]["interrupted"], 1);
    let stopped = run(&[reset, ask, stop, ask, reset, idle, ask]);
    assert_eq!(stopped["status"], "truncated");
    assert_eq!(stopped["rules"][0]["triggered"], 3);
    assert_eq!(stopped["rules"][0]["cancelled"], 2);
    assert_eq!(stopped["rules"][0]["reset_cancelled"], 1);
    assert_eq!(stopped["rules"][1]["warmup"], 3);
    assert_eq!(stopped["rules"][1]["status"], "untriggered");
    assert_eq!(stopped["first"]["trigger"], 7);
}

#[test]
fn simultaneous_event_follows_local_release_and_does_not_sample_stopped_clocks() {
    let text =
        "module Clocks(in ca:clock,in cb:clock,in n:reset,in d:bit @a,out y:bit @a,out z:bit @b){
        domain a=rising(ca) reset async_sync low(n)
        domain b=falling(cb) reset async_sync low(n)
        sync a {reg q:bit=0 next q=d drive y=q}
        sync b {reg t:bit=0 next t=!t drive z=t}
        verify rising(ca) before reset low(n) { assert prev: q == past(d,1) }
        verify falling(cb) after reset low(n) { assert toggle: !stable(t) }
    }";
    let design = checked(text).unwrap();
    let rows = [
        (0, 1, 0),
        (1, 0, 1),
        (0, 1, 1),
        (1, 0, 1),
        (0, 1, 1),
        (1, 0, 1),
        (0, 0, 1),
        (1, 0, 1),
        (0, 1, 1),
        (1, 0, 1),
        (1, 0, 0),
    ];
    let report = design
        .verify_vectors(
            Sampling::Events,
            rows.map(|(a, b, n)| row([("ca", a), ("cb", b), ("n", n), ("d", 1)])),
        )
        .unwrap();
    assert_eq!(report["status"], "bounded_pass");
    assert_eq!(report["rules"][0]["resets"], 2);
    assert_eq!(report["rules"][0]["checked"], 2);
    assert_eq!(report["rules"][1]["checked"], 1);
    assert_eq!(
        checked(&text.replace("!stable(t)", "!stable(q)"))
            .unwrap_err()
            .code,
        "E_CDC"
    );
}

#[test]
fn cold_data_and_control_are_unknown_not_success_or_cancel() {
    let text = "module Cold(in c:clock,out y:bit @a) {
        domain a = rising(c) reset none
        sync a { reg q:bit next q=1 drive y=q }
        verify rising(c) before reset none enable(q) { assert live: q }
        verify rising(c) before reset none { assert cold: y }
    }";
    let d = checked(text).unwrap();
    let report = d
        .verify_vectors(Sampling::Events, [0, 1, 0, 1].map(|c| row([("c", c)])))
        .unwrap();
    assert_eq!(report["status"], "unknown");
    assert_eq!(report["rules"][0]["first"]["reason"], "control");
    assert_eq!(report["rules"][0]["checked"], 1);
    assert_eq!(report["rules"][1]["first"]["row"], 2);
    assert_eq!(report["replay"].as_array().unwrap().len(), 2);
}

#[test]
fn signed_comparisons_keep_bits_and_unsigned_mixing_is_rejected() {
    let text = "module Signed(in c:clock,in r:bit,in d:sint[4],out y:sint[4]) {
        sync rising(c) reset high(r) { drive y=d }
        verify rising(c) before reset high(r) { assert negative: y < 0 cover min: y == -8 }
    }";
    let d = checked(text).unwrap();
    let report = d
        .verify_vectors(
            Sampling::Sim,
            [(1, 0), (0, 8), (0, 15), (0, 0)].map(|(r, d)| row([("r", r), ("d", d)])),
        )
        .unwrap();
    assert_eq!(report["first"]["row"], 4);
    assert_eq!(report["rules"][1]["hits"], 1);
    assert_eq!(
        checked(&text.replace("-8", "8")).unwrap_err().code,
        "E_RANGE"
    );
}

#[test]
fn cli_emits_verification_and_probe_values_without_extra_hardware_ports() {
    let dir = "experiments/stage127";
    let run = |args: &[&str]| {
        std::process::Command::new(env!("CARGO_BIN_EXE_xumi"))
            .current_dir(dir)
            .arg("blower.xum")
            .args(args)
            .output()
            .unwrap()
    };
    let emitted = run(&["--emit", "verification"]);
    let ir: Value = serde_json::from_slice(&emitted.stdout).unwrap();
    assert_eq!(ir["format"], "xumi-verification-v1");
    let checked = run(&["--sim", "blower.jsonl", "--verify"]);
    let report: Value = serde_json::from_slice(&checked.stdout).unwrap();
    assert_eq!(report["status"], "bounded_pass");
    assert_eq!(report["rules"][0]["cancelled"], 2);
    let probed = run(&["--sim", "blower.jsonl", "--probe", "blower.pending"]);
    let output = String::from_utf8(probed.stdout).unwrap();
    let second: Value = serde_json::from_str(output.lines().nth(1).unwrap()).unwrap();
    assert_eq!(second["before"]["blower.pending"], 0);
    assert_eq!(second["after"]["blower.pending"], 1);
    let invalid = run(&["--sim", "blower.jsonl", "--probe", "blower.missing"]);
    assert!(!invalid.status.success());
    assert!(String::from_utf8_lossy(&invalid.stderr).contains("E_PROBE"));
}

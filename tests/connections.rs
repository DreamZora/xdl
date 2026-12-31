//! Only cycles of combinational drivers are illegal. Registers break the path.
use std::collections::BTreeMap;
use xumi::project::Project;
use xumi::sim::{EventInterpreter, Interpreter, Values};

fn pins(values: &[(&str, u32)]) -> Values {
    values
        .iter()
        .map(|(k, v)| (k.to_string(), (*v).into()))
        .collect()
}

const LANE: &str = "module Lane(in a:bit,in b:bit,out p:bit,out q:bit){
    drive p = !a
    drive q = b
}";

#[test]
fn independent_ports_allow_a_bidirectional_pair_in_either_order() {
    for (a, b) in [
        ("inst a=Lane(a=x,b=b.q)", "inst b=Lane(a=a.p,b=y)"),
        ("inst b=Lane(a=a.p,b=y)", "inst a=Lane(a=x,b=b.q)"),
    ] {
        let top = format!(
            "module T(in x:bit, in y:bit,out m:bit,out n:bit){{
          let predicted = !b.p
          {a}
          {b}
          drive m=predicted
          drive n=a.q
        }}"
        );
        let files = BTreeMap::from([("lane.xum".into(), LANE.into()), ("t.xum".into(), top)]);
        let built = Project::default()
            .build(&files, "t.xum", &Default::default())
            .unwrap();
        let d = built.simulation_design().unwrap();
        let mut sim = Interpreter::new(&d).unwrap();
        for (x, y) in [(0, 0), (1, 0), (0, 1), (1, 1)] {
            let sample = sim.step(&pins(&[("x", x), ("y", y)])).unwrap();
            assert_eq!(sample.after, pins(&[("m", 1 - x), ("n", y)]));
        }
    }
}

#[test]
fn self_feedback_uses_the_old_register_in_both_interpreters() {
    let files = BTreeMap::from([
        (
            "top".into(),
            "module T(in c:clock,in r:bit,out y:bit){
           sync rising(c) reset high(r){
             inst u=Delay(c=c,r=r,d=!u.q)
             drive y=u.q
           }
        }"
            .into(),
        ),
        (
            "delay".into(),
            "module Delay(in c:clock,in r:bit,in d:bit,out q:bit){
           sync rising(c) reset high(r){ reg v:bit=0 next v=d drive q=v }
        }"
            .into(),
        ),
    ]);
    let d = Project::default()
        .build(&files, "top", &Default::default())
        .unwrap()
        .simulation_design()
        .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    let mut explicit = EventInterpreter::new(&d).unwrap();
    let mut old = None;
    for (r, y) in [(1, 0), (0, 1), (0, 0), (0, 1), (1, 0)] {
        let sample = sim.step(&pins(&[("r", r)])).unwrap();
        assert_eq!(sample.before, old);
        assert_eq!(sample.after, pins(&[("y", y)]));
        let low = explicit.event(&pins(&[("c", 0), ("r", r)])).unwrap();
        assert_eq!(low["y"], old.as_ref().map(|v| v["y"].clone()));
        let high = explicit.event(&pins(&[("c", 1), ("r", r)])).unwrap();
        assert_eq!(high["y"], Some(y.into()));
        old = Some(sample.after);
    }
}

#[test]
fn loops_even_on_unused_pins_are_rejected_but_later_lets_are_still_hidden() {
    for (input, code) in [
        ("a.p", "E_COMB_LOOP"),
        ("x ? a.p : x", "E_COMB_LOOP"),
        ("late", "E_NAME"),
        ("a.a", "E_NAME"),
        ("b.bad", "E_NAME"),
    ] {
        let files = BTreeMap::from([
            (
                "t.xum".into(),
                format!(
                    "module T(in x:bit,out y:bit){{
                inst a=Lane(a={input},b=x)
                let late = x
                inst b=Lane(a=x,b=a.q)
                drive y=b.q
            }}"
                ),
            ),
            ("lane.xum".into(), LANE.into()),
        ]);
        let err = Project::default()
            .build(&files, "t.xum", &Default::default())
            .unwrap_err();
        assert_eq!(err.code, code, "{err:?}");
        if code == "E_COMB_LOOP" {
            assert_eq!(err.source.as_deref(), Some("t.xum"));
            for part in ["T.a.p", "T.a.a", "lane.xum:"] {
                assert!(err.message.contains(part), "{err:?}");
            }
        }
    }
}

// Repeating a definition in series doubles the length of the physical
// witness at each level. Never materialize a 2^40 diagnostic.
#[test]
fn diagnose_exponential_paths_before_simulation_expansion() {
    let mut sources = BTreeMap::from([
        (
            "leaf".into(),
            "module M0(in a:bit,out y:bit){ drive y=a }".into(),
        ),
        (
            "top".into(),
            "module T(out y:bit){inst u=M40(a=u.y) drive y=u.y}".into(),
        ),
    ]);
    for i in 1..=40 {
        let prev = i - 1;
        sources.insert(
            i.to_string(),
            format!(
                "module M{i}(in a:bit,out y:bit){{
            inst first=M{prev}(a=a)
            inst last=M{prev}(a=first.y)
            drive y=last.y
        }}"
            ),
        );
    }
    let err = Project::default()
        .build(&sources, "top", &Default::default())
        .unwrap_err();
    assert_eq!(err.code, "E_COMB_LOOP");
    assert!(err.message.contains("truncated") && err.message.len() < 70_000);
}

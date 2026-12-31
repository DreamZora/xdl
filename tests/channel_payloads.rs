#![cfg(feature = "named-data")]

use std::collections::BTreeMap;
use xumi::{compile, project::Project, sim::Values};

const ROUTER: &str = "module route(in a:clock,in b:clock,in r:reset,
    in d:Item @tx,in f:Fault @tx,out q:Item @rx,out old:bit @rx) {
    struct Item { delta:sint[5], flag:bit }
    struct Fault { delta:sint[5], flag:bit }
    domain tx=rising(a) reset async_sync high(r)
    domain rx=falling(b) reset async_sync high(r)
    channel link:async_fifo[Item,2] from tx to rx
    sync rx { accept link(1) drive q=link.data drive old=link.data.flag }
    sync tx { send link(1,d) }
}";

#[test]
fn named_fifo_checks_both_ends_and_keeps_the_channel_domain() {
    let d = compile("route", ROUTER, &Values::new()).unwrap();
    let m = &d.memories[0];
    assert_eq!((m.width, m.depth), (6, 2));
    assert_eq!(d.layouts["d"], d.layouts[&m.read.name]);
    assert_eq!(d.layouts["link$data"], d.layouts["q"]);
    for (before, after, code) in [
        ("1,d)", "1,f)", "E_TYPE"),
        ("1,d)", "1,pack(d))", "E_TYPE"),
        ("1,d)", "1,0)", "E_TYPE"),
        ("q:Item", "q:Fault", "E_TYPE"),
        ("q:Item", "q:uint[6]", "E_TYPE"),
        ("link.data.flag", "link.data.missing", "E_FIELD"),
        ("link.data.flag", "d.flag", "E_CDC"),
        ("send link(1,d)", "send link(1,link.data)", "E_CDC"),
        ("[Item,2]", "[Item,3]", "E_CHANNEL"),
    ] {
        let err = compile("route", &ROUTER.replace(before, after), &Values::new()).unwrap_err();
        assert_eq!(err.code, code, "{after}: {err:?}");
    }
}

const PIPE: &str = "module pipe[T:type](in a:clock,in b:clock,in r:reset,in d:T @tx,out q:T @rx) {
    domain tx=rising(a) reset async_sync high(r)
    domain rx=falling(b) reset async_sync high(r)
    channel link: async_fifo[T, 4] from tx to rx
    sync tx { send link(1,d) }
    sync rx { accept link(1) drive q=link.data }
}";
const TOP: &str = "module top(in a:clock,in b:clock,in r:reset,in d:Kind @tx,out q:Kind @rx) {
    enum Kind { Idle, Inc, Dec }
    domain tx=rising(a) reset async_sync high(r)
    domain rx=falling(b) reset async_sync high(r)
    sync tx { inst u=pipe[T=Kind](a=a,b=b,r=r,d=d) }
    sync rx { drive q=u.q }
}";

#[test]
fn hot_specializations_keep_signed_words_bits_and_reserved_enum_codes() {
    let mut project = Project::default();
    for (ty, value) in [
        ("Kind", 3u32),
        ("sint[2]", 2),
        ("uint[2]", 3),
        ("bit", 1),
        ("Kind", 3),
    ] {
        let app = TOP
            .replace(":Kind", &format!(":{ty}"))
            .replace("=Kind", &format!("={ty}"));
        let files = BTreeMap::from([("app".into(), app), ("fifo".into(), PIPE.into())]);
        let build = project.build(&files, "app", &Values::new()).unwrap();
        let cold = Project::default()
            .build(&files, "app", &Values::new())
            .unwrap();
        assert_eq!(build.dump(), cold.dump());
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                build.rtl(fmt, true, false).unwrap(),
                cold.rtl(fmt, true, false).unwrap()
            );
        }
        let flat = build.simulation_design().unwrap();
        assert_eq!(flat.layouts.get("u.link$data"), flat.layouts.get("q"));
        let plan = build.simulation_plan().unwrap();
        let mut sim = plan.event_interpreter().unwrap();
        let mut sample = |a: u32, r: u32| {
            sim.event_bits(&Values::from([
                ("a".into(), a.into()),
                ("b".into(), (1 - a).into()),
                ("r".into(), r.into()),
                ("d".into(), value.into()),
            ]))
            .unwrap()["q"]
                .clone()
        };
        assert_eq!(sample(0, 0).known, 0u32.into());
        let zero = sample(0, 1);
        assert_eq!(zero.value, 0u32.into());
        assert_eq!(zero.known, if ty == "bit" { 1u32 } else { 3 }.into());
        for _ in 0..6 {
            sample(0, 0);
            assert_eq!(sample(1, 0), zero);
        }
        sample(0, 0);
        let head = sample(1, 0);
        assert_eq!(head.value, value.into());
        assert_eq!(head.known, zero.known);
        assert_eq!(sample(1, 1), zero);
    }
}

#[test]
fn a_fifo_does_not_expose_the_callers_payload() {
    for (original, replacement, expected) in [
        ("q=link.data", "q=link.data.code", "E_FIELD"),
        ("q=link.data", "q=pack(link.data)", "E_TYPE"),
        ("1,d)", "1,0)", "E_TYPE"),
    ] {
        let files = BTreeMap::from([
            ("app".into(), TOP.into()),
            ("fifo".into(), PIPE.replace(original, replacement)),
        ]);
        let e = Project::default()
            .build(&files, "app", &Values::new())
            .unwrap_err();
        assert_eq!(e.code, expected, "{replacement}: {e:?}");
    }
}

#[test]
fn crossing_a_partly_written_record_keeps_unknown_bits_until_flush() {
    let source = ROUTER.replace(
        "send link(1,d)",
        "ram partial:Item depth 1
         port sample=read_now(partial,0)
         write partial(0,d,1,33)
         send link(1,sample)",
    );
    let design = compile("partial", &source, &Values::new()).unwrap();
    let mut sim = xumi::sim::EventInterpreter::new(&design).unwrap();
    let mut event = |a: u32, b: u32, r: u32| {
        sim.event_bits(&Values::from([
            ("a".into(), a.into()),
            ("b".into(), b.into()),
            ("r".into(), r.into()),
            ("d".into(), 63u32.into()),
            ("f".into(), 0u32.into()),
        ]))
        .unwrap()
    };
    let reset = event(0, 1, 1);
    assert_eq!(reset["q"].known, 63u32.into());
    for _ in 0..6 {
        event(0, 1, 0);
        assert_eq!(event(1, 0, 0), reset);
    }
    event(0, 1, 0);
    let shown = event(1, 0, 0);
    assert_eq!(shown["q"].known, 33u32.into());
    assert_eq!(shown["q"].value, 33u32.into());
    assert_eq!(shown["old"].known, 1u32.into());
    assert_eq!(shown["old"].value, 1u32.into());
    assert_eq!(event(0, 0, 0), shown);
    assert_eq!(event(1, 0, 0), shown);
    assert_eq!(event(1, 0, 1), reset);
}

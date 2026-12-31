#![cfg(all(feature = "named-data", feature = "interfaces"))]

use std::collections::BTreeMap;
use xumi::{compile, project::Project, sim::Values};

const TOP: &str = "module app(sink src: Bus, source dst: Bus) {
    enum Status { Empty, Busy, Done }
    struct Packet { tag: uint[2], offset: sint[3] }
    interface Bus { out data: Packet, in status: Status }
    inst u = relay[T = Packet]()
    connect src -> u.a
    connect u.b -> dst
}";

const LEAF: &str = "module relay[T: type](sink a: Link, source b: Link) {
    enum Status { Empty, Busy, Done }
    interface Link { in status: Status, out data: T }
    connect a -> b
}";

fn files(top: &str, leaf: &str) -> BTreeMap<String, String> {
    BTreeMap::from([("top".into(), top.into()), ("leaf".into(), leaf.into())])
}

#[test]
fn both_directions_keep_types_through_an_opaque_relay() {
    let build = Project::default()
        .build(&files(TOP, LEAF), "top", &Values::new())
        .unwrap();
    let signature = build.signature();
    assert_eq!(signature["inputs"]["src_data"]["layout"]["name"], "Packet");
    assert_eq!(
        signature["outputs"]["src_status"]["layout"]["name"],
        "Status"
    );
    assert_eq!(signature["interface_pins"]["src_data"]["path"], "src.data");
    let ir = build.dump();
    let child = &build.root().design.instances[0].definition;
    assert_eq!(
        ir["definitions"][child]["type_parameters"]["T"],
        signature["inputs"]["src_data"]["layout"]
    );
    let plan = build.simulation_plan().unwrap();
    let mut sim = plan.interpreter().unwrap();
    for data in 0..32u8 {
        for status in 0..4u8 {
            let row = Values::from([
                ("src_data".into(), data.into()),
                ("dst_status".into(), status.into()),
            ]);
            let after = sim.step(&row).unwrap().after;
            assert_eq!(after["src_status"], status.into());
            assert_eq!(after["dst_data"], data.into());
        }
    }
    for fmt in ["sv", "v", "rtlil", "gates"] {
        let text = build.rtl(fmt, true, false).unwrap();
        for name in ["src_data", "src_status", "dst_data", "dst_status"] {
            assert!(text.contains(name), "{fmt} / {name}");
        }
    }
}

#[test]
fn explicit_bindings_keep_the_same_type_checks_as_connect() {
    let manual = TOP.replace(
        "inst u = relay[T = Packet]()\n    connect src -> u.a\n    connect u.b -> dst",
        "inst u = relay[T = Packet](a.data=src.data, b.status=dst.status)
         drive src.status = u.a.status
         drive dst.data = u.b.data",
    );
    let mut project = Project::default();
    let original = project
        .build(&files(&manual, LEAF), "top", &Values::new())
        .unwrap()
        .dump();
    for (from, to, code) in [
        ("a.data=src.data", "a.data=pack(src.data)", "E_TYPE"),
        ("dst.data = u.b.data", "dst.data = pack(u.b.data)", "E_TYPE"),
        ("src.status = u.a.status", "src.status = 1", "E_TYPE"),
        ("b.status=dst.status", "b.status=pack(dst.status)", "E_TYPE"),
        ("a.data=src.data", "a.data=src_data", "E_NAME"),
        ("u.b.data", "u.b_data", "E_NAME"),
    ] {
        let bad = manual.replace(from, to);
        let err = project
            .build(&files(&bad, LEAF), "top", &Values::new())
            .unwrap_err();
        assert_eq!(err.code, code, "{bad}: {err:?}");
        assert_eq!(
            project
                .build(&files(&manual, LEAF), "top", &Values::new())
                .unwrap()
                .dump(),
            original
        );
    }
}

#[test]
fn equal_width_is_not_a_layout_contract() {
    let top = "module t(sink s: A, source d: B){
        struct Packet { flag: bit, value: sint[3] }
        struct Other { flag: bit, value: sint[3] }
        interface A {out data: Packet}
        interface B {out data: Packet}
        connect s -> d
    }";
    for wrong in ["Other", "uint[4]"] {
        let bad = top.replace(
            "interface B {out data: Packet",
            &format!("interface B {{out data: {wrong}"),
        );
        let err = compile("t", &bad, &Values::new()).unwrap_err();
        assert_eq!(err.code, "E_TYPE");
        assert_eq!(err.at.line, 6);
        assert!(err.message.contains("data"), "{err:?}");
    }
    for (decl, reason) in [
        ("enum Status { Busy, Empty, Done }", "code 0"),
        ("enum Status { Empty, Done, Busy }", "code 1"),
    ] {
        let bad = LEAF.replace("enum Status { Empty, Busy, Done }", decl);
        let err = Project::default()
            .build(&files(TOP, &bad), "top", &Values::new())
            .unwrap_err();
        assert_eq!(err.code, "E_TYPE");
        assert!(err.message.contains(reason), "{err:?}");
    }
}

#[test]
fn direct_field_projection_and_type_names_are_not_interchangeable() {
    let text = "module M(sink p:L, out q:sint[3], out flag:bit) {
        struct R { sample:sint[3] }
        enum Code { Idle, Full }
        interface L { out item:R, out code:Code }
        drive q=p.item.sample
        drive flag=p.code == Code.Full
    }";
    compile("m", text, &Values::new()).unwrap();
    for wrong in ["Unknown", "clock", "reset", "L"] {
        let err = compile(
            "m",
            &text.replace("item:R", &format!("item:{wrong}")),
            &Values::new(),
        )
        .unwrap_err();
        assert_eq!(err.code, "E_INTERFACE");
    }
    let bad = LEAF.replace("connect a -> b", "let x=a.data.tag connect a -> b");
    assert_eq!(
        Project::default()
            .build(&files(TOP, &bad), "top", &Values::new())
            .unwrap_err()
            .code,
        "E_FIELD"
    );
}

#[cfg(feature = "static-generate")]
#[test]
fn changing_one_side_of_a_grid_fails_before_any_output_is_generated() {
    let top = "module app(sink src:Port, out q:sint[4]) {
        array Grid[2,3]:sint[4]
        interface Port { out cells:Grid }
        inst reader=read()
        connect src -> reader.frame
        drive q=reader.sample
    }";
    let leaf = "module read(sink frame:Frame,out sample:sint[4]) {
        array Grid[2,3]:sint[4]
        interface Frame { out cells:Grid }
        drive sample=frame.cells[1][1]
    }";
    let mut project = Project::default();
    let base = project
        .build(&files(top, leaf), "top", &Values::new())
        .unwrap()
        .dump();
    for (caller, callee) in [
        (top.to_owned(), leaf.replace("2,3", "3,2")),
        (
            top.replace("Grid[2,3]:sint", "Grid[2,3]:uint"),
            leaf.to_owned(),
        ),
    ] {
        let e = project
            .build(&files(&caller, &callee), "top", &Values::new())
            .unwrap_err();
        assert_eq!(e.code, "E_TYPE");
        assert_eq!(e.at.line, 5);
        let (related, span) = e.context.as_ref().unwrap().secondary.as_ref().unwrap();
        assert_eq!((related.as_str(), span.line), ("leaf", 3));
        assert!(
            e.message.contains("Grid") && e.message.contains("cells"),
            "{e:?}"
        );
        assert_eq!(
            project
                .build(&files(top, leaf), "top", &Values::new())
                .unwrap()
                .dump(),
            base
        );
    }
}

#[test]
fn matching_packet_names_cannot_hide_a_nested_field_swap() {
    let link = "module bridge(sink a: L,source b: L) {
        struct Meta { code: uint[3], lane: uint[3] }
        struct Record { tag: Meta }
        interface L { out data: Record }
        connect a -> b
    }";
    let caller = link.replace("bridge", "caller").replace(
        "connect a -> b",
        "inst child=bridge() connect a -> child.a connect child.b -> b",
    );
    let mut project = Project::default();
    project
        .build(&files(&caller, link), "top", &Values::new())
        .unwrap();
    let wrong = link.replace(
        "code: uint[3], lane: uint[3]",
        "lane: uint[3], code: uint[3]",
    );
    let err = project
        .build(&files(&caller, &wrong), "top", &Values::new())
        .unwrap_err();
    assert_eq!(err.code, "E_TYPE");
    assert!(err.message.contains("Record.tag field 1"), "{err:?}");
}

#[cfg(feature = "static-generate")]
#[test]
fn the_receiver_can_index_a_named_array_from_a_child_output() {
    let top = "module top(in a: Samples, in sel:uint[2], out v:bit, out ok:bit){
        array Samples[3]:bit
        inst reader = through(src.words = a)
        drive v = reader.dst.words[sel]
        drive ok = in_bounds(reader.dst.words, sel)
    }";
    let pass = "module through(sink src:Link, source dst:Link){
        array Samples[3]:bit
        interface Link { out words:Samples }
        connect src -> dst
    }";
    let build = Project::default()
        .build(&files(top, pass), "top", &Values::new())
        .unwrap();
    let plan = build.simulation_plan().unwrap();
    let mut sim = plan.interpreter().unwrap();
    for sel in 0..4u8 {
        let out = sim
            .step(&Values::from([
                ("a".into(), 5u8.into()),
                ("sel".into(), sel.into()),
            ]))
            .unwrap()
            .after;
        assert_eq!(out["v"], ((5u8 >> sel) & 1).into());
        assert_eq!(out["ok"], u8::from(sel < 3).into());
    }
}

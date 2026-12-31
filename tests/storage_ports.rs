//! Disjoint reads require an explicit contract. Verify it before any bank
//! commits a word or consumes an edge, even when the readers are in a child.
use std::collections::BTreeMap;
use xumi::{compile, project::Project, sim::Values};

const CAPTURE: &str = include_str!("../experiments/stage132/dual_capture.xum");

#[test]
fn an_ordinary_read_or_a_remote_operand_still_cannot_cross_domains() {
    for (old, new, code) in [
        ("read_disjoint", "read_old", "E_CDC"),
        ("read_disjoint", "read_new", "E_CDC"),
        ("pairs, ra, re", "pairs, ra, we", "E_CDC"),
        ("), we, lanes", "), re, lanes", "E_CDC"),
        ("rising(rc)", "both(rc)", "E_RAM"),
        ("sync high(rrst)", "async high(rrst)", "E_RAM"),
    ] {
        let source = CAPTURE.replace(old, new);
        let error = compile("buffer", &source, &Default::default()).unwrap_err();
        assert_eq!(error.code, code, "{new}: {error:?}");
    }
}

#[test]
fn rejected_coincident_edges_retry_atomically_with_a_zero_mask() {
    let top = "module Top(in a:clock,in b:clock,in x:reset,in y:reset,
        in bits_on:uint[8] @push, out q:uint[16] @pop, out saved:uint[8] @push){
        domain push=rising(a) reset sync high(x)
        domain pop=rising(b) reset sync high(y)
        sync push {
            reg counter:uint[8]=0
            ram local: uint[8] depth 1
            port view=read_now(local,0)
            inst child=dual_capture[D=3](wc=a,wrst=x,we=1,wa=0,wd=57,mask=bits_on,
                rc=b,rrst=y,re=1,ra=0)
            write local(0,counter,1)
            next counter=counter +% 1
            drive saved=view
        }
        sync pop { drive q=child.q }
    }";
    let files = BTreeMap::from([("top".into(), top.into()), ("leaf".into(), CAPTURE.into())]);
    let build = Project::default()
        .build(&files, "top", &Values::new())
        .unwrap();
    let d = build.simulation_design().unwrap();
    let ram = d.memories.iter().find(|m| m.name == "child.pairs").unwrap();
    assert_eq!(ram.domain, "push");
    assert_eq!(ram.read.domain, "pop");
    let plan = build.simulation_plan().unwrap();
    retry(plan.event_interpreter().unwrap());
    #[cfg(feature = "llvm-orc")]
    retry(plan.orc_events().unwrap());
}

fn retry(mut sim: xumi::sim::EventInterpreter<'_>) {
    let mut edge = |a: u32, b: u32, x: u32, y: u32, mask: u32| {
        sim.event_bits(&Values::from([
            ("a".into(), a.into()),
            ("b".into(), b.into()),
            ("x".into(), x.into()),
            ("y".into(), y.into()),
            ("bits_on".into(), mask.into()),
        ]))
    };
    edge(0, 0, 1, 1, 255).unwrap();
    edge(1, 1, 1, 1, 255).unwrap();
    edge(0, 0, 0, 0, 1).unwrap();
    let error = edge(1, 1, 0, 0, 1).unwrap_err();
    assert_eq!(error.code, "E_RAM_COLLISION");
    assert!(error.message.contains("child.pairs"));
    assert_eq!(error.source.as_deref(), Some("leaf"));
    let retried = edge(1, 1, 0, 0, 0).unwrap();
    assert_eq!(retried["q"].known, 0u32.into());
    assert_eq!(retried["saved"].value, 0u32.into());
    edge(0, 0, 0, 1, 255).unwrap();
    let reset_reader = edge(1, 1, 0, 1, 255).unwrap();
    assert_eq!(reset_reader["q"].known, 65535u32.into());
    assert_eq!(reset_reader["q"].value, 0u32.into());
    assert_eq!(reset_reader["saved"].value, 1u32.into());
    edge(0, 0, 1, 0, 255).unwrap();
    let reset_writer = edge(1, 1, 1, 0, 255).unwrap();
    assert_eq!(reset_writer["q"].known, 255u32.into());
    assert_eq!(reset_writer["q"].value, 57u32.into());
}

#[cfg(feature = "named-data")]
#[test]
fn word_identity_is_checked_in_both_directions_and_masks_remain_unsigned() {
    let text = "module M(in c:clock,in r:bit,in x:A,in y:B,in m:uint[8],out z:A){
        struct A { code:sint[8] }
        struct B { code:sint[8] }
        sync rising(c) reset high(r) {
            ram store:A depth 2
            port q=read_new(store,0,1)
            write store(0,x,1,m)
            drive z=q
        }
    }";
    let d = compile("words", text, &Values::new()).unwrap();
    assert_eq!(d.layouts["q"], d.layouts["z"]);
    for (old, new) in [
        ("0,x,1", "0,y,1"),
        ("0,x,1", "0,pack(x),1"),
        ("out z:A", "out z:B"),
        ("1,m)", "1,x.code)"),
    ] {
        assert_eq!(
            compile("words", &text.replace(old, new), &Values::new())
                .unwrap_err()
                .code,
            "E_TYPE"
        );
    }
}

#[cfg(feature = "named-data")]
#[test]
fn images_supply_raw_bits_not_enum_validity_or_unsigned_comparison() {
    let source = "module thresholds(in clk:clock,in rst:bit,in addr:uint[2],
        in update:bit,in replacement:sint[5],out bad:bit,out negative:bit) {
        enum Kind { Hold, Pass, Block }
        sync rising(clk) reset high(rst) {
            rom codes: Kind depth 3 init CODES
            ram bounds: sint[5] depth 3 init BOUNDS
            port code = read_now(codes,addr)
            port bound = read_new(bounds,addr,1)
            write bounds(addr,replacement,update,16)
            drive bad = !enum_valid(code)
            drive negative = bound < 0
        }
    }";
    let sources = BTreeMap::from([("t".into(), source.into())]);
    let images = BTreeMap::from([
        ("CODES".into(), "0\n3\n2".into()),
        ("BOUNDS".into(), "1f\n0\nf".into()),
    ]);
    let b = Project::default()
        .build_with_images(&sources, "t", &Values::new(), &[], &images)
        .unwrap();
    let mut sim = b.simulation_plan().unwrap().interpreter().unwrap();
    for (rst, addr, update, bad, negative) in [
        (1u32, 0u32, 0u32, 0u32, 0u32),
        (0, 0, 0, 0, 1),
        (0, 1, 0, 1, 0),
        (0, 2, 1, 0, 1),
        (0, 3, 1, 0, 0),
        (0, 2, 0, 0, 1),
    ] {
        let row = Values::from([
            ("rst".into(), rst.into()),
            ("addr".into(), addr.into()),
            ("update".into(), update.into()),
            ("replacement".into(), 16u32.into()),
        ]);
        let after = sim.step(&row).unwrap().after;
        assert_eq!(after["bad"], bad.into());
        assert_eq!(after["negative"], negative.into());
    }
}

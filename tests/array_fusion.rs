#![cfg(all(feature = "named-data", feature = "static-generate"))]
//! Independent writes can share one packed result, including in children.
//! The optimization must not turn non-independent writes into a parallel update.
use std::collections::BTreeMap;
use xumi::{project::Project, sim::Values};

fn row(pairs: &[(&str, u32)]) -> Values {
    pairs
        .iter()
        .map(|(k, v)| (k.to_string(), (*v).into()))
        .collect()
}

#[test]
fn balanced_result_keeps_generated_probe_coordinates_across_sessions() {
    let text = include_str!("../experiments/stage144/Trial.xum");
    let mut project = Project::default();
    for n in [4u32, 5, 4] {
        let build = project
            .build(
                &BTreeMap::from([("trial".into(), text.into())]),
                "trial",
                &row(&[("N", n)]),
            )
            .unwrap();
        let rtl = build.rtl("sv", true, false).unwrap();
        assert!(rtl.contains(&format!("row$gen${n}")));
        assert!(!rtl.contains("row$gen$2"));
        let ir = build.root().dump();
        let views = &ir["array_views"]["signals"];
        assert_eq!(views.as_object().unwrap().len(), (n - 1) as usize);
        assert_eq!(views["row$gen$2"]["layout"]["shape"][0], n);
        let ordinary = build.simulation_plan().unwrap();
        let plan = build
            .probed_simulation_plan(&["Trial.row$gen$2".into()])
            .unwrap();
        let input = row(&[
            ("rst", 1),
            ("take", 1),
            ("mask", 15),
            ("a", 0xabcdef),
            ("b", 1),
        ]);
        let result = plan.interpreter().unwrap().step(&input).unwrap();
        assert_eq!(result.after["Trial.row$gen$2"], 0xcdf0u32.into());
        assert_eq!(result.after["q"], 0u32.into());
        #[cfg(feature = "llvm-orc")]
        assert_eq!(result, plan.orc().unwrap().step(&input).unwrap());
        assert!(std::ptr::eq(ordinary, build.simulation_plan().unwrap()));
        assert_eq!(build.rtl("sv", true, false).unwrap(), rtl);
    }
}

#[test]
fn writes_that_depend_on_intermediate_results_keep_priority_and_layout() {
    let source = "module Patch(in raw:uint[16],in k:uint[3],out q:uint[16],out prior:uint[16]){
        array A[4]:uint[4]
        array B[2]:uint[8]
        let a=array_set(A(raw),2,3)
        let b=array_set(a,0,1)
        let c=array_set(b,0,7)
        let d=array_set(c,1,c[0])
        let e=array_set(d,k,4)
        let f=array_set(e,2,6)
        let g=array_set(B(pack(f)),1,204)
        drive prior=pack(b)
        drive q=pack(g)
    }";
    let d = xumi::compile("patch", source, &Values::new()).unwrap();
    for retained in ["b", "c", "f"] {
        assert!(d.signals.iter().any(|s| s.name == retained));
    }
    let mut sim = xumi::sim::Interpreter::new(&d).unwrap();
    for k in 0..8 {
        let got = sim.step(&row(&[("raw", 0xabcd), ("k", k)])).unwrap().after;
        assert_eq!(got["prior"], 0xa3c1u32.into());
        let expected = match k {
            0 => 0xcc74u32,
            1 => 0xcc47,
            _ => 0xcc77,
        };
        assert_eq!(got["q"], expected.into());
    }
}

#[test]
fn inlined_results_feed_both_memory_ports_and_instance_inputs() {
    let top = "module Top(in clk:clock,in rst:bit,in word_in:uint[16],out q:uint[16]){
        array Row[4]:uint[4]
        sync rising(clk) reset high(rst){
            ram data:uint[16] depth 2
            let a=array_set(Row(word_in),3,9)
            let b=array_set(a,1,11)
            inst leaf=Leaf(x=pack(b))
            port p=read_new(data,0,1)
            write data(0,leaf.y,1)
            drive q=p
        }
    }";
    let leaf = "module Leaf(in x:uint[16],out y:uint[16]){
        array Row[4]:uint[4]
        let u=array_set(Row(x),2,10)
        let v=array_set(u,0,12)
        drive y=pack(v)
    }";
    let files = BTreeMap::from([("top".into(), top.into()), ("leaf".into(), leaf.into())]);
    let b = Project::default()
        .build(&files, "top", &Values::new())
        .unwrap();
    let plan = b
        .probed_simulation_plan(&["Top.a".into(), "Top.leaf.u".into()])
        .unwrap();
    let mut sim = plan.event_interpreter().unwrap();
    for (clk, rst) in [(0, 1), (1, 1), (0, 0), (1, 0)] {
        let got = sim
            .event(&row(&[("word_in", 0x1234), ("clk", clk), ("rst", rst)]))
            .unwrap();
        assert_eq!(got["Top.a"], Some(0x9234u32.into()));
        assert_eq!(got["Top.leaf.u"], Some(0x9ab4u32.into()));
        if (clk, rst) == (1, 0) {
            assert_eq!(got["q"], Some(0x9abcu32.into()));
        }
    }
    for target in ["v", "sv", "rtlil", "gates"] {
        assert!(b.rtl(target, true, false).unwrap().contains("Top"));
    }
}

#[test]
fn noncontiguous_writes_preserve_unknown_gaps_and_independent_masks() {
    let src = "module Cold(in clk:clock,out q:Row @d) {
        array Row[2,3]:uint[3]
        domain d=rising(clk) reset none
        sync d {
            reg original:Row
            let first=array_set(original,1,2,3)
            let second=array_set(first,0,1,5)
            let third=array_set(second,1,0,7)
            next original=Row.zero
            drive q=third
        }
    }";
    let b = Project::default()
        .build(&[("top".into(), src.into())].into(), "top", &Values::new())
        .unwrap();
    let plan = b
        .probed_simulation_plan(&["Cold.first".into(), "Cold.second".into()])
        .unwrap();
    let check = |mut sim: xumi::sim::EventInterpreter<'_>| {
        for clk in [0, 1] {
            let bits = sim.event_bits(&row(&[("clk", clk)])).unwrap();
            let mut k = if clk == 1 { (1 << 18) - 1u32 } else { 0 };
            let mut v = 0u32;
            for (name, i, item) in [("Cold.first", 5, 3), ("Cold.second", 1, 5), ("q", 3, 7)] {
                k |= 7 << (3 * i);
                v |= item << (3 * i);
                assert_eq!(bits[name].value, v.into());
                assert_eq!(bits[name].known, k.into());
            }
        }
    };
    check(plan.event_interpreter().unwrap());
    #[cfg(feature = "llvm-orc")]
    check(plan.orc_events().unwrap());
}

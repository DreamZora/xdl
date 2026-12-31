#![cfg(feature = "llvm-orc")]
//! Independent arithmetic and edge oracles for the public ORC replay API.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::{
    project::{Build, Project},
    sim::Values,
};

const COUNTER: &str = include_str!("../examples/counter/next.xum");

fn pins<const N: usize>(pairs: [(&str, u128); N]) -> Values {
    pairs
        .into_iter()
        .map(|(k, v)| (k.into(), v.into()))
        .collect()
}

fn build(source: &str, params: Values) -> Build {
    let files = BTreeMap::from([("top.xum".into(), source.into())]);
    Project::default()
        .build(&files, "top.xum", &params)
        .unwrap()
}

#[test]
fn wide_constant_output_bank_can_be_cleared_by_the_jit() {
    // With LLVM 21 this lowers to memset. A static build must resolve it
    // without relying on symbols exported by the dynamic loader.
    let mut source = String::from("module Clear(in x: uint[128]");
    for i in 0..512 {
        source.push_str(&format!(", out y{i}: uint[128]"));
    }
    source.push_str(") {\n");
    for i in 0..512 {
        source.push_str(&format!("drive y{i} = 0\n"));
    }
    source.push('}');
    let design = build(&source, Values::new());
    let plan = design.simulation_plan().unwrap();
    let mut sim = plan.orc().unwrap();
    let row = pins([("x", 1)]);
    let batch = sim.prepare([&row, &row]).unwrap();
    let trace = sim.replay(&batch).unwrap();
    assert_eq!(trace.after(0), &[0; 512]);
    assert_eq!(trace.after(1), &[0; 512]);
}

#[test]
fn falling_edges_swap_old_values_and_resample_current_inputs_across_batches() {
    let design = build(
        "module Swap(out z:uint[3], in clk:clock, in pick:bit,
            out a:uint[3], in rst_n:bit, out chosen:uint[3]) {
            sync falling(clk) reset low(rst_n) {
                reg left:uint[3]=1
                reg right:uint[3]=2
                let old_left=left
                next left=right
                next right=old_left
                drive z=left
                drive a=right
                drive chosen=pick ? left : right
            }
        }",
        Values::new(),
    );
    let plan = design.simulation_plan().unwrap();
    assert!(!plan.has_orc());
    let mut sim = plan.orc().unwrap();
    assert!(plan.has_orc());
    assert_eq!(
        sim.outputs().map(|s| s.name.as_str()).collect::<Vec<_>>(),
        ["z", "a", "chosen"]
    );
    let row = |r, pick| pins([("rst_n", r), ("pick", pick)]);
    let first = sim.prepare([&row(0, 0), &row(1, 1)]).unwrap();
    let trace = sim.replay(&first).unwrap();
    assert_eq!(trace.len(), 2);
    assert_eq!(trace.before(0), None);
    assert_eq!(trace.after(0), &[1, 2, 2]);
    assert_eq!(trace.before(1).unwrap(), &[1, 2, 1]);
    assert_eq!(trace.after(1), &[2, 1, 2]);

    let next = sim.prepare([&row(1, 0), &row(1, 1), &row(0, 0)]).unwrap();
    let trace = sim.replay(&next).unwrap();
    assert_eq!(trace.len(), 3);
    assert_eq!(trace.before(0).unwrap(), &[2, 1, 1]);
    assert_eq!(trace.after(0), &[1, 2, 2]);
    assert_eq!(trace.before(1).unwrap(), &[1, 2, 1]);
    assert_eq!(trace.after(1), &[2, 1, 2]);
    assert_eq!(trace.before(2).unwrap(), &[2, 1, 1]);
    assert_eq!(trace.after(2), &[1, 2, 2]);

    // A held reset suppresses the swap and still samples current inputs.
    let held = sim.step(&row(0, 1)).unwrap();
    assert_eq!(held.after, pins([("z", 1), ("a", 2), ("chosen", 1)]));
    assert_eq!(held.before.as_ref(), Some(&held.after));

    // Prepared rows carry no simulation history, even when replayed twice.
    let mut fresh = plan.orc().unwrap();
    assert!(matches!(fresh.replay(&next), Err(e) if e.code == "E_UNINITIALIZED"));
    assert_eq!(fresh.replay(&first).unwrap().before(0), None);
    assert_eq!(fresh.replay(&first).unwrap().before(0).unwrap(), &[2, 1, 1]);
    assert_eq!(
        sim.step(&row(1, 1)).unwrap().after,
        pins([("z", 2), ("a", 1), ("chosen", 2)])
    );
}

#[test]
fn failed_validation_and_foreign_batches_leave_state_untouched() {
    let design = build(COUNTER, Values::new());
    let plan = design.simulation_plan().unwrap();
    let mut sim = plan.orc().unwrap();
    let mut reference = plan.interpreter().unwrap();
    let row = |rst, enable| pins([("rst", rst), ("enable", enable), ("clear", 0)]);
    let reset = row(1, 0);
    let increment = row(0, 1);
    assert_eq!(sim.step(&increment).unwrap_err().code, "E_UNINITIALIZED");
    assert_eq!(sim.prepare([]).unwrap_err().code, "E_VECTOR");
    let mut batch = sim.batch();
    assert_eq!(sim.replay(&batch).unwrap_err().code, "E_VECTOR");
    for input in [&reset, &increment] {
        assert_eq!(sim.step(input).unwrap(), reference.step(input).unwrap());
    }
    let mut extra = increment.clone();
    extra.insert("clk".into(), 1u32.into());
    sim.push(&mut batch, &increment).unwrap();
    for bad in [pins([("rst", 1), ("enable", 0)]), row(1, 2), extra] {
        let expected = reference.step(&bad).unwrap_err();
        let error = sim.step(&bad).unwrap_err();
        assert_eq!(error.code, "E_VECTOR");
        assert_eq!((error.at, error.message), (expected.at, expected.message));
        assert_eq!(sim.push(&mut batch, &bad).unwrap_err().code, "E_VECTOR");
        assert_eq!(batch.len(), 1);
    }
    // Even identical pin layouts do not give different plans shared ownership.
    let edited = build(&COUNTER.replace("count +% 1", "count +% 2"), Values::new());
    let other = edited.simulation_plan().unwrap().orc().unwrap();
    let mut foreign = other.prepare([&reset]).unwrap();
    assert_eq!(sim.push(&mut foreign, &reset).unwrap_err().code, "E_VECTOR");
    assert_eq!(foreign.len(), 1);
    assert_eq!(sim.replay(&foreign).unwrap_err().code, "E_VECTOR");
    sim.push(&mut batch, &increment).unwrap();
    let trace = sim.replay(&batch).unwrap();
    assert_eq!(trace.before(0).unwrap(), &[1]);
    assert_eq!(trace.after(0), &[2]);
    assert_eq!(trace.after(1), &[3]);
}

#[test]
fn shared_kernel_preserves_sibling_feedback_and_independent_histories() {
    let files = BTreeMap::from([
        (
            "cell".into(),
            "module Cell(in c:clock,in r:bit,in d:bit,out q:bit){
                sync rising(c) reset high(r) {
                    reg s:bit=0 next s=d drive q=s
                }
            }"
            .into(),
        ),
        (
            "top".into(),
            "module Ring(in clk:clock,in rst:bit,out a:bit,out b:bit,out p:bit){
                sync rising(clk) reset high(rst) {
                    reg parent:bit=1
                    inst left=Cell(c=clk,r=rst,d=right.q)
                    inst right=Cell(c=clk,r=rst,d=parent)
                    next parent=left.q
                    drive a=left.q
                    drive b=right.q
                    drive p=parent
                }
            }"
            .into(),
        ),
    ]);
    let design = Project::default()
        .build(&files, "top", &Values::new())
        .unwrap();
    let plan = design.simulation_plan().unwrap();
    // The same generated function serves two callers with different resets.
    std::thread::scope(|scope| {
        for period in [7, 11] {
            scope.spawn(move || {
                let mut sim = plan.orc().unwrap();
                let mut reference = plan.interpreter().unwrap();
                for i in 0..100 {
                    let tick = i % period;
                    let inputs = pins([("rst", (tick == 0).into())]);
                    let sample = sim.step(&inputs).unwrap();
                    assert_eq!(sample, reference.step(&inputs).unwrap());
                    let [a, b, p] = [[0, 0, 1], [0, 1, 0], [1, 0, 0]][tick % 3];
                    assert_eq!(sample.after, pins([("a", a), ("b", b), ("p", p)]));
                }
            });
        }
    });
}

#[test]
fn constant_graph_counts_rows_even_without_input_slots() {
    let design = build("module One(out y:bit){drive y=1}", Values::new());
    let mut sim = design.simulation_plan().unwrap().orc().unwrap();
    let row = Values::new();
    let batch = sim.prepare([&row; 3]).unwrap();
    let trace = sim.replay(&batch).unwrap();
    assert_eq!(trace.len(), 3);
    for i in 0..trace.len() {
        assert_eq!(trace.before(i), None);
        assert_eq!(trace.after(i), &[1]);
    }
}

#[test]
fn fixed_width_wrap_logic_and_unsigned_comparisons() {
    let source = "module Alu[W:pos=1](in a:uint[W], in b:uint[W],
        out sum:uint[W], out diff:uint[W], out logic_out:uint[W],
        out eq:bit, out ne:bit, out lt:bit, out le:bit, out gt:bit, out ge:bit){
        let msb = bit_at(a,W-1)
        drive sum = a +% b
        drive diff = a -% b
        drive logic_out = !msb ? (a & b) : (a | b) ^ a
        drive eq = a == b
        drive ne = a != b
        drive lt = a < b
        drive le = a <= b
        drive gt = a > b
        drive ge = a >= b
    }";
    for w in [1, 63, 64, 65, 127, 128] {
        let design = build(source, pins([("W", w)]));
        let mut sim = design.simulation_plan().unwrap().orc().unwrap();
        let mask = u128::MAX >> (128 - w);
        let high = 1u128 << (w - 1);
        let values = [0, 1, high - 1, high, mask / 3, mask];
        let pairs = values.into_iter().flat_map(|a| values.map(|b| (a, b)));
        let mut too_wide = pins([("a", 1), ("b", 0)]);
        *too_wide.get_mut("a").unwrap() <<= w as usize;
        assert_eq!(sim.step(&too_wide).unwrap_err().code, "E_VECTOR");
        let inputs: Vec<_> = pairs
            .clone()
            .map(|(a, b)| pins([("a", a), ("b", b)]))
            .collect();
        let prepared = sim.prepare(inputs.iter()).unwrap();
        let trace = sim.replay(&prepared).unwrap();
        assert_eq!(trace.len(), inputs.len());
        for (i, (a, b)) in pairs.enumerate() {
            assert_eq!(trace.before(i), None);
            assert_eq!(
                trace.after(i),
                &[
                    a.wrapping_add(b) & mask,
                    a.wrapping_sub(b) & mask,
                    if a < high { a & b } else { b & !a },
                    (a == b).into(),
                    (a != b).into(),
                    (a < b).into(),
                    (a <= b).into(),
                    (a > b).into(),
                    (a >= b).into()
                ],
                "W={w}, a={a}, b={b}"
            );
        }
    }
}

#[test]
fn full_width_reset_and_wrapping_state() {
    let acc = build(
        &format!(
            "module Acc(in c:clock, in r:bit, out q:uint[128]){{
        sync rising(c) reset high(r){{
            reg value:uint[128]={}
            next value = value +% 1
            drive q = value
        }}
    }}",
            u128::MAX
        ),
        Values::new(),
    );
    let mut sim = acc.simulation_plan().unwrap().orc().unwrap();
    let reset = pins([("r", 1)]);
    let step = pins([("r", 0)]);
    let batch = sim.prepare([&reset, &step, &step, &reset]).unwrap();
    let trace = sim.replay(&batch).unwrap();
    assert_eq!(trace.after(0), &[u128::MAX]);
    assert_eq!(trace.before(1).unwrap(), &[u128::MAX]);
    assert_eq!(trace.after(1), &[0]);
    assert_eq!(trace.after(2), &[1]);
    assert_eq!(trace.after(3), &[u128::MAX]);
}

#[test]
fn carry_and_concatenation_require_a_wider_internal_word() {
    let extend = "module Extend[W:pos=1](in a:uint[W], in b:uint[W],
        out lower_bits:uint[W], out carry:bit, out shifted:uint[W]){
        let total = a +& b
        let extended = cat(bit_at(b,W-1),a)
        drive lower_bits = slice(total,W-1,0)
        drive carry = bit_at(total,W)
        drive shifted = slice(extended,W,1)
    }";
    // At W=128 only the intermediates span more than one u128.
    for w in [127usize, 128, 129, 512] {
        let design = build(extend, pins([("W", w as u128)]));
        let plan = design.simulation_plan().unwrap();
        let mut sim = plan.orc().unwrap();
        assert!(plan.has_orc());
        let mut reference = plan.interpreter().unwrap();
        if w >= 128 {
            assert_eq!(reference.arithmetic(), "biguint");
        }
        let high = BigUint::from(1u32) << (w - 1);
        let max = (&high << 1usize) - 1u32;
        for (a, b) in [
            (max.clone(), max.clone()),
            (max.clone(), 1u32.into()),
            (2u32.into(), 3u32.into()),
            (BigUint::ZERO, max.clone()),
        ] {
            let sum = &a + &b;
            let shifted = (&a >> 1usize) | (&b & &high);
            let row = Values::from([("a".into(), a), ("b".into(), b)]);
            let got = sim.step(&row).unwrap();
            assert_eq!(got.before, None);
            assert_eq!(got.after["lower_bits"], &sum & &max);
            assert_eq!(got.after["carry"], &sum >> w);
            assert_eq!(got.after["shifted"], shifted);
            assert_eq!(got, reference.step(&row).unwrap());
        }
    }
}

#[test]
fn unsupported_clocks_and_latches_stay_on_the_explicit_event_path() {
    for source in [
        include_str!("../examples/clocks/both.xum"),
        include_str!("../examples/clocks/phases.xum"),
        include_str!("../examples/clocks/level.xum"),
        include_str!("../examples/clocks/high.xum"),
        include_str!("../examples/clocks/low.xum"),
        "module T(in c:clock, in r:reset, in x:bit @d, out q:bit @d){
            domain d=rising(c) reset async high(r)
            sync d { reg v:bit=0 next v=x drive q=v }
        }",
        "module T(in c:clock,in x:bit @d,out q:bit @d){
            domain d=rising(c) reset none
            sync d { reg v:bit next v=x drive q=v }
        }",
    ] {
        let design = build(source, Values::new());
        let plan = design.simulation_plan().unwrap();
        assert!(
            matches!(plan.orc(), Err(e) if e.code == "E_TARGET" && e.message.starts_with("ORC requires")),
            "{source}"
        );
        assert!(!plan.has_orc());
        plan.event_interpreter().unwrap();
    }
}

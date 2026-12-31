//! Exercise the checked expression graph, address scheduling and edge sampler
//! together. Per-bit observations distinguish untouched data from known zeros.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::sim::{memory::Bits, EventInterpreter, Interpreter, Values};
use xumi::{compile, ir::Design, project::Project};

fn design(text: &str) -> Design {
    compile("unit.xum", text, &Default::default()).unwrap()
}

fn row(names: &str, values: &[u32]) -> Values {
    assert_eq!(names.split_whitespace().count(), values.len());
    names
        .split_whitespace()
        .zip(values)
        .map(|(n, &v)| (n.into(), v.into()))
        .collect()
}

fn bits(value: u32, known: u32) -> Bits<BigUint> {
    Bits {
        value: value.into(),
        known: known.into(),
    }
}

#[test]
fn fifo_hides_unwritten_data_and_recomputes_the_head_after_commit() {
    let d = design(include_str!("../examples/storage/fifo.xum"));
    let mut sim = Interpreter::new(&d).unwrap();
    assert!(sim.tracks_unknown());
    let mut last = 0u32;
    for (inputs, value, count) in [
        ([1, 1, 7, 0], 0u32, 0u32),
        ([0, 1, 5, 0], 5, 1),
        ([0, 1, 6, 0], 5, 2),
        ([0, 1, 7, 1], 6, 2),
        ([0, 0, 0, 1], 7, 1),
        ([0, 0, 0, 1], 0, 0),
    ] {
        let sample = sim
            .step(&row("rst valid_in data_in ready_out", &inputs))
            .unwrap();
        if let Some(before) = sample.before {
            assert_eq!(before["data_out"], BigUint::from(last));
        }
        assert_eq!(sample.after["used"], BigUint::from(count));
        assert_eq!(sample.after["data_out"], BigUint::from(value));
        last = value;
    }
}

const COPY: &str = "module Copy(in c:clock,in r:bit,in d:uint[8],in m:uint[8],
    out a:uint[8],out b:uint[8],out q:uint[8],out lowbit:bit) {
    sync rising(c) reset high(r) {
        reg saved:uint[8] = 0
        ram src:uint[8] depth 1
        ram dst:uint[8] depth 1
        port front = read_now(src,0)
        port latest = read_new(dst,0,1)
        write src(0,d,1,m)
        write dst(0,front,1)
        next saved = front
        drive a = front
        drive b = latest
        drive q = saved
        drive lowbit = bit_at(front,0)
    }
}";

#[test]
fn masked_data_and_unknown_bits_propagate_one_edge_at_a_time() {
    let d = design(COPY);
    let mut sim = EventInterpreter::new(&d).unwrap();
    let mut event = |clk, rst, data, mask| {
        sim.event_bits(&row("c r d m", &[clk, rst, data, mask]))
            .unwrap()
    };
    let start = event(0, 1, 255, 255);
    assert_eq!(start["b"], bits(0, 0));
    let reset = event(1, 1, 255, 255);
    assert_eq!(reset["a"], bits(0, 0));
    assert_eq!(reset["b"], bits(0, 255));
    event(0, 0, 0, 0);
    let odd = event(1, 0, 255, 0x55);
    assert_eq!(odd["a"], bits(0x55, 0x55));
    assert_eq!(odd["lowbit"], bits(1, 1));
    assert_eq!(odd["b"], bits(0, 0));
    assert_eq!(odd["q"], odd["b"]);
    event(0, 0, 0, 0);
    let both = event(1, 0, 0, 0xaa);
    assert_eq!(both["a"], bits(0x55, 255));
    assert_eq!(both["b"], bits(0x55, 0x55));
    assert_eq!(both["q"], both["b"]);
    let default = sim.event(&row("c r d m", &[0, 1, 0, 255])).unwrap();
    assert_eq!(default["a"], Some(0x55u32.into()));
    assert_eq!(default["b"], None);
    let again = sim.event_bits(&row("c r d m", &[1, 1, 0, 255])).unwrap();
    assert_eq!(again["a"], bits(0x55, 255));
    assert_eq!(again["b"], bits(0, 255));
}

#[test]
fn implicit_outputs_never_report_unknown_bits_as_numeric_zero() {
    let d = design(COPY);
    let error = Interpreter::new(&d)
        .unwrap()
        .step(&row("r d m", &[1, 0, 0]))
        .unwrap_err();
    assert_eq!(error.code, "E_UNINITIALIZED");
    assert!(error.message.contains("--events"));
}

#[test]
fn unknown_write_control_rejects_the_entire_edge() {
    let d = design(&COPY.replace(
        "write dst(0,front,1)",
        "write dst(0,d,bit_at(front,0) & bit_at(m,0))",
    ));
    let mut sim = EventInterpreter::new(&d).unwrap();
    sim.event(&row("c r d m", &[0, 0, 9, 255])).unwrap();
    let error = sim.event(&row("c r d m", &[1, 0, 9, 255])).unwrap_err();
    assert_eq!(error.code, "E_UNINITIALIZED");
    // Same clock level retries the rejected edge. Only bit 1 should be written.
    let retried = sim.event_bits(&row("c r d m", &[1, 0, 2, 2])).unwrap();
    assert_eq!(retried["a"], bits(2, 2));
}

#[test]
fn falling_edge_without_reset_retains_unwritten_high_bits_on_wide_words() {
    let d = design(
        "module Wide(in clk:clock,in re:bit @down,in we:bit @down,
        in wdata:uint[257] @down,in mask:uint[257] @down,out q:uint[257] @down) {
        domain down = falling(clk) reset none
        sync down {
            ram data:uint[257] depth 5
            port old = read_old(data,4,re)
            write data(4,wdata,we,mask)
            drive q = old
        }
    }",
    );
    let mut sim = EventInterpreter::new(&d).unwrap();
    let high = BigUint::from(1u32) << 256usize;
    let mut event = |clk, re, we| {
        let mut inputs = row("clk re we wdata mask", &[clk, re, we, 0, 0]);
        inputs.insert("wdata".into(), high.clone());
        inputs.insert("mask".into(), &high + 1u32);
        sim.event_bits(&inputs).unwrap().remove("q").unwrap()
    };
    assert_eq!(event(1, 1, 1), bits(0, 0));
    assert_eq!(event(0, 1, 1), bits(0, 0));
    event(1, 1, 0);
    assert_eq!(event(0, 0, 0), bits(0, 0));
    event(1, 1, 0);
    assert_eq!(
        event(0, 1, 0),
        Bits {
            value: high.clone(),
            known: &high + 1u32
        }
    );
}

#[test]
fn closed_latch_preserves_the_last_known_mask() {
    let d = design(include_str!("../examples/clocks/high.xum"));
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (g, d, expected) in [(0, 1, bits(0, 0)), (1, 1, bits(1, 1)), (0, 0, bits(1, 1))] {
        assert_eq!(
            sim.event_bits(&row("gate d", &[g, d])).unwrap()["q"],
            expected
        );
    }
}

#[test]
fn initialized_banks_follow_computed_addresses_and_instances_start_fresh() {
    let source = "module Table(in c:clock,in r:bit,in addr:uint[2],in we:bit,
        out q:uint[8],out old:uint[8]) {
        sync rising(c) reset high(r) {
            rom lookup:uint[8] depth 3 init CODE
            ram data:uint[8] depth 3 init CODE
            let index = addr +% 1
            port here = read_now(lookup,index)
            port prior = read_old(data,index,1)
            write data(index,here +% 1,we)
            drive q = here
            drive old = prior
        }
    }";
    let build = Project::default()
        .build_with_images(
            &BTreeMap::from([("unit".into(), source.into())]),
            "unit",
            &Default::default(),
            &[],
            &BTreeMap::from([("CODE".into(), "a\nb\nc\n".into())]),
        )
        .unwrap();
    let plan = build.simulation_plan().unwrap();
    for _ in 0..2 {
        let mut sim = plan.interpreter().unwrap();
        assert!(!sim.tracks_unknown());
        for (inputs, q, old) in [
            ([1, 0, 1], 11, 0),
            ([0, 0, 1], 11, 11),
            ([0, 0, 0], 11, 12),
            ([0, 2, 0], 0, 0),
            ([0, 3, 0], 10, 10),
            ([1, 0, 1], 11, 0),
            ([0, 0, 0], 11, 12),
        ] {
            let sample = sim.step(&row("r addr we", &inputs)).unwrap();
            assert_eq!(sample.after, row("q old", &[q, old]));
        }
    }
    let mut events = plan.event_interpreter().unwrap();
    for addr in [0, 1, 2, 3] {
        let data = events.event(&row("c r addr we", &[0, 0, addr, 0])).unwrap();
        assert_eq!(data["q"], Some([11u32, 12, 0, 10][addr as usize].into()));
        assert_eq!(data["old"], None);
    }
}

#[test]
fn internal_unknowns_survive_implicit_register_updates() {
    let d = design(
        "module M(in c:clock,in r:bit,in show:bit,out q:uint[8]) {
        sync rising(c) reset high(r) {
            reg prev:uint[8] = 0
            ram src:uint[8] depth 1
            port front = read_now(src,0)
            write src(0,42,1)
            next prev = front
            drive q = show ? prev : 0
        }
    }",
    );
    let mut sim = Interpreter::new(&d).unwrap();
    sim.step(&row("r show", &[1, 0])).unwrap();
    sim.step(&row("r show", &[0, 0])).unwrap();
    let visible = row("r show", &[0, 1]);
    assert_eq!(sim.step(&visible).unwrap_err().code, "E_UNINITIALIZED");
    sim.step(&row("r show", &[0, 0])).unwrap();
    assert_eq!(
        sim.step(&visible).unwrap().before.unwrap()["q"],
        BigUint::from(42u32)
    );
}

#[test]
fn unknown_addresses_never_select_a_known_zero() {
    for read in [
        "read_now(data,addr)",
        "read_old(data,addr,1)",
        "read_new(data,addr,1)",
    ] {
        let source = format!(
            "module M(in c:clock,in r:bit,out q:uint[8]) {{
            sync rising(c) reset high(r) {{
                ram pointer:uint[1] depth 1
                ram data:uint[8] depth 1
                port addr = read_now(pointer,0)
                port result = {read}
                write pointer(0,0,0)
                write data(0,42,1)
                drive q = result
            }}
        }}"
        );
        let d = design(&source);
        let mut sim = EventInterpreter::new(&d).unwrap();
        for clk in [0, 1, 0, 1] {
            let q = sim.event_bits(&row("c r", &[clk, 0])).unwrap();
            assert_eq!(q["q"], bits(0, 0), "{read}");
        }
    }
}

#[test]
fn budget_covers_the_combined_banks_before_any_allocation() {
    // Each 3M x 8 bank fits alone using u64 contents and known masks.
    let d = design(&COPY.replace("depth 1", "depth 3145728"));
    let err = Interpreter::new(&d).err().unwrap();
    assert_eq!(err.code, "E_TARGET");
    assert_eq!(err.at, d.memories[1].depth_at);
    assert!(err.message.contains("64 MiB"));
}

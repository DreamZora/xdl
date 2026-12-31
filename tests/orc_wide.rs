#![cfg(feature = "llvm-orc")]

use num_bigint::BigUint;
use xumi::{
    project::{Build, Project},
    sim::Values,
};

fn build(text: &str) -> Build {
    Project::default()
        .build(&[("top".into(), text.into())].into(), "top", &Values::new())
        .unwrap()
}

fn bit(index: usize) -> BigUint {
    BigUint::from(1u32) << index
}

#[test]
fn packed_rows_keep_phase_boundaries_and_isolate_retrying_runners() {
    let d = build(
        "module t(in c:clock,in rst:bit,in re:bit,in d:uint[257],in mask:uint[257],
        out lsb:bit,out q:uint[257],out count:uint[9],out copy:uint[257]){
        sync rising(c) reset high(rst) {
            reg n:uint[9]=0
            reg saved:uint[257]=0
            ram mem:uint[257] depth 1
            port p=read_disjoint(mem,0,re)
            write mem(0,d,1,mask)
            next n=n +% 1
            next saved=d
            drive lsb=bit_at(saved,0)
            drive q=p
            drive count=n
            drive copy=saved
        }
    }",
    );
    let plan = d.simulation_plan().unwrap();
    let mut sim = plan.orc().unwrap();
    let mut other = plan.orc().unwrap();
    let row = |rst: u32, re: u32, d: BigUint, mask: BigUint| {
        Values::from([
            ("rst".into(), rst.into()),
            ("re".into(), re.into()),
            ("d".into(), d),
            ("mask".into(), mask),
        ])
    };
    let data = bit(256) + bit(129) + 1u32;
    let rows = [
        row(1, 0, bit(1), bit(5)),
        row(0, 0, data.clone(), bit(257) - 1u32),
        row(0, 1, bit(0), bit(256)),
        row(0, 0, bit(4), bit(257) - 1u32),
    ];
    let input = sim.prepare(&rows).unwrap();
    let (trace, error) = sim.replay_prefix(&input).unwrap();
    assert_eq!(error.unwrap().code, "E_RAM_COLLISION");
    assert_eq!(trace.len(), 2);
    assert_eq!(trace.before(0), None);
    assert_eq!(trace.after(1), &[1, 0, 0, 0, 1, 1, 2, 1]);
    let probe = sim.prepare([&row(0, 1, bit(2), BigUint::ZERO)]).unwrap();
    assert_eq!(other.replay(&probe).unwrap_err().code, "E_UNINITIALIZED");
    let trace = sim.replay(&probe).unwrap();
    assert_eq!(trace.before(0).unwrap(), &[1, 0, 0, 0, 1, 1, 2, 1]);
    let mut out = vec![BigUint::ZERO; 4];
    trace.copy_outputs(trace.after(0), &mut out);
    assert_eq!(out, [BigUint::ZERO, data, 2u32.into(), bit(2)]);
    let reset = other.step(&rows[0]).unwrap();
    assert_eq!(reset.after["count"], BigUint::ZERO);
    assert_eq!(other.replay(&probe).unwrap_err().code, "E_UNINITIALIZED");
    // An unknown sampled output faults after the edge; that edge committed.
    let retry = other.step(&rows[0]).unwrap_err();
    assert_eq!(retry.code, "E_UNINITIALIZED");
}

#[test]
fn masks_follow_wide_operands_through_logic_arithmetic_and_comparisons() {
    let d = build(
        "module flags(in c:clock,in r:bit,in d:uint[257],in m:uint[257],
        out picked:uint[257],out either:uint[257],out both_data:uint[257],
        out shifted:uint[257], out plus:uint[258],out different:bit,out same:bit,out smaller:bit){
        sync rising(c) reset high(r){
            ram word:uint[257] depth 1
            port p=read_now(word,0)
            write word(0,d,1,m)
            drive picked=bit_at(p,128) ? d : p
            drive either=p | d
            drive both_data=p & d
            drive shifted=cat(slice(p,254,0),slice(p,256,255))
            drive plus=p +& d
            drive different=p != 0
            drive same=p == d
            drive smaller=p < d
        }
    }",
    );
    let plan = d.simulation_plan().unwrap();
    let mut sim = plan.orc_events().unwrap();
    let all = bit(257) - 1u32;
    let high = bit(256);
    let data = &high + bit(128);
    let row = |clk: u32| {
        Values::from([
            ("c".into(), clk.into()),
            ("r".into(), 0u32.into()),
            ("d".into(), data.clone()),
            ("m".into(), high.clone()),
        ])
    };
    sim.event_bits(&row(0)).unwrap();
    let got = sim.event_bits(&row(1)).unwrap();
    assert_eq!(got["different"].value, bit(0));
    assert_eq!(got["different"].known, bit(0));
    assert_eq!(got["same"].known, BigUint::ZERO);
    assert_eq!(got["smaller"].known, BigUint::ZERO);
    assert_eq!(got["plus"].known, BigUint::ZERO);
    assert_eq!(got["shifted"].known, bit(1));
    assert_eq!(got["shifted"].value, bit(1));
    assert_eq!(got["picked"].known, high);
    assert_eq!(got["either"].known, data);
    assert_eq!(got["both_data"].known, all - bit(128));
    for name in ["both_data", "picked"] {
        assert_eq!(got[name].value, high);
    }
}

#[test]
fn very_large_ports_do_not_require_giant_scalar_legalization() {
    let d = build(
        "module t(in a:uint[65537], in b:uint[65537],out y:uint[65537]){
        drive y=(a ^ b) +% b
    }",
    );
    let plan = d.simulation_plan().unwrap();
    let row = Values::from([("a".into(), bit(65536)), ("b".into(), bit(32767))]);
    let expected = bit(65536) + bit(32768);
    assert_eq!(plan.orc().unwrap().step(&row).unwrap().after["y"], expected);
    assert_eq!(
        plan.orc_events().unwrap().event(&row).unwrap()["y"],
        Some(expected)
    );
}

#[test]
fn mismatched_definitions_cannot_alias_a_shorter_input_slot() {
    // Build::definitions is a public map. Mixing two independently checked
    // graphs must not let compiled code read past an operand's storage.
    let pair = |w: usize| {
        Project::default()
            .build(
                &[
                    (
                        "top".into(),
                        format!(
                            "module top(in x:uint[{w}],out y:bit){{inst c=leaf(d=x) drive y=c.y}}"
                        ),
                    ),
                    (
                        "leaf".into(),
                        format!("module leaf(in d:uint[{w}],out y:bit){{drive y=d==1}}"),
                    ),
                ]
                .into(),
                "top",
                &Values::new(),
            )
            .unwrap()
    };
    let mut narrow = pair(129);
    let mut wide = pair(257);
    narrow
        .definitions
        .insert("leaf".into(), wide.definitions.remove("leaf").unwrap());
    let plan = narrow.simulation_plan().unwrap();
    let error = plan.orc().unwrap_err();
    assert_eq!(error.code, "E_IR");
    assert!(error.message.contains("c.d"));
    assert_eq!(plan.orc_events().err().unwrap().code, "E_IR");
    assert!(!plan.has_orc() && !plan.has_orc_events());
}

#[test]
fn packed_trace_budget_counts_each_declared_output_before_allocating() {
    let d = build(
        "module extend(in b:bit,out y:uint[1048576],out z:uint[1048576]) {
        let wide:uint[1048576]=b ? 1 : 0
        drive y=wide
        drive z=wide
    }",
    );
    let plan = d.simulation_plan().unwrap();
    let mut sim = plan.orc().unwrap();
    let row = Values::from([("b".into(), bit(0))]);
    let mut batch = sim.batch();
    for _ in 0..511 {
        sim.push(&mut batch, &row).unwrap();
    }
    assert_eq!(sim.push(&mut batch, &row).unwrap_err().code, "E_VECTOR");
    assert_eq!(batch.len(), 511);
    let got = sim.step(&row).unwrap();
    assert_eq!(got.after["y"], bit(0));
    assert_eq!(got.after["z"], bit(0));
}

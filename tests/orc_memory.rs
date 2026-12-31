#![cfg(feature = "llvm-orc")]
//! A hardware fault may occur before a commit or after it. The next
//! invocation must resume in exactly the last committed state.
use std::collections::BTreeMap;
use xumi::project::{Build, Project};
use xumi::sim::Values;

fn build(source: &str) -> Build {
    let files = BTreeMap::from([("top".into(), source.into())]);
    let images = BTreeMap::from([("DATA".into(), "0a\n0b\n0c\n".into())]);
    Project::default()
        .build_with_images(&files, "top", &Values::new(), &[], &images)
        .unwrap()
}

fn row<const N: usize>(pins: [(&str, u128); N]) -> Values {
    pins.into_iter()
        .map(|(name, v)| (name.into(), v.into()))
        .collect()
}

#[test]
fn simultaneous_access_fault_cancels_all_writes_and_registers() {
    let d = build(
        "module pair(in clk:clock,in r:bit,in a:uint[2],in re:bit,in d:uint[8],in mask:uint[8],
    out peek:uint[8],out held:uint[8],out cycle:uint[8]) {
        sync rising(clk) reset high(r){
            reg count:uint[8]=0
            ram first:uint[8] depth 3 init DATA
            ram second:uint[8] depth 3 init DATA
            port p=read_now(first,a)
            port q=read_disjoint(second,a,re)
            write first(a,d,1,mask)
            write second(a,d,1,mask)
            next count=count +% 1
            drive peek=p
            drive held=q
            drive cycle=count
        }
    }",
    );
    let plan = d.simulation_plan().unwrap();
    let inputs =
        |r, a, re, d, mask| row([("r", r), ("a", a), ("re", re), ("d", d), ("mask", mask)]);
    let rows = [
        inputs(1, 2, 1, 55, 255),
        inputs(0, 2, 0, 0xab, 255),
        inputs(0, 2, 1, 2, 1),
        inputs(0, 2, 0, 0, 255),
    ];
    let mut sim = plan.orc().unwrap();
    let (trace, error) = sim.replay_prefix(&sim.prepare(&rows).unwrap()).unwrap();
    assert_eq!(trace.len(), 2);
    assert_eq!(trace.after(0), &[12, 0, 0]);
    assert_eq!(trace.after(1), &[0xab, 0, 1]);
    let error = error.unwrap();
    assert_eq!(error.code, "E_RAM_COLLISION");
    assert!(error.message.contains("second at address 2"));
    let retry = sim.step(&inputs(0, 2, 1, 2, 0)).unwrap();
    assert_eq!(
        retry.before.unwrap(),
        row([("peek", 0xab), ("held", 0), ("cycle", 1)])
    );
    assert_eq!(
        retry.after,
        row([("peek", 0xab), ("held", 0xab), ("cycle", 2)])
    );
    assert_eq!(
        sim.step(&inputs(0, 3, 1, 8, 255)).unwrap().after,
        row([("peek", 0), ("held", 0), ("cycle", 3)])
    );
}

#[test]
fn fault_after_commit_keeps_low_bits_and_unknown_registers() {
    let d = build(
        "module wide(in c:clock,in r:bit,in d:uint[128],in mask:uint[128],
        in show:bit,in prev:bit,out q:uint[128]){
        sync falling(c) reset high(r) {
            reg saved:uint[128]=0
            ram data:uint[128] depth 1
            port head=read_new(data,0,1)
            write data(0,d,1,mask)
            next saved=head
            drive q=show ? (prev ? saved : head) : 0
        }
    }",
    );
    let plan = d.simulation_plan().unwrap();
    let mut sim = plan.orc().unwrap();
    let make = |r, d, mask, show, prev| {
        row([
            ("r", r),
            ("d", d),
            ("mask", mask),
            ("show", show),
            ("prev", prev),
        ])
    };
    let rows = [
        make(1, 0, 0, 1, 0),
        make(0, 0xbd, 255, 1, 0),
        make(0, 0, 255, 0, 0),
    ];
    let (trace, error) = sim.replay_prefix(&sim.prepare(&rows).unwrap()).unwrap();
    assert_eq!(trace.len(), 1);
    assert_eq!(error.unwrap().code, "E_UNINITIALIZED");
    let high = 1u128 << 127;
    sim.step(&make(0, high, !255, 0, 0)).unwrap();
    // A pre-edge unknown must prevent the attempted full overwrite.
    assert_eq!(
        sim.step(&make(0, 7, u128::MAX, 1, 1)).unwrap_err().code,
        "E_UNINITIALIZED"
    );
    let result = sim.step(&make(0, 0, 0, 1, 0)).unwrap();
    assert_eq!(result.before.unwrap(), row([("q", high | 0xbd)]));
    assert_eq!(result.after, row([("q", high | 0xbd)]));
    let mut fresh = plan.orc().unwrap();
    fresh.step(&rows[0]).unwrap();
    assert_eq!(
        fresh.step(&make(0, high, !255, 1, 0)).unwrap_err().code,
        "E_UNINITIALIZED"
    );
}

#[test]
fn disabled_and_masked_writes_do_not_require_defined_addresses() {
    let d = build(
        "module controls(in c:clock,in r:bit,in mask:uint[8],in en:bit,out outdata:uint[8]){
        sync rising(c) reset high(r) {
            ram pointer:uint[2] depth 1
            ram storage:uint[8] depth 3 init DATA
            port addr=read_now(pointer,0)
            port result=read_now(storage,0)
            write pointer(0,0,0)
            write storage(addr,19,en,mask)
            drive outdata=result
        }
    }",
    );
    let mut sim = d.simulation_plan().unwrap().orc().unwrap();
    for (r, mask, en) in [(1, 255, 1), (0, 0, 1), (0, 255, 0)] {
        assert_eq!(
            sim.step(&row([("r", r), ("mask", mask), ("en", en)]))
                .unwrap()
                .after,
            row([("outdata", 10)])
        );
    }
    let e = sim
        .step(&row([("r", 0), ("mask", 1), ("en", 1)]))
        .unwrap_err();
    assert_eq!(e.code, "E_UNINITIALIZED");
    assert_eq!(e.message, "unknown write address for memory storage");
}

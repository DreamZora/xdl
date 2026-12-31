#![cfg(feature = "llvm-orc")]
//! Explicit-event native plans must preserve per-bit knowledge and bank lifetimes.
use std::collections::BTreeMap;
use xumi::{project::Project, sim::Values};

#[test]
fn a_shared_kernel_reads_each_runners_own_partial_words_and_clamps_spare_addresses() {
    let source = "module Table(in clk:clock,in rst:bit,in addr:uint[2],in we:bit,
        in data:uint[128],in mask:uint[128],out q:uint[128],out choice:uint[128],out zero:bit) {
        sync rising(clk) reset high(rst) {
            reg sel:uint[2]=0
            ram words:uint[128] depth 3
            port cell=read_now(words,sel)
            write words(addr,data,we,mask)
            next sel=addr
            drive q=cell
            drive choice=bit_at(cell,127) ? cell : data
            drive zero=cell == 0
        }
    }";
    let build = Project::default()
        .build(
            &BTreeMap::from([("top".into(), source.into())]),
            "top",
            &Values::new(),
        )
        .unwrap();
    let plan = build.simulation_plan().unwrap();
    let mut first = plan.orc_events().unwrap();
    let mut second = plan.orc_events().unwrap();
    assert!(plan.has_orc_events());
    assert!(!plan.has_orc());
    assert_eq!(first.engine(), "orc");
    let row = |clk: u32, addr: u32, we: u32, data: u128, mask: u128| {
        Values::from([
            ("clk".into(), clk.into()),
            ("addr".into(), addr.into()),
            ("we".into(), we.into()),
            ("data".into(), data.into()),
            ("mask".into(), mask.into()),
            ("rst".into(), 0u32.into()),
        ])
    };
    let top = 1u128 << 127;
    let start = row(0, 2, 1, 7, 7);
    let cold = first.event_bits(&start).unwrap();
    assert_eq!(cold["q"].known, 0u32.into());
    assert_eq!(cold["zero"].known, 0u32.into());
    let write = row(1, 2, 1, 7, 7);
    let (before, after) = first.event_bits_phases(&write).unwrap();
    assert_eq!(before, cold);
    assert_eq!(after["q"].value, 7u32.into());
    assert_eq!(after["q"].known, 7u32.into());
    assert_eq!(after["choice"], after["q"]);
    assert_eq!(after["zero"].value, 0u32.into());
    assert_eq!(after["zero"].known, 1u32.into());
    first.event(&start).unwrap();
    let full = first.event(&row(1, 2, 1, top, !7)).unwrap();
    assert_eq!(full["q"], Some((top + 7).into()));
    // Another runner uses the exact same code but neither its history nor RAM.
    assert_eq!(second.event_bits(&write).unwrap(), cold);
    second.event(&start).unwrap();
    let other = second.event_bits(&row(1, 2, 0, 0, 0)).unwrap();
    assert_eq!(other["q"].known, 0u32.into());
    first.event(&start).unwrap();
    let spare = first.event(&row(1, 3, 1, top, u128::MAX)).unwrap();
    assert_eq!(spare["q"], Some(0u32.into()));
    assert_eq!(spare["zero"], Some(1u32.into()));
    first.event(&start).unwrap();
    assert_eq!(first.event(&row(1, 2, 0, 0, 0)).unwrap(), full);
}

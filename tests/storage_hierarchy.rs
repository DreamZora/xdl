//! Forward connections can reorder an address, write data and a write mask.
//! The immutable specialization is shared. The two running RAMs must not be.
use std::collections::BTreeMap;
use xdl::project::{Build, Project};
use xdl::sim::Values;

const LANE: &str = "module Lane(in c:clock, in r:bit, in addr:uint[2], in d:uint[8],
    in en:bit, in mask:uint[8], out q:uint[8]) {
    sync rising(c) reset high(r) {
        ram bank: uint[8] depth 3 init DATA
        port result = read_now(bank,addr)
        write bank(addr,d,en,mask)
        drive q=result
    }
}";

const TOP: &str = "module Pair(in clk:clock, in rst:bit, in addr:uint[2], in we:bit,
    out a:uint[8], out b:uint[8]) {
    sync rising(clk) reset high(rst) {
        inst left=Lane(c=clk,r=rst,addr=slice(p.q,1,0),d=p.q,en=we,mask=p.q)
        inst right=Lane(c=clk,r=rst,addr=slice(p.q,1,0),d=p.q,en=0,mask=p.q)
        inst p=Rom(clk=clk,rst=rst,addr=addr)
        drive a=left.q
        drive b=right.q
    }
}";

fn build(p: &mut Project, image: &str) -> Build {
    let files = BTreeMap::from([
        ("top".into(), TOP.into()),
        ("lane".into(), LANE.into()),
        (
            "rom".into(),
            include_str!("../examples/storage/rom.xdl").into(),
        ),
    ]);
    let images = BTreeMap::from([
        ("DATA".into(), image.into()),
        (
            "CODE".into(),
            include_str!("../examples/storage/rom.hex").into(),
        ),
    ]);
    p.build_with_images(&files, "top", &Default::default(), &[], &images)
        .unwrap()
}

fn check(b: &Build, first: u32) {
    let plan = b.simulation_plan().unwrap();
    let mut sim = plan.interpreter().unwrap();
    let mut events = plan.event_interpreter().unwrap();
    // ROM produces 0a, a5, ff and 00. Its low two bits address the RAMs.
    for (i, (r, addr, we, pre, post, right)) in [
        (1u32, 0u32, 1u32, first, first, first),
        (0, 0, 1, first, first | 10, first),
        (0, 1, 1, 0x12, 0xb7, 0x12),
        (0, 2, 1, 0, 0, 0),
        (0, 3, 0, 0x34, 0x34, 0x34),
        (1, 0, 1, first | 10, first | 10, first),
    ]
    .into_iter()
    .enumerate()
    {
        let mut row = Values::from([
            ("rst".into(), r.into()),
            ("addr".into(), addr.into()),
            ("we".into(), we.into()),
        ]);
        let step = sim.step(&row).unwrap();
        assert_eq!(step.before.is_some(), i > 0);
        for (clock, a) in [(0u32, pre), (1, post)] {
            row.insert("clk".into(), clock.into());
            let expected = Values::from([("a".into(), a.into()), ("b".into(), right.into())]);
            let observed = events.event(&row).unwrap();
            assert_eq!(observed["a"].as_ref(), Some(&expected["a"]));
            assert_eq!(observed["b"].as_ref(), Some(&expected["b"]));
            if clock == 1 {
                assert_eq!(step.after, expected)
            } else if let Some(before) = &step.before {
                assert_eq!(before, &expected)
            }
        }
    }
}

#[test]
fn forward_read_and_mask_follow_the_image_even_on_cached_replay() {
    let mut p = Project::default();
    let a = build(&mut p, "34\n12\n50");
    check(&a, 0x50);
    check(&a, 0x50);
    let b = build(&mut p, "34\n12\n81");
    check(&b, 0x81);
    check(&a, 0x50);
    let again = build(&mut p, "34\n12\n81");
    assert!(again.rebuilt.is_empty());
    check(&again, 0x81);
}

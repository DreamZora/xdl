//! A synchronized reset can inhibit synchronous writes without assigning
//! anything to the array. Raw asynchronous inputs stop at the root.
use std::collections::BTreeMap;
use xdl::project::Project;
use xdl::sim::Values;

const TOP: &str = "module Pins(in clk:clock, in rst_n:reset, in pad:bit @async,
    out data:uint[8] @sys, out sense:bit @sys) {
    domain sys=rising(clk) reset async_sync low(rst_n)
    sync sys {
        sync_level level=pad
        inst u=Store(c=clk,r=rst_n,x=level)
        drive data=u.q
        drive sense=u.y
    }
}";

const CHILD:&str="module Store(in c:clock, in r:reset, in x:bit @local, out q:uint[8] @local, out y:bit @local) {
    domain local=rising(c) reset async_sync low(r)
    sync local {
        ram mem:uint[8] depth 1 init DATA
        port word=read_now(mem,0)
        write mem(0,word +% 1,1)
        drive q=word
        drive y=x
    }
}";

fn build(top: &str, child: &str) -> xdl::Result<xdl::project::Build> {
    Project::default().build_with_images(
        &BTreeMap::from([("a".into(), top.into()), ("b".into(), child.into())]),
        "a",
        &Default::default(),
        &[],
        &BTreeMap::from([("DATA".into(), "03\n".into())]),
    )
}

#[test]
fn release_protects_memory_writes_and_only_the_local_synchronized_pin_crosses() {
    let d = build(TOP, CHILD).unwrap();
    let mut sim = d.simulation_plan().unwrap().event_interpreter().unwrap();
    let mut step = |clk: u32, rst: u32, value: u32, sense: u32| {
        let row: Values = [("clk", clk), ("rst_n", rst), ("pad", 1)]
            .into_iter()
            .map(|(k, v)| (k.into(), v.into()))
            .collect();
        let out = sim.event(&row).unwrap();
        assert_eq!(out["data"], Some(value.into()));
        assert_eq!(out["sense"], Some(sense.into()));
    };
    step(0, 0, 3, 0);
    for _ in 0..2 {
        step(1, 1, 3, 0);
        step(0, 1, 3, 0);
    }
    step(1, 1, 4, 0);
    step(0, 1, 4, 0);
    step(1, 1, 5, 1);
    step(1, 0, 5, 0);
    for _ in 0..2 {
        step(0, 1, 5, 0);
        step(1, 1, 5, 0);
    }
    step(0, 1, 5, 0);
    step(1, 1, 6, 0);
    d.netmap(true).unwrap();
    let rom = CHILD
        .replace("ram mem", "rom mem")
        .replace("write mem(0,word +% 1,1)", "");
    build(TOP, &rom).unwrap().netmap(true).unwrap();
}

#[test]
fn direct_async_connections_and_other_memory_modes_stay_outside_the_contract() {
    let e = build(&TOP.replace("x=level", "x=pad"), CHILD).unwrap_err();
    assert_eq!(e.code, "E_CDC");
    for mode in ["read_old(mem,0,1)", "read_new(mem,0,1)"] {
        assert_eq!(
            build(TOP, &CHILD.replace("read_now(mem,0)", mode))
                .unwrap_err()
                .code,
            "E_RAM"
        );
    }
    assert_eq!(
        build(TOP, &CHILD.replace("async_sync", "async"))
            .unwrap_err()
            .code,
        "E_RAM"
    );
}

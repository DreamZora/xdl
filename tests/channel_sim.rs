//! Two opposing protocols share both clocks. The receiver only consumes a
//! word if it can also send a receipt through the single-slot event bridge.
use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::project::Project;
use xumi::sim::{EventInterpreter, Observed, Values};

const BOTH: &str = "module RoundTrip(in a:clock,in b:clock,in rst:reset,
    in offer:bit @sender,in payload:uint[257] @sender,
    out space:bit @sender,out receipt:bit @sender,
    out present:bit @receiver,out head:uint[257] @receiver,out can_reply:bit @receiver) {
    domain sender = rising(a) reset async_sync high(rst)
    domain receiver = rising(b) reset async_sync high(rst)
    channel packet:async_fifo[257,2] from sender to receiver
    channel reply:event_bridge from receiver to sender
    sync receiver {
        accept packet(reply.ready)
        send reply(packet.valid)
        drive present = packet.valid
        drive head = packet.data
        drive can_reply = reply.ready
    }
    sync sender {
        send packet(offer,payload)
        accept reply(1)
        drive space = packet.ready
        drive receipt = reply.valid
    }
}";

fn row(clk: u32, rst: u32, payload: Option<&BigUint>) -> Values {
    let mut inputs: Values = [
        ("a", clk),
        ("b", clk),
        ("rst", rst),
        ("offer", u32::from(payload.is_some())),
    ]
    .into_iter()
    .map(|(k, v)| (k.into(), v.into()))
    .collect();
    inputs.insert("payload".into(), payload.cloned().unwrap_or_default());
    inputs
}

fn tick(sim: &mut EventInterpreter<'_>, payload: Option<&BigUint>) -> Observed {
    sim.event(&row(0, 0, payload)).unwrap();
    sim.event(&row(1, 0, payload)).unwrap()
}

fn check(out: Observed, expected: [u32; 4], head: &BigUint) {
    for (s, v) in ["space", "present", "can_reply", "receipt"]
        .into_iter()
        .zip(expected)
    {
        assert_eq!(out[s], Some(v.into()), "{s} in {out:?}");
    }
    assert_eq!(out["head"].as_ref(), Some(head));
}

#[test]
fn wide_data_and_reverse_receipt_do_not_advance_on_the_same_sample() {
    let d = xumi::compile("duplex", BOTH, &Default::default()).unwrap();
    let mut sim = EventInterpreter::new(&d).unwrap();
    let first = (BigUint::from(1u32) << 256usize) + 0x55u32;
    let second = (BigUint::from(1u32) << 129usize) + 0xaau32;
    let empty = &BigUint::ZERO;
    check(sim.event(&row(0, 1, None)).unwrap(), [0, 0, 0, 0], empty);
    for _ in 0..3 {
        check(tick(&mut sim, Some(&first)), [0, 0, 0, 0], empty);
    }
    // Two release edges, then two synchronizer edges. No transfer on edge 4.
    check(tick(&mut sim, Some(&first)), [1, 0, 1, 0], empty);
    check(tick(&mut sim, Some(&first)), [1, 0, 1, 0], empty);
    check(tick(&mut sim, Some(&second)), [0, 0, 1, 0], empty);
    // The full FIFO must not overwrite the first payload.
    check(tick(&mut sim, Some(&second)), [0, 1, 1, 0], &first);
    check(tick(&mut sim, None), [0, 1, 0, 0], &second);
    check(tick(&mut sim, None), [0, 1, 0, 0], &second);
    check(tick(&mut sim, None), [1, 1, 0, 1], &second);
    // A receipt needs two more peer edges after the acknowledgement.
    for _ in 0..2 {
        check(tick(&mut sim, None), [1, 1, 0, 0], &second);
    }
    check(tick(&mut sim, None), [1, 1, 1, 0], &second);
    check(tick(&mut sim, None), [1, 0, 0, 0], empty);
    // Cancel the second receipt with both clocks stopped.
    check(sim.event(&row(1, 1, None)).unwrap(), [0, 0, 0, 0], empty);
    for i in 1..=9 {
        let released = u32::from(i >= 4);
        check(tick(&mut sim, None), [released, 0, released, 0], empty);
    }
}

#[test]
fn explicit_channels_cannot_select_an_implicit_engine_or_cache_a_fallback() {
    for source in [
        include_str!("../examples/storage/event.xum"),
        include_str!("../examples/storage/async_fifo.xum"),
        BOTH,
    ] {
        let files = BTreeMap::from([("top".into(), source.into())]);
        let b = Project::default()
            .build(&files, "top", &Default::default())
            .unwrap();
        let plan = b.simulation_plan().unwrap();
        assert_eq!(plan.interpreter().err().unwrap().code, "E_TARGET");
        #[cfg(feature = "llvm-orc")]
        {
            assert_eq!(plan.orc().unwrap_err().code, "E_TARGET");
            assert!(!plan.has_orc());
        }
        assert!(!plan.has_program(false));
        plan.event_interpreter().unwrap();
        assert!(plan.has_program(true));
    }
}

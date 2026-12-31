use num_bigint::BigUint;
use num_traits::One;
use xumi::{
    compile,
    sim::{Interpreter, Values},
};

fn pins(xs: &[(&str, u32)]) -> Values {
    xs.iter()
        .map(|&(name, n)| (name.to_string(), n.into()))
        .collect()
}

#[test]
fn simultaneous_assignment_and_isolated_instances() {
    let source = "module Swap(in clk: clock, in rst: bit, in hold: bit, out pair: uint[2]){
        sync rising(clk) reset high(rst){
            reg a: bit = 1
            reg b: bit = 0
            next b = hold ? b : a
            next a = hold ? a : b
            drive pair = cat(a,b)
        }
    }";
    let design = compile("swap", source, &Default::default()).unwrap();
    let mut first = Interpreter::new(&design).unwrap();
    let mut other = Interpreter::new(&design).unwrap();
    let rst = pins(&[("rst", 1), ("hold", 1)]);
    let go = pins(&[("rst", 0), ("hold", 0)]);
    assert_eq!(first.step(&rst).unwrap().before, None);
    let s = first.step(&go).unwrap();
    assert_eq!(s.before.unwrap(), pins(&[("pair", 2)]));
    assert_eq!(s.after, pins(&[("pair", 1)]));
    assert_eq!(other.step(&go).unwrap_err().code, "E_UNINITIALIZED");
    assert_eq!(other.step(&rst).unwrap().after, pins(&[("pair", 2)]));
    assert_eq!(
        first.step(&pins(&[("rst", 0)])).unwrap_err().code,
        "E_VECTOR"
    );
    let s = first.step(&rst).unwrap();
    assert_eq!(s.before.unwrap(), pins(&[("pair", 1)]));
    assert_eq!(s.after, pins(&[("pair", 2)]));
}

#[test]
fn underflow_overflow_and_cat_keep_all_bits() {
    let source = "module Wide(in x:uint[257],out y:uint[258],out z:uint[257],out middle:bit){
        let prev=x -% 1
        drive y=cat(bit_at(prev,256),prev)
        drive z=prev +% 1
        drive middle=bit_at(slice(prev,256,128),0)
    }";
    let design = compile("wide", source, &Default::default()).unwrap();
    let mut sim = Interpreter::new(&design).unwrap();
    let s = sim.step(&pins(&[("x", 0)])).unwrap();
    assert_eq!(s.before, None);
    assert_eq!(s.after["y"], (BigUint::one() << 258usize) - 1u32);
    assert_eq!(s.after["z"], BigUint::ZERO);
    assert!(s.after["middle"].is_one());
}

#[test]
fn active_low_reset_and_falling_edges() {
    let source = include_str!("../examples/clocks/falling.xum");
    let design = compile("falling", source, &Default::default()).unwrap();
    let mut sim = Interpreter::new(&design).unwrap();
    for (rst, en, d, expected) in [(0, 1, 1, 0), (1, 1, 1, 1), (1, 0, 0, 1), (0, 0, 1, 0)] {
        let s = sim
            .step(&pins(&[("rst_n", rst), ("enable", en), ("d", d)]))
            .unwrap();
        assert_eq!(s.after, pins(&[("q", expected)]));
    }
}

#[test]
fn rejects_async_release_even_in_a_single_domain() {
    let source = "module A(in clk: clock, in rst: reset, out q: bit @r){
        domain r = rising(clk) reset async_sync high(rst)
        sync r { reg x: bit = 0 next x = !x drive q = x }
    }";
    let d = compile("async", source, &Default::default()).unwrap();
    assert!(matches!(Interpreter::new(&d),Err(e) if e.code=="E_TARGET"));
}

//! Arithmetic oracles use unbounded integers and reduce only at Xumi boundaries.
use num_bigint::BigUint;
use num_traits::One;
use std::collections::BTreeMap;
use xumi::{
    compile,
    ir::Design,
    sim::{EventInterpreter, Interpreter, Values},
};

const WIDTHS: [usize; 11] = [1, 31, 32, 33, 63, 64, 65, 127, 128, 129, 257];

fn representation(max_width: usize) -> &'static str {
    match max_width {
        1..=64 => "u64",
        65..=128 => "u128",
        _ => "biguint",
    }
}

fn design(source: &str, w: usize) -> Design {
    compile(
        "width.xum",
        source,
        &BTreeMap::from([("W".into(), w.into())]),
    )
    .unwrap()
}

fn pairs(w: usize, mut check: impl FnMut(&Values, &BigUint, &BigUint)) {
    let high = BigUint::one() << (w - 1);
    let max = (&high << 1usize) - 1u32;
    let data = [
        BigUint::ZERO,
        BigUint::one(),
        &max / 3u32,
        &high - 1u32,
        high,
        max,
    ];
    for a in &data {
        for b in &data {
            let inputs = Values::from([("a".into(), a.clone()), ("b".into(), b.clone())]);
            check(&inputs, a, b);
        }
    }
}

#[test]
fn wrap_and_compare_without_wider_intermediates() {
    let source = "module Alu[W:pos=1](in a:uint[W], in b:uint[W],
        out sum:uint[W], out diff:uint[W], out logic_out:uint[W],
        out eq:bit, out ne:bit, out lt:bit, out le:bit, out gt:bit, out ge:bit, out signed_lt:bit){
        let sa = bit_at(a,W-1)
        let sb = bit_at(b,W-1)
        drive sum = a +% b
        drive diff = a -% b
        drive logic_out = !sa ? (a & b) : (a | b) ^ a
        drive eq = a == b
        drive ne = a != b
        drive lt = a < b
        drive le = a <= b
        drive gt = a > b
        drive ge = a >= b
        drive signed_lt = (sa != sb) ? sa : (a < b)
    }";
    for w in WIDTHS {
        let d = design(source, w);
        let mut sim = Interpreter::new(&d).unwrap();
        let modulus = BigUint::one() << w;
        assert_eq!(sim.arithmetic(), representation(w));
        let sign = &modulus >> 1usize;
        pairs(w, |inputs, a, b| {
            let expected = Values::from([
                ("sum".into(), (a + b) % &modulus),
                ("diff".into(), (&modulus + a - b) % &modulus),
                (
                    "logic_out".into(),
                    if a < &sign { a & b } else { b - (a & b) },
                ),
                ("eq".into(), (a == b).into()),
                ("ne".into(), (a != b).into()),
                ("lt".into(), (a < b).into()),
                ("le".into(), (a <= b).into()),
                ("gt".into(), (a > b).into()),
                ("ge".into(), (a >= b).into()),
                ("signed_lt".into(), ((a ^ &sign) < (b ^ &sign)).into()),
            ]);
            assert_eq!(
                sim.step(inputs).unwrap().after,
                expected,
                "W={w} {inputs:?}"
            );
        });
    }
}

#[test]
fn carry_and_concat_cross_internal_word_boundaries() {
    // Only internal nodes are W+1 wide. Choosing a path by port width loses the carry.
    let source = "module Extend[W:pos=1](in a:uint[W], in b:uint[W],
        out lower_bits:uint[W], out carry:bit, out shifted:uint[W]){
        let total = a +& b
        let extended = cat(bit_at(b,W-1),a)
        drive lower_bits = slice(total,W-1,0)
        drive carry = bit_at(total,W)
        drive shifted = slice(extended,W,1)
    }";
    for w in WIDTHS {
        let d = design(source, w);
        let mut sim = Interpreter::new(&d).unwrap();
        let modulus = BigUint::one() << w;
        let sign = &modulus >> 1usize;
        assert_eq!(sim.arithmetic(), representation(w + 1));
        let mut before = vec![BigUint::one(); 3];
        let mut after = before.clone();
        pairs(w, |inputs, a, b| {
            assert!(!sim.step_into(inputs, &mut before, &mut after).unwrap());
            let total = a + b;
            let expected = [&total % &modulus, &total / &modulus, a / 2u32 + (b & &sign)];
            assert_eq!(after, expected, "W={w} {inputs:?}");
        });
    }
}

#[test]
fn high_reset_constant_and_rejected_input_preserve_old_state() {
    for w in WIDTHS {
        let modulus = BigUint::one() << w;
        let max = &modulus - 1u32;
        let source = format!(
            "module Acc[W:pos=1](in c:clock, in r:bit, in a:uint[W], out q:uint[W]){{
                sync rising(c) reset high(r){{
                    reg value:uint[W]={max}
                    next value = value +% a
                    drive q = value
                }}
            }}"
        );
        let d = design(&source, w);
        let mut sim = Interpreter::new(&d).unwrap();
        let row = |r: bool, a: BigUint| Values::from([("r".into(), r.into()), ("a".into(), a)]);
        let reset = row(true, BigUint::ZERO);
        assert_eq!(sim.step(&reset).unwrap().after["q"], max);
        assert_eq!(
            sim.step(&row(false, &modulus + 1u32)).unwrap_err().code,
            "E_VECTOR"
        );
        let s = sim.step(&row(false, BigUint::one())).unwrap();
        assert_eq!(s.before.unwrap()["q"], max);
        assert_eq!(s.after["q"], BigUint::ZERO);
        let s = sim.step(&reset).unwrap();
        assert_eq!(s.before.unwrap()["q"], BigUint::ZERO);
        assert_eq!(s.after["q"], max);
    }
}

#[test]
fn partial_initialization_crosses_the_top_bit_only_on_the_last_edge() {
    let source = "module Fill[W:pos=64](in c:clock, out high_bit:bit @r, out low_bit:bit @r,
        out all_bits:uint[W] @r, out overflowed:uint[W] @r, out nonzero:bit @r) {
        domain r = rising(c) reset none
        sync r {
            reg v:uint[W]
            next v=cat(slice(v,W-2,0),bit_at(v,0) | 1)
            drive high_bit=bit_at(v,W-1)
            drive low_bit=bit_at(v,0)
            drive all_bits=v
            drive overflowed=v +% 1
            drive nonzero=v != 0
        }
    }";
    for w in [63, 64, 65, 127, 128, 129, 257] {
        let d = design(source, w);
        let mut sim = EventInterpreter::new(&d).unwrap();
        assert_eq!(sim.arithmetic(), representation(w));
        let clock = |high: bool| Values::from([("c".into(), high.into())]);
        assert_eq!(
            sim.event_slots(&clock(false)).unwrap(),
            &[None, None, None, None, None]
        );
        let one = Some(BigUint::one());
        let partial = [None, one.clone(), None, None, one.clone()];
        for _ in 1..w {
            for high in [true, false] {
                assert_eq!(sim.event_slots(&clock(high)).unwrap(), partial, "W={w}");
            }
        }
        let max = Some((BigUint::one() << w) - 1u32);
        assert_eq!(
            sim.event_slots(&clock(true)).unwrap(),
            [one.clone(), one.clone(), max, Some(BigUint::ZERO), one]
        );
    }
}

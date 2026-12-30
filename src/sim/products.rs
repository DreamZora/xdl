//! Test checked products independently of front-end feature selection.
use super::{Bin, Op, Role, SimulationPlan, Values};
use num_bigint::{BigInt, BigUint};
use num_traits::One;

// Concatenation has the same operands and result type. Replace only these
// two output drivers so the test can exercise the IR in every build.
fn plan(text: &str) -> SimulationPlan {
    let mut design = crate::compile("product.xdl", text, &Default::default()).unwrap();
    for signal in &design.signals {
        if let Role::Output { drive } = signal.role {
            let Op::Binary(Bin::Cat, a, b) = design.nodes[drive].op else {
                panic!("unexpected driver")
            };
            let kind = match signal.name.as_str() {
                "u" => Bin::UMul,
                "s" => Bin::SMul,
                _ => panic!("unexpected output"),
            };
            design.nodes[drive].op = Op::Binary(kind, a, b);
        }
    }
    SimulationPlan::new(design)
}

fn integers(width: usize) -> Vec<BigUint> {
    if width <= 5 {
        return (0..1u32 << width).map(BigUint::from).collect();
    }
    let high = BigUint::one() << (width - 1);
    let mask = (&high << 1usize) - 1u32;
    vec![
        BigUint::ZERO,
        BigUint::one(),
        &mask / 3u32,
        &high - 1u32,
        high,
        mask,
    ]
}

fn signed(word: &BigUint, width: usize) -> BigInt {
    let number = BigInt::from(word.clone());
    if number >= (BigInt::one() << (width - 1)) {
        number - (BigInt::one() << width)
    } else {
        number
    }
}

#[test]
fn asymmetric_products_against_unbounded_signed_integers() {
    let small = (1..=5).flat_map(|a| (1..=5).map(move |b| (a, b)));
    for (a, b) in small.chain([
        (1, 63),
        (32, 32),
        (64, 1),
        (17, 73),
        (1, 127),
        (64, 64),
        (127, 1),
        (128, 1),
        (67, 65),
        (129, 257),
        (512, 512),
    ]) {
        let width = a + b;
        let plan = plan(&format!(
            "module P(in x:uint[{a}],in y:uint[{b}],out u:uint[{width}],out s:uint[{width}]) {{
                drive u = cat(x,y)
                drive s = cat(x,y)
            }}"
        ));
        let mut sim = plan.interpreter().unwrap();
        let mut events = plan.event_interpreter().unwrap();
        #[cfg(feature = "llvm-orc")]
        let mut jit = plan.orc().unwrap();
        #[cfg(feature = "llvm-orc")]
        let mut jit_events = plan.orc_events().unwrap();
        let rhs = integers(b);
        let modulus = BigInt::one() << width;
        for x in integers(a) {
            for y in &rhs {
                let row = Values::from([("x".into(), x.clone()), ("y".into(), y.clone())]);
                let product = signed(&x, a) * signed(y, b);
                let bits = ((product + &modulus) % &modulus).to_biguint().unwrap();
                let expected = Values::from([("u".into(), &x * y), ("s".into(), bits)]);
                assert_eq!(sim.step(&row).unwrap().after, expected);
                let event = events.event(&row).unwrap();
                for (name, value) in &expected {
                    assert_eq!(event[name].as_ref(), Some(value));
                }
                #[cfg(feature = "llvm-orc")]
                {
                    assert_eq!(jit.step(&row).unwrap().after, expected);
                    assert_eq!(jit_events.event(&row).unwrap(), event);
                }
            }
        }
    }
}

#[test]
fn one_unknown_bit_taints_the_full_product_even_times_zero() {
    for a in [7, 63, 64, 127, 128, 257] {
        let width = a + 2;
        let plan = plan(&format!(
            "module T(in clk:clock,in rst:bit,in data:uint[{a}],in y:uint[1],
              out u:uint[{width}],out s:uint[{width}]) {{
            sync rising(clk) reset high(rst) {{
                reg flag:bit = 0
                let x=cat(data,flag)
                next flag = 1
                drive u=cat(x,y)
                drive s=cat(y,x)
            }}
        }}"
        ));
        let row = |clk: bool, rst: bool, y: bool| {
            Values::from([
                ("clk".into(), clk.into()),
                ("rst".into(), rst.into()),
                ("data".into(), 3u32.into()),
                ("y".into(), y.into()),
            ])
        };
        for mut events in [
            plan.event_interpreter().unwrap(),
            #[cfg(feature = "llvm-orc")]
            plan.orc_events().unwrap(),
        ] {
            for y in [false, true] {
                let before = events.event_bits(&row(false, false, y)).unwrap();
                for name in ["u", "s"] {
                    assert_eq!(before[name].known, BigUint::ZERO);
                }
            }
            let reset = events.event_bits(&row(true, true, true)).unwrap();
            let full = (BigUint::one() << width) - 1u32;
            for name in ["u", "s"] {
                assert_eq!(reset[name].known, full);
            }
            assert_eq!(reset["u"].value, BigUint::from(6u32));
            assert_eq!(reset["s"].value, &full - 5u32);
            events.event(&row(false, false, true)).unwrap();
            let next = events.event_bits(&row(true, false, true)).unwrap();
            assert_eq!(next["u"].value, BigUint::from(7u32));
            assert_eq!(next["s"].value, &full - 6u32);
        }
    }
}

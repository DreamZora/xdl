use xdl::compile;

#[test]
fn function_names_are_not_reserved() {
    compile(
        "names.xdl",
        "module P(in shl:bit,in shr:bit,out repeat:bit) {
        let sar=shl | shr
        drive repeat=sar
    }",
        &Default::default(),
    )
    .unwrap();
}

#[cfg(not(feature = "experimental-word-ops"))]
#[test]
fn earlier_builds_reject_word_calls() {
    for name in ["shr", "shl", "sar", "repeat"] {
        let text = format!("module P(in x:uint[1],out y:uint[1]) {{ drive y={name}(x,1) }}");
        assert_eq!(
            compile("old.xdl", &text, &Default::default())
                .unwrap_err()
                .code,
            "E_CALL"
        );
    }
}

#[cfg(feature = "experimental-word-ops")]
mod enabled {
    use super::*;
    use xdl::sim::{Interpreter, Values};

    #[test]
    fn invalid_widths_and_locations() {
        for (expr, code, token) in [
            ("shl(b,1)", "E_TYPE", "b"),
            ("shr(x,b)", "E_TYPE", "b"),
            ("sar(2,k)", "E_TYPE", "2"),
            ("repeat(x,k)", "E_CONST", "k"),
            ("repeat(x,0)", "E_RANGE", "0"),
            (
                "repeat(x,9223372036854775808)",
                "E_RANGE",
                "9223372036854775808",
            ),
            ("shl(x)", "E_CALL", "shl"),
            ("repeat(1,4)", "E_TYPE", "1"),
            ("slice(x,shr(x,1),0)", "E_CONST", "shr"),
        ] {
            let text = format!(
                "module P(in x:uint[4],in k:uint[8],in b:bit,out y:uint[4]) {{ drive y={expr} }}"
            );
            let e = compile("bad.xdl", &text, &Default::default()).unwrap_err();
            assert_eq!(e.code, code, "{expr}: {e:?}");
            assert_eq!(&text[e.at.column - 1..e.at.end_column - 1], token, "{expr}");
        }
    }
    #[test]
    fn every_small_shift_against_integer_model() {
        for w in 1..=5 {
            let text = format!("module P(in x:uint[{w}],in k:uint[4],out l:uint[{w}],out r:uint[{w}],out s:uint[{w}],out z:uint[{}]) {{
                drive l=shl(x,k)
                drive r=shr(x,k)
                drive s=sar(x,k)
                drive z=repeat(x,3)
            }}",3*w);
            let d = compile("all.xdl", &text, &Default::default()).unwrap();
            let mut sim = Interpreter::new(&d).unwrap();
            let mask = (1u32 << w) - 1;
            for x in 0..=mask {
                for k in 0..16u32 {
                    let inputs = Values::from([("x".into(), x.into()), ("k".into(), k.into())]);
                    let y = sim.step(&inputs).unwrap().after;
                    let signed = ((x << (32 - w)) as i32) >> (32 - w);
                    for (name, expected) in [
                        ("l", (x << k) & mask),
                        ("r", x >> k),
                        ("s", (signed >> k) as u32 & mask),
                        ("z", x | x << w | x << (2 * w)),
                    ] {
                        assert_eq!(y[name], expected.into(), "{w} {x} {k} {name}");
                    }
                }
            }
        }
    }
    #[test]
    fn wide_distances_and_repetition_have_bounded_graphs() {
        let d = compile(
            "huge.xdl",
            "module P(in x:uint[17],in k:uint[2000],out y:uint[17],out r:uint[1048576]) {
            drive y=shl(sar(x,k),18446744073709551616)
            drive r=repeat(bit_at(x,1),1048576)
        }",
            &Default::default(),
        )
        .unwrap();
        assert!(d.nodes.len() < 150);
        for target in ["v", "sv"] {
            let rtl = xdl::rtl::emit(&d, target, true).unwrap();
            assert!(rtl.len() < 50000);
        }
    }
}

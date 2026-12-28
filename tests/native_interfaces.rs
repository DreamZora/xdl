//! P0 source/sink interfaces must collapse to ordinary hardware pins.
use xdl::compile;

const PIPE: &str = "module Pipe[W:pos=8](sink a:Link, source b:Link) {
    const P = W + 1
    interface Link {out valid:bit, out data:uint[P], in ready:bit}
    drive b.valid = a.valid
    drive b.data = a.data
    drive a.ready = b.ready
}";

#[test]
fn contextual_words_preserve_old_names() {
    compile(
        "orig.xdl",
        "module X(in source:bit,in sink:bit,out interface:bit){drive interface = source & sink}",
        &Default::default(),
    )
    .unwrap();
}

#[cfg(not(feature = "experimental-interfaces"))]
#[test]
fn syntax_is_opt_in() {
    assert!(compile("pipe.xdl", PIPE, &Default::default()).is_err());
}

#[cfg(feature = "experimental-interfaces")]
mod enabled {
    use super::*;
    use std::collections::BTreeMap;
    use xdl::project::{Build, Project};

    const TOP: &str = "module Top[W:pos=64](sink a:Link, source b:Link) {
        interface Link {out valid:bit, out data:uint[W+1], in ready:bit}
        inst u = Pipe[W=W](a.data=a.data, a.valid=a.valid, b.ready=b.ready)
        drive b.valid=u.b.valid
        drive b.data=u.b.data
        drive a.ready=u.a.ready
    }";

    fn build(top: &str, leaf: &str) -> xdl::Result<Build> {
        let files = BTreeMap::from([
            ("top.xdl".into(), top.into()),
            ("leaf.xdl".into(), leaf.into()),
        ]);
        Project::default().build(&files, "top.xdl", &Default::default())
    }

    fn reject(source: &str, code: &str) {
        let err = compile("pipe.xdl", source, &Default::default()).unwrap_err();
        assert_eq!(err.code, code, "{err:?} for {source}");
    }

    #[test]
    fn reverse_direction_preserves_65_bits_and_flat_outputs() {
        let build = build(TOP, PIPE).unwrap();
        let sig = build.signature();
        assert_eq!(sig["inputs"]["a_data"]["width"], 65);
        assert_eq!(sig["outputs"]["b_data"]["width"], 65);
        assert_eq!(sig["inputs"]["b_ready"]["width"], 1);
        assert_eq!(sig["outputs"]["a_ready"]["width"], 1);
        let pins = &sig["interface_pins"];
        assert_eq!(pins["a_data"]["role"], "sink");
        assert_eq!(pins["a_data"]["path"], "a.data");
        assert_eq!(pins["b_ready"]["role"], "source");
        assert_eq!(pins["b_ready"]["kind"], "Link");
        assert_eq!(pins["b_ready"]["field_at"]["line"], 2);
        assert_eq!(&build.dump()["definitions"]["Top"]["interface_pins"], pins);
        let map = build.netmap(true).unwrap();
        let def = &map["definitions"]["Top"];
        assert_eq!(&def["interface_pins"], pins);
        assert_eq!(
            def["instances"]["u"]["pins"]["a_data"]["references"],
            serde_json::json!(["a_data"])
        );
        for target in ["v", "sv", "rtlil", "gates"] {
            let text = build.rtl(target, true, false).unwrap();
            for pin in [
                "a_data", "a_valid", "a_ready", "b_data", "b_valid", "b_ready",
            ] {
                assert!(text.contains(pin), "{target} missing {pin}");
            }
        }
        let plan = build.simulation_plan().unwrap();
        let mut sim = plan.interpreter().unwrap();
        for v in [0u32, 1] {
            let value = (1u128 << 64) + u128::from(v);
            let sample = sim
                .step(&BTreeMap::from([
                    ("a_data".into(), value.into()),
                    ("a_valid".into(), v.into()),
                    ("b_ready".into(), (1 - v).into()),
                ]))
                .unwrap();
            assert_eq!(
                sample.after,
                BTreeMap::from([
                    ("b_data".into(), value.into()),
                    ("b_valid".into(), v.into()),
                    ("a_ready".into(), (1 - v).into())
                ])
            );
        }
    }

    #[test]
    fn equal_width_permutations_are_legal_and_auditable() {
        // These endpoints carry independent bits. No protocol-level meaning
        // can be inferred from the common type or the name alone.
        let leaf = "module Pipe(sink a:Pair, out y:bit) {
            interface Pair {out x:bit,out z:bit}
            drive y=a.x
        }";
        let top = "module Top(sink b:Pair, out y:bit) {
            interface Pair {out x:bit,out z:bit}
            inst p=Pipe(a.x=b.x, a.z=b.z)
            drive y=p.y
        }";
        let swapped = top.replace("a.x=b.x, a.z=b.z", "a.z=b.x, a.x=b.z");
        for (source, pin, expected) in [(top, "b_x", 1u32), (swapped.as_str(), "b_z", 0u32)] {
            let b = build(source, leaf).unwrap();
            let map = b.netmap(true).unwrap();
            let pins = &map["definitions"]["Top"]["instances"]["p"]["pins"];
            assert_eq!(pins["a_x"]["references"], serde_json::json!([pin]));
            let mut sim = b.simulation_plan().unwrap().interpreter().unwrap();
            let actual = sim
                .step(&BTreeMap::from([
                    ("b_x".into(), 1u32.into()),
                    ("b_z".into(), 0u32.into()),
                ]))
                .unwrap();
            assert_eq!(actual.after["y"], expected.into());
        }
    }

    #[test]
    fn no_alias_or_direction_escape() {
        for (old, new, code) in [
            ("a.data=a.data", "a_data=a.data", "E_PORT"),
            ("a.data=a.data", "a.ready=a.data", "E_PORT"),
            ("a.data=a.data", "a.valid=a.valid", "E_DUP"),
            ("a.data=a.data,", "", "E_PORT"),
            ("a.data=a.data", "a.data=a_data", "E_NAME"),
            ("u.b.data", "u.b_data", "E_NAME"),
            ("u.b.data", "u.a.data", "E_NAME"),
            ("u.b.data", "u.b.typo", "E_NAME"),
            ("W=W", "W=4", "E_TYPE"),
        ] {
            let error = build(&TOP.replace(old, new), PIPE).unwrap_err();
            assert_eq!(error.code, code, "{old} -> {new}: {error:?}");
        }
        let plain = "module Plain(in a_x:bit, out y:bit){drive y=a_x}";
        let top = "module Top(in d:bit,out q:bit){inst u=Plain(a.x=d) drive q=u.y}";
        assert_eq!(build(top, plain).unwrap_err().code, "E_PORT");
    }

    #[test]
    fn malformed_definitions_and_ambiguous_names_are_rejected() {
        for (old, new, code) in [
            ("sink a:Link", "sink a:Missing", "E_INTERFACE"),
            ("sink a:Link", "sink a:Link @async", "E_DOMAIN"),
            ("source b:Link", "source a:Link", "E_DUP"),
            ("sink a:Link", "in a_data:bit, sink a:Link", "E_DUP"),
            ("sink a:Link", "sink a:Link, in a:bit", "E_DUP"),
            ("out valid:bit", "out valid:clock", "E_INTERFACE"),
            ("out valid:bit", "out valid:reset", "E_INTERFACE"),
            ("out valid:bit", "in ready:bit", "E_DUP"),
            (
                "drive b.valid",
                "interface Link {in t:bit} drive b.valid",
                "E_DUP",
            ),
            ("drive b.valid", "let a=a.valid drive b.valid", "E_DUP"),
            ("drive b.valid", "let a_data=a.valid drive b.valid", "E_DUP"),
            ("drive b.valid", "drive b_valid", "E_NAME"),
            ("drive b.valid", "drive a.valid", "E_NAME"),
            ("= a.valid", "= b.valid", "E_NAME"),
            ("= a.valid", "= a_valid", "E_NAME"),
            ("drive b.valid = a.valid", "", "E_MISSING"),
            (
                "drive b.valid",
                "drive b.valid = a.valid drive b.valid",
                "E_DUP",
            ),
        ] {
            reject(&PIPE.replace(old, new), code);
        }
        reject(
            "module X(sink a:L,sink a_b:M){interface L{out b_c:bit} interface M{out c:bit}}",
            "E_DUP",
        );
    }

    #[test]
    fn constants_follow_the_scope_of_the_declaration() {
        let ordinary = PIPE.replace("sink a:Link", "in z:uint[P], sink a:Link");
        reject(&ordinary, "E_NAME");
        compile(
            "pipe.xdl",
            &ordinary.replace("uint[P], sink", "uint[W], sink"),
            &Default::default(),
        )
        .unwrap();
        let unused = "module Top(in d:bit,out q:bit){
            const W=2
            interface L{out y:uint[W]}
            drive q=d
        }";
        compile("top.xdl", unused, &Default::default()).unwrap();
        reject(&unused.replace("uint[W]", "uint[Missing]"), "E_NAME");
        reject(&unused.replace("uint[W]", "uint[0]"), "E_RANGE");
    }

    #[test]
    fn domain_ownership_and_timing_use_logical_paths() {
        let timed = "module Top(in clk:clock @period(10ns), sink a:L @up, source b:L @up) {
            interface L {out x:bit}
            timing {
                input a.x relative rising(clk) min 0ns max 1ns
                output b.x relative rising(clk) min 0ns max 2ns
            }
            domain up = rising(clk) reset none
            domain down = falling(clk) reset none
            sync up {drive b.x=a.x}
            sync down {}
        }";
        let compiled = xdl::compile_with_timing(
            "time.xdl",
            timed,
            &Default::default(),
            &[(
                "io.xdlt",
                "timing for Top { input a.x relative rising(clk) min 0ns max 1ns }",
            )],
        )
        .unwrap();
        let io = &compiled.timing.io;
        assert_eq!(io.len(), 2);
        assert!(io.contains_key("a_x") && io.contains_key("b_x"));
        let d = compiled.design;
        for s in d
            .signals
            .iter()
            .filter(|s| matches!(s.name.as_str(), "a_x" | "b_x"))
        {
            assert_eq!(s.domain.as_deref(), Some("up"));
        }
        reject(&timed.replace("a:L @up", "a:L @down"), "E_CDC");
        reject(&timed.replace("input a.x", "input a_x"), "E_TIMING_TARGET");
        reject(&timed.replace("input a.x", "input b.x"), "E_TIMING_TARGET");
    }
}

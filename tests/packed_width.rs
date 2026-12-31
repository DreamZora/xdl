//! Layout queries share the same widths as pack(), without leaking value names.
use xumi::{compile, ir::Type};

fn reject(source: &str, code: &str) -> xumi::Error {
    let e = compile("width.xum", source, &Default::default()).unwrap_err();
    assert_eq!(e.code, code, "{source}: {e:?}");
    e
}

#[test]
fn scalar_width_does_not_read_a_signal_or_size_a_number() {
    let source = "module T[W:pos=$packed_width(uint[8])](out q:uint[W]) {
        drive q=$packed_width(bit) + $uint_bits(W) + $packed_width(uint[W])
    }";
    let d = compile("width.xum", source, &Default::default()).unwrap();
    assert_eq!(d.signals[0].ty, Type::Uint(8));
    assert_eq!(d.nodes.len(), 1);
    assert!(matches!(&d.nodes[0].op, xumi::ir::Op::Const(n) if n == &13u8.into()));
    reject(&source.replace("uint[8]", "uint[0]"), "E_RANGE");
    for name in ["q", "clock", "reset"] {
        reject(&source.replace("bit)", &format!("{name})")), "E_TYPE");
    }
}

#[cfg(feature = "named-data")]
mod named {
    use super::*;
    use std::collections::BTreeMap;
    use xumi::{project::Project, sim::Interpreter};

    const PACKET: &str = "module T[N:pos=7, const W=$packed_width(Frame)](
        in payload:uint[N],out result:uint[W],out status:uint[$packed_width(Mode)]
    ) where $packed_width(Frame) == N+3 {
        const SIZE = N
        const B = $packed_width(uint[$packed_width(Frame)])
        enum Mode { Idle, Ready, Done }
        struct Data { present:bit, bits:uint[SIZE] }
        struct Frame { tag:Mode, nested:Data }
        let d = Data(present=1, bits=payload)
        let f = Frame(nested=d,tag=Mode.Ready)
        drive result = slice(pack(f),B-1,0)
        drive status = $packed_width(Mode)
    }";

    #[test]
    fn derived_width_and_layout_share_the_same_specialization() {
        for n in [1u32, 7, 65, 129] {
            let params = BTreeMap::from([("N".into(), n.into())]);
            let d = compile("width.xum", PACKET, &params).unwrap();
            assert_eq!(d.parameters, params);
            assert_eq!(d.signals[1].ty, Type::Uint(n as usize + 3));
            assert_eq!(d.signals[2].ty, Type::Uint(2));
            let inputs = BTreeMap::from([("payload".into(), 1u8.into())]);
            let result = Interpreter::new(&d).unwrap().step(&inputs).unwrap().after;
            assert_eq!(
                result["result"],
                (num_bigint::BigUint::from(3u8) << n) + 1u8
            );
            assert_eq!(result["status"], 2u8.into());
        }
    }

    #[test]
    fn sorting_is_not_forward_visibility() {
        for (before, after, code) in [
            ("in payload:uint[N]", "in payload:uint[SIZE]", "E_NAME"),
            ("N+3", "SIZE+3", "E_CONSTRAINT"),
            ("const W=", "const H=SIZE, const W=", "E_NAME"),
            ("const W=", "const H=W, const W=", "E_NAME"),
            ("SIZE = N", "SIZE = B", "E_NAME"),
            ("bits:uint[SIZE]", "bits:Frame", "E_TYPE"),
            ("N:pos=7", "N:pos=$packed_width(Frame)", "E_TYPE"),
            ("const SIZE", "const W", "E_DUP"),
        ] {
            reject(&PACKET.replace(before, after), code);
        }
    }

    #[test]
    fn reports_the_closed_path_and_reference_in_its_own_source() {
        let source = "module T(out q:bit) {
            const W=$packed_width(Frame)
            struct Data {value:uint[W]}
            struct Frame {payload:Data}
            drive q=0
        }";
        let e = reject(source, "E_CONST_CYCLE");
        assert!(e.message.contains("W -> Frame -> Data -> W"), "{e:?}");
        assert_eq!(e.at.line, 3);
        let line = source.lines().nth(2).unwrap();
        assert_eq!(&line[e.at.column - 1..e.at.end_column - 1], "W");
        let (file, related) = e.context.unwrap().secondary.unwrap();
        assert_eq!(file, "width.xum");
        assert_eq!(related.line, 2);
        let e = reject(
            "module T(out y:bit) {
            struct A {a:uint[$packed_width(A)]} drive y=0
        }",
            "E_CONST_CYCLE",
        );
        assert!(e.message.contains("A -> A"));
    }

    #[test]
    fn width_does_not_erase_record_identity_at_child_ports() {
        let parent = "module Top(in x:P,out q:uint[$packed_width(P)]) {
            struct P {flag:bit, payload:uint[3]}
            inst b=Child(i=x)
            drive q=b.y
        }";
        let child = "module Child(in i:P,out y:uint[$packed_width(P)]) {
            struct P {flag:bit, payload:uint[3]}
            drive y=pack(i)
        }";
        let mut files =
            BTreeMap::from([("top".into(), parent.into()), ("leaf".into(), child.into())]);
        let mut project = Project::default();
        let params = Default::default();
        let first = project.build(&files, "top", &params).unwrap().dump();
        files.insert(
            "leaf".into(),
            child.replace("flag:bit, payload:uint[3]", "payload:uint[3], flag:bit"),
        );
        let e = project.build(&files, "top", &params).unwrap_err();
        assert_eq!(e.code, "E_TYPE");
        assert!(e.message.contains("field 1"), "{e:?}");
        files.insert("leaf".into(), child.into());
        assert_eq!(first, project.build(&files, "top", &params).unwrap().dump());
    }
}

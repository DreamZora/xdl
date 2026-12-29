//! Whole-interface links lower to pin-level drives before ordinary type and cycle checks.
use xdl::compile;

#[test]
fn connect_stays_a_legal_identifier() {
    let src = "module M(in connect:bit, out ok:bit){drive ok=connect}";
    compile("old.xdl", src, &Default::default()).unwrap();
}

#[cfg(feature = "interfaces")]
mod enabled {
    use super::*;
    use std::collections::BTreeMap;
    use xdl::project::{Build, Project};

    const PASS: &str = "module pass(sink a:A, source b:B) {
        interface A {out data:sint[5], in ack:bit}
        interface B {in ack:bit, out data:sint[5]}
        connect a -> b
    }";

    fn build(top: &str, child: &str) -> xdl::Result<Build> {
        let files = BTreeMap::from([
            ("top.xdl".into(), top.into()),
            ("pass.xdl".into(), child.into()),
        ]);
        Project::default().build(&files, "top.xdl", &Default::default())
    }

    #[test]
    fn exact_fields_not_declaration_order_or_name() {
        let d = compile("pass.xdl", PASS, &Default::default()).unwrap();
        let mut sim = xdl::sim::Interpreter::new(&d).unwrap();
        for data in 0u32..32 {
            let ack = data & 1;
            let values =
                BTreeMap::from([("a_data".into(), data.into()), ("b_ack".into(), ack.into())]);
            let row = sim.step(&values).unwrap();
            assert_eq!(row.after["a_ack"], ack.into());
            assert_eq!(row.after["b_data"], data.into());
        }
        for (old, new, code) in [
            ("a -> b", "b -> a", "E_INTERFACE"),
            ("a -> b", "a -> c", "E_INTERFACE"),
            ("a -> b", "a -> b.data", "E_NAME"),
            ("a -> b", "a - > b", "E_SYNTAX"),
            ("out data:sint[5]}", "out word:sint[5]}", "E_INTERFACE"),
            ("out data:sint[5]}", "out data:sint[4]}", "E_TYPE"),
            ("out data:sint[5]}", "out data:uint[5]}", "E_TYPE"),
            ("{in ack:bit,", "{out ack:bit,", "E_INTERFACE"),
            ("{in ack:bit,", "{", "E_INTERFACE"),
            ("in ack:bit}", "in ack:bit, out flag:bit}", "E_INTERFACE"),
            ("in ack:bit}", "in ack:uint[1]}", "E_TYPE"),
            ("a -> b", "a -> b drive b.data=a.data", "E_DUP"),
            ("a -> b", "a -> b connect a -> b", "E_DUP"),
        ] {
            let err =
                compile("pass.xdl", &PASS.replace(old, new), &Default::default()).unwrap_err();
            assert_eq!(err.code, code, "{old} -> {new}: {err:?}");
            assert_eq!(err.at.line, 4);
        }
    }

    const TOP: &str = "module top(sink src:L, source dst:L) {
        interface L {out data:sint[5], in ack:bit}
        inst u = pass()
        inst v = pass()
        connect src -> u.a
        connect u.b -> v.a
        connect v.b -> dst
    }";

    #[test]
    fn field_sources_follow_flow_in_both_directions() {
        let b = build(TOP, PASS).unwrap();
        let m = b.netmap(true).unwrap();
        let instances = &m["definitions"]["top"]["instances"];
        for (call, pin, src, receiver, sender) in [
            ("v", "a_data", "u.b_data", 26, 19),
            ("u", "b_ack", "v.a_ack", 19, 26),
        ] {
            let row = &instances[call]["pins"][pin];
            assert_eq!(row["actual"]["line"], 6);
            assert_eq!(row["source"]["line"], 6);
            assert_eq!(row["source"]["column"], receiver);
            assert_eq!(row["actual"]["column"], sender);
            assert_eq!(row["references"], serde_json::json!([src]));
            for kind in ["sv", "v", "rtlil", "gates"] {
                assert!(row[kind]["line"].is_number());
            }
        }
        let mut sim = b.simulation_plan().unwrap().interpreter().unwrap();
        let v = BTreeMap::from([
            ("src_data".into(), 30u8.into()),
            ("dst_ack".into(), 1u8.into()),
        ]);
        let sample = sim.step(&v).unwrap();
        assert_eq!(sample.after["dst_data"], 30u8.into());
        assert_eq!(sample.after["src_ack"], 1u8.into());
    }

    #[test]
    fn child_typing_drivers_and_cycle_checks_still_apply() {
        for (old, new, code) in [
            ("u = pass()", "u = pass(a.data=src.data)", "E_DUP"),
            ("u.b -> v.a", "u.b -> v.b", "E_INTERFACE"),
            ("u.b -> v.a", "w.b -> v.a", "E_NAME"),
            ("u.b -> v.a", "u.bad -> v.a", "E_INTERFACE"),
            ("connect u.b -> v.a", "", "E_PORT"),
            (
                "connect u.b -> v.a",
                "connect u.b -> v.a connect u.b -> v.a",
                "E_DUP",
            ),
            (
                "connect u.b -> v.a",
                "drive src.ack=u.a.ack connect u.b -> v.a",
                "E_SYNTAX",
            ),
            (
                "connect src -> u.a\n        connect u.b -> v.a",
                "connect u.b -> u.a connect src -> v.a",
                "E_COMB_LOOP",
            ),
        ] {
            let e = build(&TOP.replace(old, new), PASS).unwrap_err();
            assert_eq!(e.code, code, "{old} -> {new}: {e:?}");
        }
        let e = build(TOP, &PASS.replace("sint[5]", "uint[5]")).unwrap_err();
        assert_eq!((e.code, e.at.line), ("E_TYPE", 5));
        assert!(e.message.contains("data"));
    }

    #[test]
    fn explicit_calls_still_work_and_keep_their_own_locations() {
        let mixed = TOP.replace("u = pass()", "u = pass(a.data=src.data, a.ack=src.ack)");
        assert_eq!(build(&mixed, PASS).unwrap_err().code, "E_PORT");
        let mixed = TOP
            .replace("u = pass()", "u = pass(a.data=src.data)")
            .replace("connect src -> u.a", "")
            .replace(
                "connect v.b -> dst",
                "connect v.b -> dst drive src.ack=u.a.ack",
            );
        let b = build(&mixed, PASS).unwrap();
        let map = b.netmap(true).unwrap();
        let pins = &map["definitions"]["top"]["instances"]["u"]["pins"];
        assert_eq!(pins["a_data"]["source"]["line"], 3);
        assert_eq!(pins["b_ack"]["source"]["line"], 6);
    }

    #[test]
    fn direct_connection_does_not_synchronize_data() {
        let text = "module T(in c:clock, sink x:A @up,source y:A @down){
            interface A {out data:bit}
            domain up=rising(c) reset none
            domain down=falling(c) reset none
            sync up {}
            sync down {connect x -> y}
        }";
        let e = compile("bad.xdl", text, &Default::default()).unwrap_err();
        assert_eq!((e.code, e.at.line), ("E_CDC", 6));
    }

    #[cfg(feature = "static-generate")]
    #[test]
    fn specialize_then_connect_and_recover() {
        let top = "module top[N:pos=3](sink src:L,source dst:L) {
            interface L {in ack:bit,out data:sint[5]}
            for i in N {
                inst u[i]=pass()
                if i==0 {connect src -> u[i].a}
                else {connect u[i-1].b -> u[i].a}
            }
            connect u[N-1].b -> dst
        }";
        let mut project = Project::default();
        let mut files = BTreeMap::from([
            ("top.xdl".into(), top.into()),
            ("pass.xdl".into(), PASS.to_string()),
        ]);
        for n in [1u32, 5, 1] {
            let params = BTreeMap::from([("N".into(), n.into())]);
            let b = project.build(&files, "top.xdl", &params).unwrap();
            let map = b.netmap(true).unwrap();
            assert_eq!(map["paths"].as_object().unwrap().len(), n as usize + 1);
            for i in 0..n {
                let pin =
                    &map["definitions"]["top"]["instances"][format!("u$gen${i}")]["pins"]["a_data"];
                let expect = if i == 0 {
                    "src_data".into()
                } else {
                    format!("u$gen${}.b_data", i - 1)
                };
                assert_eq!(pin["references"], serde_json::json!([expect]));
            }
            files.insert("pass.xdl".into(), PASS.replace("sint[5]", "sint[6]"));
            assert_eq!(
                project.build(&files, "top.xdl", &params).unwrap_err().code,
                "E_TYPE"
            );
            files.insert("pass.xdl".into(), PASS.into());
            let restored = project.build(&files, "top.xdl", &params).unwrap();
            assert_eq!(restored.netmap(true).unwrap(), map);
        }
    }
}

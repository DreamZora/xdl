//! Parameter specialization, source provenance and resource limits of static bindings.
use xumi::compile;

#[test]
fn for_stays_contextual() {
    let src = "module P(in for:bit, out q:bit){drive q=for}";
    compile("P.xum", src, &Default::default()).unwrap();
}

#[cfg(not(feature = "static-generate"))]
#[test]
fn templates_require_an_explicit_feature() {
    for statement in ["for i in 1 {}", "if 0 == 0 {}", "let a[0]=x"] {
        let src = format!("module P(in x:bit, out q:bit){{ {statement} drive q=x }}");
        assert!(compile("P.xum", &src, &Default::default()).is_err());
    }
}

#[cfg(feature = "static-generate")]
mod enabled {
    use super::compile;
    use std::collections::BTreeMap;
    use xumi::project::{Build, Project};
    use xumi::sim::{Interpreter, Values};

    const PARITY: &str = "module P[N:pos=4](in x:uint[N],out q:bit){
        const COUNT=N
        for i in COUNT {
            if i == 0 {let acc[i]=bit_at(x,i)}
            else {let acc[i]=acc[i-1] ^ bit_at(x,i)}
        }
        drive q=acc[N-1]
    }";

    #[test]
    fn unselected_negative_index_is_never_evaluated() {
        for n in 1..=6u32 {
            let d = compile("P.xum", PARITY, &BTreeMap::from([("N".into(), n.into())])).unwrap();
            let mut sim = Interpreter::new(&d).unwrap();
            for x in 0..(1u32 << n) {
                let sample = sim.step(&Values::from([("x".into(), x.into())])).unwrap();
                assert_eq!(sample.after["q"], (x.count_ones() % 2).into());
            }
        }
    }

    const TOP: &str = "module Top[N:pos=2](in x:bit,out q:bit){
        for r in 2 {
            for i in N {
                if i==0 {let t[r][i]=x}
                else {let t[r][i]=u[r][i-1].q}
                inst u[r][i]=Gate[W=i+1](d=t[r][i])
            }
        }
        if N>9 { inst dead=Missing() }
        for k in 0 { let dead[k]=unknown }
        drive q=u[1][N-1].q
    }";
    const GATE: &str = "module Gate[W:pos=1](in d:bit,out q:bit) where W<=3 {drive q=!d}";

    fn build(project: &mut Project, top: &str, gate: &str, n: u32) -> xumi::Result<Build> {
        let files = BTreeMap::from([
            ("Top.xum".into(), top.into()),
            ("Gate.xum".into(), gate.into()),
        ]);
        project.build(&files, "Top.xum", &BTreeMap::from([("N".into(), n.into())]))
    }

    #[test]
    fn child_discovery_paths_and_source_lines_follow_the_selected_specialization() {
        let mut project = Project::default();
        for n in [2, 3] {
            let b = build(&mut project, TOP, GATE, n).unwrap();
            assert_eq!(b.definitions.len(), n as usize + 1);
            let map = b.netmap(true).unwrap();
            let instances = &map["definitions"]["Top"]["instances"];
            assert_eq!(instances.as_object().unwrap().len(), n as usize * 2);
            for row in 0..2 {
                for i in 0..n {
                    let name = format!("u$gen${row}${i}");
                    assert_eq!(instances[&name]["source"]["line"], 6);
                    assert_eq!(
                        map["paths"][format!("Top.{name}")],
                        format!("Gate$W${}", i + 1)
                    );
                }
            }
            let mut sim = b.simulation_plan().unwrap().interpreter().unwrap();
            for x in 0..2u32 {
                let sample = sim.step(&Values::from([("x".into(), x.into())])).unwrap();
                assert_eq!(sample.after["q"], (x ^ (n % 2)).into());
            }
        }
        let e = build(&mut project, TOP, GATE, 4).unwrap_err();
        assert_eq!(e.code, "E_CONSTRAINT");
        assert!(e.message.contains("Top.u$gen$0$3"), "{e:?}");
        let hot = build(&mut project, TOP, GATE, 3).unwrap();
        assert!(hot.rebuilt.is_empty());
        let cold = build(&mut Project::default(), TOP, GATE, 3).unwrap();
        assert_eq!(hot.netmap(true).unwrap(), cold.netmap(true).unwrap());
    }

    #[test]
    fn nested_instance_pin_spans_follow_the_edited_template_after_replay() {
        let outer = "module wrapper[N:pos=2](in d:bit,out q:bit){
            inst mid=Top[N=N](x=d)
            drive q=mid.q
        }";
        let mut project = Project::default();
        let compile = |p: &mut Project, text: &str, n: u32| {
            let sources = BTreeMap::from([
                ("wrapper.xum".into(), outer.into()),
                ("Top.xum".into(), text.into()),
                ("Gate.xum".into(), GATE.into()),
            ]);
            p.build(
                &sources,
                "wrapper.xum",
                &Values::from([("N".into(), n.into())]),
            )
        };
        let mut old: Option<(Build, serde_json::Value)> = None;
        for (extra, count) in [(0, 2), (2, 3), (2, 3), (0, 2)] {
            let text = "\n".repeat(extra) + TOP;
            let line = text.lines().nth(5 + extra).unwrap();
            let pin_column = line.find("d=t").unwrap() + 1;
            let b = compile(&mut project, &text, count).unwrap();
            b.incremental_simulation_plan(false).unwrap();
            let cold = compile(&mut Project::default(), &text, count).unwrap();
            for kind in ["sv", "v", "rtlil", "gates"] {
                assert_eq!(
                    b.rtl(kind, true, false).unwrap(),
                    cold.rtl(kind, true, false).unwrap()
                );
            }
            let map = b.netmap(true).unwrap();
            assert_eq!(map, cold.netmap(true).unwrap());
            let key = format!("Top$N${count}");
            let def = &map["definitions"][&key];
            assert_eq!(def["source"], "Top.xum");
            let calls = def["instances"].as_object().unwrap();
            assert_eq!(calls.len(), 2 * count as usize);
            for row in 0..2 {
                for i in 0..count {
                    let pin = &calls[&format!("u$gen${row}${i}")]["pins"]["d"];
                    assert_eq!(pin["source"]["line"], 6 + extra);
                    assert_eq!(pin["actual"]["line"], 6 + extra);
                    assert_eq!(pin["source"]["column"], pin_column);
                    assert_eq!(pin["actual"]["column"], pin_column + 2);
                    assert_eq!(
                        pin["references"],
                        serde_json::json!([format!("t$gen${row}${i}")])
                    );
                }
            }
            if let Some((previous, original)) = old.as_ref() {
                assert_eq!(previous.netmap(true).unwrap(), *original);
            }
            old = Some((b, map));
        }
        let invalid = compile(&mut project, TOP, 4).unwrap_err();
        assert_eq!(invalid.code, "E_CONSTRAINT");
        assert!(invalid.message.contains("wrapper.mid.u$gen$0$3"));
        let restored = compile(&mut project, TOP, 2).unwrap();
        assert_eq!(restored.netmap(true).unwrap(), old.unwrap().1);
    }

    #[test]
    fn generated_feedback_requires_a_real_register_and_the_same_clock_edge() {
        let top = "module Top[N:pos=3](in c:clock,in r:reset,in load:bit,out q:bit) {
            sync falling(c) reset high(r) {
                for i in N {
                    if i==0 { let d[i]=load | tap[N-1].q }
                    else { let d[i]=tap[i-1].q }
                    inst tap[i]=Gate(c=c,r=r,d=d[i])
                }
                drive q=tap[N-1].q
            }
        }";
        let gate = "module Gate(in c:clock,in r:reset,in d:bit,out q:bit) {
            sync falling(c) reset high(r) {
                reg saved:bit=0
                next saved=d
                drive q=saved
            }
        }";
        let mut p = Project::default();
        for n in [1, 3, 8] {
            let b = build(&mut p, top, gate, n).unwrap();
            assert_eq!(b.definitions.len(), 2);
            let plan = b.simulation_plan().unwrap();
            let mut sim = plan.interpreter().unwrap();
            #[cfg(feature = "llvm-orc")]
            let mut orc = plan.orc().unwrap();
            let mut before = None;
            for t in 0..(3 * n + 1) {
                let r = u32::from(t == 0 || t > 2 * n);
                let load = u32::from(t == 1);
                let inputs = Values::from([("r".into(), r.into()), ("load".into(), load.into())]);
                let sample = sim.step(&inputs).unwrap();
                let expected = u32::from(t == n || t == 2 * n);
                assert_eq!(sample.before, before);
                assert_eq!(sample.after["q"], expected.into());
                #[cfg(feature = "llvm-orc")]
                assert_eq!(orc.step(&inputs).unwrap(), sample);
                before = Some(sample.after);
            }
        }
        let edge = build(&mut p, top, &gate.replace("falling", "rising"), 3).unwrap_err();
        assert_eq!(edge.code, "E_CLOCK", "{edge:?}");
        let direct = build(&mut p, top, &gate.replace("q=saved", "q=d"), 3).unwrap_err();
        assert_eq!(direct.code, "E_COMB_LOOP", "{direct:?}");
    }

    fn module(body: &str) -> String {
        format!("module P(in x:bit,out q:bit){{\n {body}\n drive q=x }}")
    }

    #[test]
    fn guards_and_typed_locals_use_naturals() {
        for op in ["==", "!=", "<", "<=", ">", ">="] {
            let (a, b) = match op {
                "==" | "<=" | ">=" => (2, 2),
                ">" => (3, 2),
                _ => (1, 2),
            };
            let body = format!(
                "if {a} {op} {b} {{for i in 4 {{ let n[i]:uint[i+1]=i }} }} else {{let bad=missing}}"
            );
            compile("P.xum", &module(&body), &Default::default()).unwrap();
        }
    }

    #[test]
    fn static_control_cannot_depend_on_hardware_or_leak_the_iterator() {
        for (body, code) in [
            ("for i in x {}", "E_CONST"),
            ("if x == 1 {}", "E_CONST"),
            ("if 1 {}", "E_CONST"),
            ("let v[x]=x", "E_CONST"),
            ("let v[0]=x let z=v[x]", "E_CONST"),
            ("for i in 2 {let v[i-1]=x}", "E_CONST"),
            ("for i in 2 {let v[0]=x}", "E_DUP"),
            ("for i in 2 {let v=x}", "E_DUP"),
            ("for x in 1 {}", "E_DUP"),
            ("let i=x for i in 1 {let v[i]:bit=i}", "E_DUP"),
            ("if 1==1 {let i=x} for i in 1 {}", "E_DUP"),
            ("for i in 2 {for i in 1 {}}", "E_DUP"),
            ("for i in 2 {let i=x}", "E_DUP"),
            ("for i in 1 {} let v=i", "E_NAME"),
            ("let v[0]=x let z=v[1]", "E_NAME"),
            ("for i in 2 {drive q=x}", "E_SYNTAX"),
            ("if 1==1 {} else {let a=}", "E_SYNTAX"),
        ] {
            let e = compile("P.xum", &module(body), &Default::default()).unwrap_err();
            assert_eq!((e.code, e.at.line), (code, 2), "{body}: {e:?}");
        }
    }

    #[test]
    fn iterations_cannot_capture_registers_or_leak_across_disjoint_loops() {
        let src = "module R(in clk:clock, in rst:reset, out q:bit) {
            sync rising(clk) reset high(rst) {
                reg i:bit=0
                for i in 1 {let step_q[i]:bit=i}
                next i=step_q[0]
                drive q=i
            }
        }";
        let error = compile("R.xum", src, &Default::default()).unwrap_err();
        assert_eq!(error.code, "E_DUP", "{error:?}");
        compile(
            "P.xum",
            &module("if 0==1 {let i=x} for i in 2 {let a[i]=x} for i in 2 {let b[i]=a[i]}"),
            &Default::default(),
        )
        .unwrap();
    }

    #[test]
    fn limits_cover_empty_loops_large_naturals_and_nested_work() {
        let nested = |n| format!("{}{}", "if 1==1 {".repeat(n), "}".repeat(n));
        compile("P.xum", &module(&nested(16)), &Default::default()).unwrap();
        for body in [
            nested(17),
            format!("let v{}=x", "[0]".repeat(17)),
            "for i in 65537 {}".into(),
            "for i in 18446744073709551616 {}".into(),
            "for i in 2 {for j in 40000 {}}".into(),
        ] {
            let e = compile("P.xum", &module(&body), &Default::default()).unwrap_err();
            assert_eq!(e.code, "E_LIMIT", "{body}: {e:?}");
        }
    }

    #[test]
    fn the_project_budget_counts_cached_specializations_once() {
        let gate = "module Gate[W:pos=1](in d:bit,out q:bit){for i in 35000 {} drive q=d}";
        let top = "module Top[N:pos=1](in x:bit,out q:bit){
            inst a=Gate[W=1](d=x)
            inst b=Gate[W=N](d=a.q)
            drive q=b.q
        }";
        // Both the first and the last specialization can be a cache hit.
        for source in [
            top.to_owned(),
            top.replace("W=1", "W=N")
                .replace("inst b=Gate[W=N]", "inst b=Gate[W=1]"),
        ] {
            let mut p = Project::default();
            build(&mut p, &source, gate, 1).unwrap();
            let hot = build(&mut p, &source, gate, 2).unwrap_err();
            let cold = build(&mut Project::default(), &source, gate, 2).unwrap_err();
            assert_eq!(hot.code, "E_LIMIT");
            assert_eq!(format!("{hot:?}"), format!("{cold:?}"));
            assert!(build(&mut p, &source, gate, 1).unwrap().rebuilt.is_empty());
        }
    }

    #[test]
    fn a_cached_subtree_reports_the_same_overflowing_leaf_as_a_fresh_walk() {
        let sources = BTreeMap::from([
            (
                "Top.xum".into(),
                "module Top[N:pos=1](in x:bit,out q:bit){
                for i in N*16000 {}
                inst gate=Gate(x=x)
                drive q=gate.q
            }"
                .into(),
            ),
            (
                "Gate.xum".into(),
                "module Gate(in x:bit,out q:bit){
                for i in 20000 {}
                inst leaf=Leaf(x=x)
                drive q=leaf.q
            }"
                .into(),
            ),
            (
                "Leaf.xum".into(),
                "module Leaf(in x:bit,out q:bit){for i in 20000 {} drive q=x}".into(),
            ),
        ]);
        let mut p = Project::default();
        p.build(&sources, "Top.xum", &Default::default()).unwrap();
        let n = BTreeMap::from([("N".into(), 2u32.into())]);
        let hot = p.build(&sources, "Top.xum", &n).unwrap_err();
        let cold = Project::default()
            .build(&sources, "Top.xum", &n)
            .unwrap_err();
        assert_eq!(hot.code, "E_LIMIT");
        assert_eq!(hot.source.as_deref(), Some("Leaf.xum"));
        assert!(hot.message.contains("Top.gate.leaf"));
        assert_eq!(format!("{hot:?}"), format!("{cold:?}"));
    }
}

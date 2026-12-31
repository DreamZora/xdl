#![cfg(feature = "named-data")]
//! Exercise identity at the binding site, through state, and across build snapshots.
use std::collections::BTreeMap;
use xumi::{
    project::Project,
    sim::{Interpreter, Values},
};

type Files = BTreeMap<String, String>;
const CHOOSE: &str = include_str!("../experiments/stage115/choose.xum");
const CAPTURE: &str = include_str!("../experiments/stage115/capture.xum");

fn program(top: &str, leaf: &str) -> Files {
    Files::from([
        ("app.xum".into(), top.into()),
        ("leaf.xum".into(), leaf.into()),
    ])
}

#[test]
fn record_and_enum_bindings_share_only_the_matching_implementation() {
    let mut files = program(
        include_str!("../experiments/stage115/command_bank.xum"),
        CHOOSE,
    );
    files.insert("capture.xum".into(), CAPTURE.into());
    let b = Project::default()
        .build(&files, "app.xum", &Values::new())
        .unwrap();
    assert_eq!(b.definitions.len(), 5);
    let calls = &b.root().design.instances;
    assert_eq!(calls[1].definition, calls[2].definition);
    assert_ne!(calls[0].definition, calls[1].definition);
    let dump = b.dump();
    for (i, ty) in [(0, "PortId"), (1, "Opcode")] {
        let entry = &dump["definitions"][&calls[i].definition];
        assert_eq!(entry["type_parameters"]["T"]["name"], ty);
        assert_eq!(
            entry["signature"]["inputs"]["a"]["layout"],
            entry["type_parameters"]["T"]
        );
        assert_eq!(
            entry["signature"]["outputs"]["data"]["layout"],
            entry["type_parameters"]["T"]
        );
    }
    let design = b.simulation_design().unwrap();
    let mut sim = Interpreter::new(&design).unwrap();
    for (rst, enables, a, c, x, y) in [
        (1u32, 7u32, 1u32, 2u32, 0u32, 0u32),
        (0, 7, 2, 3, 2, 3),
        (0, 2, 1, 0, 1, 3),
        (0, 1, 0, 1, 1, 1),
    ] {
        let pins = Values::from([
            ("rst".into(), rst.into()),
            ("enables".into(), enables.into()),
            ("swap".into(), 0u32.into()),
            ("port_a".into(), 0u32.into()),
            ("port_b".into(), 0u32.into()),
            ("cmd_a".into(), a.into()),
            ("cmd_b".into(), c.into()),
        ]);
        let after = sim.step(&pins).unwrap().after;
        assert_eq!(after["left"], x.into());
        assert_eq!(after["right"], y.into());
        assert_eq!(after["invalid"], u32::from(y == 3).into());
    }
}

#[test]
fn layout_order_and_width_invalidate_the_right_specialization() {
    let leaf="module route[T:type, N:pos=2, const K=$packed_width(T)](in d:T,out q:T,out bits_out:uint[K]){
        let word:T=d
        drive q=word
        drive bits_out=pack(word)
    }";
    let top = "module app[W:pos=2](in d:Item,out q:Item,out bits_out:uint[W+1]){
        struct Item { flag:bit, code:uint[W] }
        inst u=route[N=1, T=Item](d=d)
        drive q=u.q
        drive bits_out=u.bits_out
    }";
    let swapped = top.replace("flag:bit, code:uint[W]", "code:uint[W], flag:bit");
    let mut project = Project::default();
    let mut symbols = vec![];
    for (text, w) in [
        (top, 2u32),
        (top, 2),
        (&swapped, 2),
        (&swapped, 3),
        (top, 2),
    ] {
        let files = program(text, leaf);
        let params = Values::from([("W".into(), w.into())]);
        let hot = project.build(&files, "app.xum", &params).unwrap();
        let cold = Project::default()
            .build(&files, "app.xum", &params)
            .unwrap();
        assert_eq!(hot.dump(), cold.dump());
        assert_eq!(hot.netmap(true).unwrap(), cold.netmap(true).unwrap());
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                hot.rtl(fmt, true, false).unwrap(),
                cold.rtl(fmt, true, false).unwrap()
            );
        }
        let child = &hot.root().design.instances[0].definition;
        assert_eq!(
            hot.definitions[child].design.layouts["q"].width,
            w as usize + 1
        );
        symbols.push(child.clone());
    }
    assert_eq!(symbols[0], symbols[1]);
    assert_ne!(symbols[1], symbols[2]);
    assert_ne!(symbols[2], symbols[3]);
    assert_eq!(symbols[4], symbols[0]);
}

#[test]
fn only_an_explicit_named_payload_may_cross_the_boundary() {
    let top = "module app(in d:A,in other:B,out q:A){ struct A{v:bit} enum B{Idle,Run}
        inst u=route[T=A](d=d) drive q=u.q }";
    let leaf = "module route[T:type](in d:T,out q:T){drive q=d}";
    let mut project = Project::default();
    let ok = program(top, leaf);
    let original = project
        .build(&ok, "app.xum", &Values::new())
        .unwrap()
        .dump();
    for (files, code) in [
        (program(&top.replace("[T=A]", ""), leaf), "E_PARAM"),
        (program(&top.replace("T=A", "U=A"), leaf), "E_PARAM"),
        (program(&top.replace("T=A", "T=2"), leaf), "E_PARAM"),
        (program(&top.replace("T=A", "T=A,T=A"), leaf), "E_DUP"),
        (program(&top.replace("T=A", "T=B"), leaf), "E_TYPE"),
        (program(&top.replace("d=d", "d=other"), leaf), "E_TYPE"),
        (program(&top.replace("d=d", "d=pack(d)"), leaf), "E_TYPE"),
        (
            program(top, &leaf.replace("drive q=d", "drive q=d.v")),
            "E_FIELD",
        ),
        (
            program(top, &leaf.replace("drive q=d", "drive q=T(v=0)")),
            "E_TYPE",
        ),
        (
            program(top, &leaf.replace("drive q=d", "drive q=T.Idle")),
            "E_FIELD",
        ),
        (
            program(top, &leaf.replace("T:type", "T:type, R:type")),
            "E_PARAM",
        ),
        (program(top, &leaf.replace("in d:T", "in d:A")), "E_SYNTAX"),
    ] {
        let e = project
            .build(&files, "app.xum", &Values::new())
            .unwrap_err();
        assert_eq!(e.code, code, "{files:?}: {e:?}");
        assert!(e.source.is_some() && e.at.column < e.at.end_column);
        assert_eq!(
            project
                .build(&ok, "app.xum", &Values::new())
                .unwrap()
                .dump(),
            original
        );
    }
    assert_eq!(
        xumi::compile("leaf.xum", leaf, &Values::new())
            .unwrap_err()
            .code,
        "E_PARAM"
    );
}

#[test]
fn two_callers_can_use_the_same_type_name_with_different_layouts() {
    let top = "module panel(in x:bit,out a:bit,out b:bit) {
        inst one=left(x=x)
        inst two=right(x=x)
        drive a=one.q
        drive b=two.q
    }";
    let client = |module: &str, fields: &str| {
        format!(
            "import service.select
        module {module}(in x:bit,out q:bit) {{
            struct Item {{ {fields} }}
            inst u=select.choose[T=Item](take_b=0, a=Item(a=x,b=0), b=Item(a=1,b=1))
            drive q=bit_at(pack(u.data),0)
        }}"
        )
    };
    let mut files = Files::from([
        ("panel.xum".into(), top.into()),
        ("left.xum".into(), client("left", "a:bit,b:bit")),
        ("right.xum".into(), client("right", "b:bit,a:bit")),
        (
            "service/select.xum".into(),
            r#"library select { export choose from "choose.xum" }"#.into(),
        ),
        ("service/choose.xum".into(), CHOOSE.into()),
    ]);
    let roots = Files::from([("service.select".into(), "service/select.xum".into())]);
    let check = |project: &mut Project, files: &Files| {
        project
            .build_with_libraries(
                files,
                "panel.xum",
                &Values::new(),
                &[],
                &Files::new(),
                &roots,
            )
            .unwrap()
    };
    let mut project = Project::default();
    for (fields, distinct) in [
        ("b:bit,a:bit", true),
        ("a:bit,b:bit", false),
        ("b:bit,a:bit", true),
    ] {
        files.insert("right.xum".into(), client("right", fields));
        let result = check(&mut project, &files);
        let lhs = &result.definitions["left"].design.instances[0].definition;
        let rhs = &result.definitions["right"].design.instances[0].definition;
        assert_eq!(lhs != rhs, distinct);
        assert_eq!(result.dump(), check(&mut Project::default(), &files).dump());
        let model = result.simulation_design().unwrap();
        let after = Interpreter::new(&model)
            .unwrap()
            .step(&Values::from([("x".into(), 1u32.into())]))
            .unwrap()
            .after;
        assert_eq!(after["a"], 0u32.into());
        assert_eq!(after["b"], u32::from(distinct).into());
    }
}

#[cfg(feature = "static-generate")]
#[test]
fn arrays_keep_their_axes_in_the_caller_but_not_in_a_generic_leaf() {
    let top = "module app(in a: Word, out q: bit) {
        array Word[3]: bit
        inst x = route[T = Word](a = a)
        let selected = x.data
        drive q = selected[1]
    }";
    let leaf = "module route[T: type](in a: T, out data: T) { drive data = a }";
    let mut project = Project::default();
    let run = |project: &mut Project, body: &str| {
        project
            .build(&program(top, body), "app.xum", &Values::new())
            .map(|b| b.dump())
    };
    let expected = run(&mut project, leaf).unwrap();
    for access in ["a[1]", "in_bounds(a, 1)"] {
        let wrong = leaf.replace("drive data", &format!("let leak = {access} drive data"));
        let e = run(&mut project, &wrong).unwrap_err();
        assert_eq!(e.code, "E_TYPE");
        assert!(e.message.contains("no visible axes"));
        assert_eq!(run(&mut project, leaf).unwrap(), expected);
    }
}

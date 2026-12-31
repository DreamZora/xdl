//! Configuration lists exist before elaboration; unlike hardware arrays,
//! selecting an item cannot introduce registers or muxes.
use std::collections::BTreeMap;
use xumi::{
    compile,
    ir::{Op, Type},
    sim::{Interpreter, Values},
};

fn reject(source: &str, code: &str, token: &str) {
    let e = compile("test.xum", source, &Values::new()).unwrap_err();
    assert_eq!(e.code, code, "{e:?}");
    let line = source.lines().nth(e.at.line - 1).unwrap();
    assert_eq!(&line[e.at.column - 1..e.at.end_column - 1], token, "{e:?}");
}

#[test]
fn parameterized_table_and_nested_prefixes_are_static() {
    let source = "module widths[B:pos=2,const L=[0,B,B,twice(B)],const N=$len(L)](
        out word:uint[$sum(L)],out selected:uint[8],out count:uint[4]) where N > 1 {
        const fn twice(x:pos) -> pos {return x * 2}
        const IDS = [0,1,N-1]
        const BYTES = [$offset(L,0), $offset(L,2), $offset(L,N)]
        drive word=$at(BYTES,0)+$at(BYTES,1)+$at(BYTES,2)
        drive selected=$at(L,$at(IDS,2))
        drive count=N
    }";
    for b in [2u32, 8, 33] {
        let d = compile("w.xum", source, &BTreeMap::from([("B".into(), b.into())])).unwrap();
        assert_eq!(d.parameters.len(), 1);
        assert_eq!(d.signals[0].ty, Type::Uint(4 * b as usize));
        assert_eq!(d.nodes.len(), 3);
        assert!(d.nodes.iter().all(|node| matches!(node.op, Op::Const(_))));
        let mut sim = Interpreter::new(&d).unwrap();
        let sample = sim.step(&Values::new()).unwrap();
        assert_eq!(sample.after["word"], (5 * b).into());
        assert_eq!(sample.after["selected"], (2 * b).into());
        assert_eq!(sample.after["count"], 4u8.into());
    }
    let overrides = Values::from([("L".into(), 1u8.into())]);
    assert_eq!(
        compile("w.xum", source, &overrides).unwrap_err().code,
        "E_PARAM"
    );
}

#[test]
fn index_errors_and_capture_are_located_before_hardware() {
    for (expr, code, token) in [
        ("$at(A, 2)", "E_RANGE", "2"),
        ("$offset(A, 3)", "E_RANGE", "3"),
        (
            "$at(A, 18446744073709551616)",
            "E_RANGE",
            "18446744073709551616",
        ),
        ("$at(A, x)", "E_CONST", "x"),
        ("$sum(x)", "E_CONST", "x"),
        ("$len(A, 1)", "E_CALL", "$len"),
        ("$at(A)", "E_CALL", "$at"),
        ("$offset(B, 0)", "E_NAME", "B"),
        ("$len(7)", "E_CONST", "7"),
        ("$list(1)", "E_CALL", "$list"),
        ("A", "E_CONST", "A"),
    ] {
        let source =
            format!("module T(in x:uint[1],out y:uint[4]){{const A=[1,2] drive y={expr}}}");
        reject(&source, code, token);
    }
    for (value, code, token) in [
        ("[]", "E_SYNTAX", "]"),
        ("[3,]", "E_SYNTAX", "]"),
        ("[3, -1]", "E_CONST", "-1"),
        ("[1, $sum(A)]", "E_CONST_CYCLE", "A"),
        ("[7, 1/0]", "E_DIV", "/"),
        ("[1, x]", "E_CONST", "x"),
    ] {
        let source = format!("module T(in x:bit){{const A={value}}}");
        reject(&source, code, token);
    }
    reject(
        "module T(in data:bit){const A=[3] const fn f(x:nat)->nat{return $at(A,x)}}",
        "E_CONST",
        "$at",
    );
    reject("module T(in data:bit){const A=[3] const A=3}", "E_DUP", "A");
    reject(
        "module T(out x:uint[$sum(A)]){const A=[1] drive x=0}",
        "E_NAME",
        "A",
    );
}

#[cfg(feature = "named-data")]
#[test]
fn table_references_obey_layout_order_and_header_scope() {
    let source = "module T[const L=[$packed_width(Tag),1]](out x:uint[$sum(L)]) {
        const W=[2,3]
        struct Tag { data:uint[$at(W,1)] }
        drive x=$at(L,0)
    }";
    let d = compile("tag.xum", source, &Values::new()).unwrap();
    assert_eq!(d.signals[0].ty, Type::Uint(4));
    reject(&source.replace("$sum(L)", "$sum(W)"), "E_CONST", "W");
    let cycle = source.replace("$at(W,1)", "$at(L,1)");
    let e = compile("tag.xum", &cycle, &Values::new()).unwrap_err();
    assert_eq!(e.code, "E_CONST_CYCLE");
    assert!(e.message.contains("Tag") && e.message.contains("L"));
}

#[cfg(feature = "static-generate")]
#[test]
fn specialization_edits_and_dead_branches_retain_correct_constants() {
    use xumi::project::Project;
    let template = "module T[const W=[1,2,3]](in a:uint[$sum(W)],out b:uint[$sum(W)]) {
        for i in $len(W) {
            let part[i]=slice(a,$offset(W,i+1)-1,$offset(W,i))
            if i == 0 { let acc[i]=part[i] }
            else { let acc[i]=cat(acc[i-1],part[i]) }
        }
        if $len(W)==3 { let word=acc[2] }
        else { let word=acc[$at(W,89)] }
        drive b=word
    }";
    let mut live = Project::default();
    for (config, expected) in [("1,2,3", 32u8), ("2,3", 0), ("2,1,3", 16), ("1,2,3", 32)] {
        let source = template.replace("1,2,3", config);
        let files = BTreeMap::from([("t".into(), source)]);
        let hot = live.build(&files, "t", &Values::new());
        let cold = Project::default().build(&files, "t", &Values::new());
        if config == "2,3" {
            let e = hot.unwrap_err();
            assert_eq!(e.code, "E_RANGE");
            assert_eq!(cold.unwrap_err().at, e.at);
            continue;
        }
        let hot = hot.unwrap();
        let cold = cold.unwrap();
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                hot.rtl(fmt, true, false).unwrap(),
                cold.rtl(fmt, true, false).unwrap()
            );
        }
        let mut sim = Interpreter::new(&hot.root().design).unwrap();
        let step = sim.step(&Values::from([("a".into(), 1u8.into())])).unwrap();
        assert_eq!(step.after["b"], expected.into());
    }
}

#[test]
fn table_size_boundary_and_overflow_keep_the_element_location() {
    let values = "1,".repeat(65535);
    let source = format!("module T[const W=[{values}1]](out n:uint[17]){{drive n=$sum(W)}}");
    let d = compile("limit", &source, &Values::new()).unwrap();
    assert!(matches!(&d.nodes[0].op,Op::Const(n) if n==&65536u32.into()));
    reject(&source.replace("1]]", "1,7]]"), "E_LIMIT", "7");
}

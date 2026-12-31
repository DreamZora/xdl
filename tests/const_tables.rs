//! Static record columns preserve order and source provenance through transforms.
use xumi::{
    compile,
    ir::{Op, Type},
    sim::Values,
};

fn reject(source: &str, code: &str, word: &str) -> xumi::Error {
    let e = compile("t.xum", source, &Values::new()).unwrap_err();
    assert_eq!(e.code, code, "{source}: {e:?}");
    let line = source.lines().nth(e.at.line - 1).unwrap();
    assert_eq!(&line[e.at.column - 1..e.at.end_column - 1], word, "{e:?}");
    e
}

#[test]
fn named_columns_reorder_and_repeat_without_hardware() {
    let source = "module table[P:pos=3,
        const F=[{id=2,w=P},{w=5,id=9}],
        const O=[$index(F.id,9),0,0],
        const G=$gather(F,O),
        const W=$map(G.w,twice),
        const K=$gather(F.id,O)
    ](out answer:uint[$sum(W)]) {
        const fn twice(n:pos)->pos {return 2*n}
        drive answer=$offset(W,2)+$at(K,1)+$index(G.id,9)+$len(G)
    }";
    for p in [3u8, 7, 66] {
        let args = Values::from([("P".into(), p.into())]);
        let d = compile("t.xum", source, &args).unwrap();
        assert_eq!(d.parameters, args);
        assert_eq!(d.signals[0].ty, Type::Uint(10 + 4 * p as usize));
        assert_eq!(d.nodes.len(), 1);
        assert!(matches!(&d.nodes[0].op, Op::Const(n) if n == &(15 + 2*p).into()));
    }
}

#[test]
fn invalid_cells_keys_and_transforms_fail_even_if_unused() {
    for (init, code, token) in [
        ("[{id=3,id=5}]", "E_DUP", "id"),
        ("[{id=3,w=5},{id=9}]", "E_FIELD", "{"),
        ("[{id=3},{typo=2}]", "E_FIELD", "typo"),
        ("[{id=3},{id=x}]", "E_CONST", "x"),
        ("[{id=3},{id=-1}]", "E_CONST", "-1"),
        ("[{id=3},{id=2/0}]", "E_DIV", "/"),
        ("[{id=$at(A.id,0)}]", "E_CONST_CYCLE", "id"),
        ("$gather(A,O)", "E_CONST_CYCLE", "A"),
        ("$map(A.w,f)", "E_CONST_CYCLE", "w"),
        ("$map(R.id,missing)", "E_CONST", "missing"),
        ("$map(R.id,test)", "E_CONST", "test"),
        ("$map(R.id,add)", "E_CALL", "add"),
        ("$at(R,0)", "E_CONST", "R"),
        ("$sum(R.name)", "E_FIELD", "name"),
        ("$index(R.id,11)", "E_RANGE", "11"),
        ("$index(R.id,8)", "E_DUP", "8"),
        ("$index(R.id,x)", "E_CONST", "x"),
        ("$gather(R,O)", "E_RANGE", "2"),
        ("$gather(R,x)", "E_CONST", "x"),
    ] {
        let s = format!(
            "module t(in x:bit) {{
            const R=[{{id=8}},{{id=8}}] const O=[1,2] const A={init}
            const fn add(a:nat,b:nat)->nat {{return a+b}}
            const fn test(n:nat)->bool {{return n==0}}
        }}"
        );
        reject(&s, code, token);
    }
    let s = "module t(in x:bit) {
        const R=[{n=4},{n=9}]
        const M=$map(R.n,half)
        const fn half(n:nat)->nat {return n/2}
    }";
    let e = reject(s, "E_DIV", "/");
    assert!(e.message.contains("R.n[1]"));
    assert_eq!(e.context.unwrap().secondary.unwrap().1.line, 2);
}

#[cfg(feature = "named-data")]
#[test]
fn layout_cycle_follows_columns_across_transforms() {
    let source = "module t(out y:bit) {
        const R=[{width=$packed_width(Word)}]
        const W=$map(R.width,plus)
        const fn plus(n:nat)->nat {return n+1}
        struct Word {payload:uint[$at(W,0)]}
        drive y=0
    }";
    let e = reject(source, "E_CONST_CYCLE", "width");
    assert!(e.message.contains("R -> Word -> W -> R"), "{e:?}");
}

#[test]
fn gathered_cells_and_cached_calls_both_consume_budget() {
    let indices = "0,".repeat(32_767);
    let source = format!(
        "module t(out y:uint[16]) {{
            const R=[{{a=1,b=2}}] const O=[{indices}0]
            const G=$gather(R,O) drive y=$len(G)
        }}"
    );
    let d = compile("t.xum", &source, &Values::new()).unwrap();
    assert!(matches!(&d.nodes[0].op, Op::Const(n) if n == &32_768u32.into()));
    reject(&source.replace(",0]", ",0,0]"), "E_LIMIT", "$gather");

    // The same argument is seen 32,768 times. Reusing an earlier value
    // cannot remove the cost of the nested scalar calls.
    let mut functions = String::from("const fn f0(n:nat)->nat {return n}");
    for i in 1..=6 {
        let child = i - 1;
        functions.push_str(&format!(
            " const fn f{i}(n:nat)->nat {{ return f{child}(n)+f{child}(n) }}"
        ));
    }
    let expensive = source.replace(
        "drive y",
        &format!("const M=$map(G.a,f6) {functions} drive y"),
    );
    let e = compile("t.xum", &expensive, &Values::new()).unwrap_err();
    assert_eq!(e.code, "E_LIMIT");
    assert!(e.message.contains("4194304 steps") && e.message.contains("mapping G.a["));
}

#[cfg(feature = "static-generate")]
#[test]
fn failed_edits_keep_the_last_successful_specializations() {
    use std::collections::BTreeMap;
    use xumi::project::Project;

    let source = include_str!("../experiments/stage131lists/samples.xum");
    let edited = source.replace(
        "{id=12, width=3}, {id=4, width=5}, {id=16, width=2}",
        "{id=16, width=2}, {id=4, width=4}, {id=12, width=4}",
    );
    let bad = edited.replace("id=4,", "id=12,");
    let build = |p: &mut Project, top: &str| {
        let files = BTreeMap::from([
            ("samples.xum".into(), top.into()),
            (
                "extend.xum".into(),
                include_str!("../experiments/stage131lists/extend.xum").into(),
            ),
        ]);
        p.build(&files, "samples.xum", &Values::new())
    };
    let mut live = Project::default();
    let base = build(&mut live, source).unwrap();
    let hot = build(&mut live, &edited).unwrap();
    assert_eq!(hot.rebuilt, ["extend$W$4", "samples"]);
    assert_eq!(hot.reused, ["extend$W$2"]);
    assert_eq!(hot.definitions.len(), 3);
    let paths = hot.netmap(true).unwrap();
    for id in [4, 12] {
        assert_eq!(
            paths["paths"][format!("samples.widen$gen${id}")],
            "extend$W$4"
        );
    }
    assert_eq!(build(&mut live, &bad).unwrap_err().code, "E_DUP");
    let repaired = build(&mut live, &edited).unwrap();
    assert!(repaired.rebuilt.is_empty());
    let fresh = build(&mut Project::default(), &edited).unwrap();
    let undo = build(&mut live, source).unwrap();
    for (a, b) in [(&hot, &fresh), (&repaired, &fresh), (&undo, &base)] {
        assert_eq!(a.netmap(true).unwrap(), b.netmap(true).unwrap());
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                a.rtl(fmt, true, false).unwrap(),
                b.rtl(fmt, true, false).unwrap()
            );
        }
    }
}

//! The old packed pins remain usable, but layout checks now cover every element.
#![cfg(all(feature = "named-data", feature = "static-generate"))]
use std::collections::BTreeMap;
use xumi::{
    compile,
    project::Project,
    sim::{EventInterpreter, Interpreter, Values},
};

fn reject(source: &str, code: &str) {
    let e = compile("bad.xum", source, &Values::new()).unwrap_err();
    assert_eq!(e.code, code, "{source}: {e:?}");
    assert!(e.at.column < e.at.end_column);
}

#[test]
fn records_and_enums_survive_a_static_view_and_an_explicit_reset() {
    let source = "module bank(in clk:clock,in rst:bit,in k:uint[2],in d:Sample,out q:Row,
        out status:States,out last:sint[3],out healthy:bit) {
        enum State { Idle, Active, Done }
        struct Sample { mode:State, delta:sint[3] }
        array Row[2]:Sample
        array States[2]:State
        sync rising(clk) reset high(rst) {
            reg saved:Row=array_of(Row,Sample(mode=State.Active,delta=-1),Sample(delta=1,mode=State.Done))
            next saved=array_set(saved,k,d)
            drive q=saved
            drive status=array_of(States,saved[0].mode,saved[1].mode)
            drive last=saved[1].delta
            drive healthy=enum_valid(saved[0].mode)
        }
    }";
    let d = compile("bank", source, &Values::new()).unwrap();
    let ir = xumi::dump(&d);
    assert_eq!(ir["format"], "xumi-ir-v2");
    let item = &ir["signals"]["q"]["layout"]["element_layout"];
    assert_eq!(item, &ir["signals"]["d"]["layout"]);
    assert_eq!(item["fields"][1]["type"], "sint[3]");
    let mut sim = Interpreter::new(&d).unwrap();
    // Code 3 is physically representable but not a valid State.
    for (rst, k, word, a, b) in [
        (1u32, 1u32, 0u32, 15u32, 17u32),
        (0, 0, 26, 26, 17),
        (0, 3, 1, 26, 17),
        (0, 1, 12, 26, 12),
    ] {
        let seen = sim
            .step(&Values::from([
                ("rst".into(), rst.into()),
                ("k".into(), k.into()),
                ("d".into(), word.into()),
            ]))
            .unwrap()
            .after;
        assert_eq!(seen["q"], (a | (b << 5)).into());
        assert_eq!(seen["status"], ((a >> 3) | ((b >> 3) << 2)).into());
        assert_eq!(seen["last"], (b & 7).into());
        assert_eq!(seen["healthy"], u32::from(a >> 3 < 3).into());
    }
    reject(
        &source.replace("next saved=", "next saved=saved next saved="),
        "E_DUP",
    );
    reject(&source.replace("delta=-1", "delta=-5"), "E_RANGE");
}

#[test]
fn slicing_and_axis_order_do_not_change_lane_bit_order() {
    let d = compile(
        "tile",
        "module tile(in raw:uint[48], out columns:Columns,out line:Line,out block:Block) {
        array Grid[2,3,2]:uint[4]
        array Columns[3,2,2]:uint[4]
        array Line[2]:uint[4]
        array Block[2,2,1]:uint[4]
        let x=Grid(raw)
        drive columns=array_permute(Columns,x,1,2,0)
        drive line=array_slice(Line,x,1,1,0)
        drive block=array_slice(Block,x,0,1,1)
    }",
        &Values::new(),
    )
    .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    let seen = sim
        .step(&Values::from([("raw".into(), 0xba98_7654_3210_u64.into())]))
        .unwrap()
        .after;
    assert_eq!(seen["columns"], 0xb5a4_9382_7160_u64.into());
    assert_eq!(seen["line"], 0x98u32.into());
    assert_eq!(seen["block"], 0xb953u32.into());
    assert!(d.nodes.iter().all(|node| matches!(
        node.op,
        xumi::ir::Op::Slice { .. }
            | xumi::ir::Op::Ref(_)
            | xumi::ir::Op::Binary(xumi::ir::Bin::Cat, ..)
    )));
}

#[test]
fn dynamic_coordinates_do_not_alias_or_wrap_and_outer_update_wins() {
    let d = compile(
        "patch",
        "module patch(in r:uint[65], in c:uint[1], out q:Cube) {
        array Cube[3,2,3]:sint[3]
        let x=array_set(Cube(0),r,1,c,-1)
        drive q=array_set(x,1,1,1,-4)
    }",
        &Values::new(),
    )
    .unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for r in [0u128, 1, 2, 3, 1 << 64] {
        for c in 0..2u32 {
            let mut cells = [0u64; 18];
            if r < 3 {
                cells[6 * r as usize + 3 + c as usize] = 7;
            }
            cells[10] = 4;
            let expected = cells.into_iter().rev().fold(0, |v, n| v << 3 | n);
            let seen = sim
                .step(&Values::from([
                    ("r".into(), r.into()),
                    ("c".into(), c.into()),
                ]))
                .unwrap()
                .after;
            assert_eq!(seen["q"], expected.into());
        }
    }
}

#[test]
fn uncertain_writes_keep_equal_bits_and_unreachable_words_in_state() {
    let d = compile(
        "cold",
        "module cold(in clk:clock,out q:Bank @d,out blocked:Bank @d) {
        array Bank[3]:uint[2]
        domain d=rising(clk) reset none
        sync d {
            reg selector:bit
            reg saved:Bank
            let original=array_of(Bank,1,3,2)
            let zero:bit=0
            let one:bit=1
            next selector=0
            next saved=array_set(original,cat(zero,selector),3)
            drive q=saved
            drive blocked=array_set(original,cat(one,cat(zero,selector)),0)
        }
    }",
        &Values::new(),
    )
    .unwrap();
    let mut sim = EventInterpreter::new(&d).unwrap();
    for (clk, value, known) in [(0u32, 0u32, 0u32), (1, 45, 61), (0, 45, 61), (1, 47, 63)] {
        let seen = sim
            .event_bits(&Values::from([("clk".into(), clk.into())]))
            .unwrap();
        assert_eq!(seen["q"].known, known.into());
        assert_eq!(seen["q"].value, value.into());
        assert_eq!(seen["blocked"].known, 63u32.into());
        assert_eq!(seen["blocked"].value, 45u32.into());
    }
}

#[test]
fn generic_elements_are_opaque_and_nested_layout_edits_invalidate_bindings() {
    let root = "module root(in d:Item,out q:Bank){
        struct Item {tag:bit,data:bit}
        array Bank[2]:Item
        inst u=store[T=Item](d=d)
        drive q=u.q
    }";
    let leaf = "module store[T:type](in d:T,out q:Bank) where $packed_width(T) <= 2 {
        array Bank[2]:T
        let x=array_of(Bank,T.zero,d)
        drive q=array_set(x,0,x[1])
    }";
    let files = |a: &str, b: &str| {
        BTreeMap::from([
            ("root".into(), a.to_owned()),
            ("store".into(), b.to_owned()),
        ])
    };
    let mut p = Project::default();
    let build = |p: &mut Project, a: &str, b: &str| p.build(&files(a, b), "root", &Values::new());
    let first = build(&mut p, root, leaf).unwrap();
    for (bad, code) in [
        (
            leaf.replace("drive q=", "let leak=x[1].tag drive q="),
            "E_FIELD",
        ),
        (leaf.replace("T.zero,d", "T.zero,0"), "E_TYPE"),
        (leaf.replace("<= 2", "<= 1"), "E_CONSTRAINT"),
        (
            leaf.replace(
                "array Bank[2]:T",
                "struct Item {data:bit,tag:bit} array Bank[2]:Item",
            )
            .replace("array_of(Bank,T.zero,d)", "Bank(0)"),
            "E_TYPE",
        ),
    ] {
        assert_eq!(build(&mut p, root, &bad).unwrap_err().code, code);
        assert_eq!(build(&mut p, root, leaf).unwrap().dump(), first.dump());
    }
    let swapped = root.replace("tag:bit,data:bit", "data:bit,tag:bit");
    let hot = build(&mut p, &swapped, leaf).unwrap();
    let cold = build(&mut Project::default(), &swapped, leaf).unwrap();
    assert_ne!(
        hot.root().design.instances[0].definition,
        first.root().design.instances[0].definition
    );
    for format in ["sv", "v", "rtlil", "gates"] {
        assert_eq!(
            hot.rtl(format, true, false).unwrap(),
            cold.rtl(format, true, false).unwrap()
        );
    }
}

#[test]
fn wrong_element_shapes_static_ranges_and_expansion_overflow_fail_before_lowering() {
    for (expr, code) in [
        ("array_of(V,1,2,3)", "E_TYPE"),
        ("array_of(V,1,2,3,4)", "E_RANGE"),
        ("array_set(v,1,k)", "E_TYPE"),
        ("array_set(v,1,2,k)", "E_RANGE"),
        ("array_set(v,as_sint(k),1,k)", "E_TYPE"),
        ("array_set(v,0,k,as_sint(k))", "E_TYPE"),
        ("array_slice(V,v,0,1)", "E_RANGE"),
        ("array_slice(V,v,-1,0)", "E_RANGE"),
        ("array_slice(V,v,k,0)", "E_CONST"),
        ("array_permute(V,v,0,0)", "E_DUP"),
        ("array_permute(V,v,2,1)", "E_RANGE"),
        ("array_permute(R,v,0,1)", "E_TYPE"),
        ("array_slice(R,v,0,0)", "E_TYPE"),
    ] {
        reject(&format!("module t(in v:V,in k:uint[2]){{array V[2,2]:uint[2] array R[2,2]:sint[2] let x={expr}}}"),code);
    }
    reject(
        "module t(in v:V,in k:uint[17]){array V[65537]:bit let x=array_set(v,k,0)}",
        "E_LIMIT",
    );
    reject(
        "module t(in v:V){const N=$packed_width(V) array V[1]:V}",
        "E_TYPE",
    );
}

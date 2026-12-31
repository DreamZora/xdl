//! Array layouts preserve shape and signedness until an explicit pack.
#![cfg(all(feature = "named-data", feature = "static-generate"))]
use std::collections::BTreeMap;
use xumi::{compile, project::Project, sim::Interpreter, sim::Values};

fn reject(text: &str, code: &str) -> xumi::Error {
    let e = compile("view.xum", text, &Values::new()).unwrap_err();
    assert_eq!(e.code, code, "{e:?}");
    e
}

#[test]
fn signed_matrix_checks_rows_and_columns_before_flattening() {
    let design = compile("read.xum", "module read_grid[R:pos=2,C:pos=3](in raw:uint[$packed_width(Grid)],
      in r:uint[2],in c:uint[3],out cell:sint[3],out neg:bit,out ok:bit,out last:sint[3],out copy:uint[18]){
      array Grid[R,C]:sint[3]
      let view=Grid(raw)
      let v=view[r][c]
      drive cell=v drive neg=v < 0 drive ok=in_bounds(view,r,c)
      drive last=view[R-1][C-1] drive copy=pack(view)
    }", &Values::new()).unwrap();
    let ir = xumi::dump(&design);
    assert_eq!(
        ir["signals"]["view"]["layout"],
        serde_json::json!({"name":"Grid","width":18,"shape":[2,3],"element":"sint[3]"})
    );
    let mut sim = Interpreter::new(&design).unwrap();
    let raw = 0o745310_u32;
    for r in 0..4_u32 {
        for c in 0..8_u32 {
            let input = Values::from([
                ("raw".into(), raw.into()),
                ("r".into(), r.into()),
                ("c".into(), c.into()),
            ]);
            let outputs = sim.step(&input).unwrap().after;
            let valid = r < 2 && c < 3;
            let word = if valid {
                raw >> ((r * 3 + c) * 3) & 7
            } else {
                0
            };
            assert_eq!(outputs["cell"], word.into());
            assert_eq!(outputs["neg"], (word >> 2).into());
            assert_eq!(outputs["ok"], u8::from(valid).into());
            assert_eq!(outputs["last"], 7u32.into());
            assert_eq!(outputs["copy"], raw.into());
        }
    }
}

#[test]
fn same_width_wrong_shape_is_rejected_at_the_instance_even_on_a_hot_build() {
    let parent = "module pair(in v:Grid,out q:Grid){
        array Grid[2,3]:uint[2]
        inst x=leaf(a=v)
        drive q=x.b
    }";
    let child = "module leaf(in a:Grid,out b:Grid){array Grid[2,3]:uint[2] drive b=a}";
    let mut sources =
        BTreeMap::from([("top".into(), parent.into()), ("leaf".into(), child.into())]);
    let mut p = Project::default();
    let base = p.build(&sources, "top", &Values::new()).unwrap().dump();
    for change in [
        child.replace("2,3", "3,2"),
        child.replace("2,3", "6"),
        child.replace("uint", "sint"),
        child.replace("2,3", "3,4").replace("uint[2]", "bit"),
    ] {
        sources.insert("leaf".into(), change);
        let e = p.build(&sources, "top", &Values::new()).unwrap_err();
        assert_eq!(e.code, "E_TYPE", "{e:?}");
        assert_eq!(e.at.line, 3);
        assert!(e.message.contains("Grid"));
        sources.insert("leaf".into(), child.into());
        assert_eq!(
            p.build(&sources, "top", &Values::new()).unwrap().dump(),
            base
        );
    }
}

#[test]
fn shape_range_layout_cycle_and_coordinate_type_errors_are_local() {
    let text = "module t(in x:V,in i:uint[2],out q:bit){array V[3]:bit drive q=x[i]}";
    for (bad, code) in [
        ("x[-1]", "E_RANGE"),
        ("x[3]", "E_RANGE"),
        ("x[i][1]", "E_TYPE"),
        ("x[as_sint(i)]", "E_TYPE"),
        ("x[x]", "E_TYPE"),
        ("in_bounds(i,i)", "E_TYPE"),
        ("x", "E_TYPE"),
    ] {
        let e = reject(&text.replace("x[i]", bad), code);
        assert!(e.at.column > 59, "{bad}: {e:?}");
    }
    reject(&text.replace("V[3]", "V[0]"), "E_RANGE");
    reject(&text.replace("V[3]", "V[1025,1024]"), "E_LIMIT");
    reject(
        &text.replace("V[3]", "V[$packed_width(V)]"),
        "E_CONST_CYCLE",
    );
    reject(
        &text.replace("V[3]", "V[1,1,1,1,1,1,1,1,1,1,1,1,1,1,1,1,1]"),
        "E_LIMIT",
    );
    reject(&text.replace("x[i]", "in_bounds(V(i),i)"), "E_TYPE");
}

#[test]
fn array_in_record_reset_and_partial_index_widths() {
    let text = "module t(in clk:clock,in rst:bit,in i:uint[1],in j:uint[1],out q:bit,out ok:bit){
      array Flags[1,4]:bit
      struct Header {flags:Flags}
      sync rising(clk) reset high(rst){
        reg h:Header=Header(flags=Flags(13))
        let flags=h.flags
        next h=h
        drive q=flags[i][j] drive ok=in_bounds(flags,i,j)
      }
    }";
    let d = compile("t.xum", text, &Values::new()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for (i, j) in [(0u8, 0u8), (0, 1), (1, 0), (1, 1)] {
        let row = Values::from([
            ("i".into(), i.into()),
            ("j".into(), j.into()),
            ("rst".into(), 1u8.into()),
        ]);
        let out = sim.step(&row).unwrap().after;
        assert_eq!(out["q"], u8::from(i == 0 && j == 0).into());
        assert_eq!(out["ok"], u8::from(i == 0).into());
    }
}

#[cfg(feature = "pure-functions")]
#[test]
fn scalar_and_generated_names_and_local_callables_stay_legal() {
    let text = "module t(in array:bit,out y:bit){
        fn in_bounds(x:bit)->bit {return !x}
        for i in 1 {let lanes[i]=in_bounds(array)}
        drive y=lanes[0]
    }";
    compile("t", text, &Values::new()).unwrap();
}

#[test]
fn direct_fields_do_not_alias_generated_names() {
    let source = "module pick(in v:Label,out q:bit){
        array Flags[4]:bit
        struct Label { flags:Flags }
        drive q=v.flags[3]
    }";
    let d = compile("pick", source, &Values::new()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for word in 0..16u8 {
        let out = sim
            .step(&Values::from([("v".into(), word.into())]))
            .unwrap()
            .after;
        assert_eq!(out["q"], (word >> 3).into());
    }
    reject(
        "module pick(in v:Flags,out q:bit){
        array Flags[2]:bit
        for i in 2 { let v[i]:bit=1 }
        drive q=v[0]
    }",
        "E_DUP",
    );
}

#[test]
fn constant_and_variable_axes_can_alternate_with_large_unsigned_indices() {
    let source = "module t(in x:Cube,in y:uint[65],out q:sint[4],out ok:bit) {
        array Cube[2,3,2]:sint[4]
        drive q=x[1][y][0]
        drive ok=in_bounds(x,1,y,0)
    }";
    let d = compile("cube", source, &Values::new()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    #[cfg(feature = "llvm-orc")]
    let build = Project::default()
        .build(
            &BTreeMap::from([("cube".into(), source.into())]),
            "cube",
            &Values::new(),
        )
        .unwrap();
    #[cfg(feature = "llvm-orc")]
    let compiled = build.simulation_plan().unwrap();
    #[cfg(feature = "llvm-orc")]
    let mut jit = compiled.orc().unwrap();
    for (y, q, ok) in [
        (0u128, 9u8, 1u8),
        (1, 5, 1),
        (2, 0, 1),
        (3, 0, 0),
        (1 << 64, 0, 0),
    ] {
        let inputs = Values::from([
            ("x".into(), 0xA0B5C9FFFFFF_u64.into()),
            ("y".into(), y.into()),
        ]);
        let expected = Values::from([("q".into(), q.into()), ("ok".into(), ok.into())]);
        assert_eq!(sim.step(&inputs).unwrap().after, expected);
        #[cfg(feature = "llvm-orc")]
        assert_eq!(jit.step(&inputs).unwrap().after, expected);
    }
}

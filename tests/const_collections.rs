//! Collection transforms operate on finite compile-time numbers, not hardware arrays.
use xumi::{
    compile,
    ir::{Op, Type},
    sim::Values,
};

fn reject(source: &str, code: &str, token: &str) -> xumi::Error {
    let err = compile("t.xum", source, &Values::new()).unwrap_err();
    assert_eq!(err.code, code, "{source}: {err:?}");
    let line = source.lines().nth(err.at.line - 1).unwrap();
    assert_eq!(
        &line[err.at.column - 1..err.at.end_column - 1],
        token,
        "{err:?}"
    );
    err
}

#[test]
fn stable_rows_preserve_fields_across_concatenation_and_masking() {
    let source = "module t[W:pos=2,
        const A=[{id=0,w=4,on=0},{id=7,w=W,on=1}],
        const B=[{w=5,on=1,id=8},{id=0,w=1,on=0}],
        const TABLE=$concat(A,B),
        const I=$index(TABLE.id,7),
        const P=$sum(TABLE.w),
        const LIVE=$filter(TABLE,TABLE.on),
        const INDICES=$range(0,$len(TABLE)),
        const ORDER=$filter(INDICES,TABLE.on),
        const IDS=$gather(TABLE.id,ORDER),
        const WIDTHS=$concat(LIVE.w,A.w)
    ](out q:uint[$sum(WIDTHS)]) {
        drive q=$index(LIVE.id,7)+I+P+$at(LIVE.w,0)+$at(IDS,1)+$at(ORDER,1)+$at(WIDTHS,2)
    }";
    for w in [2u32, 11, 65] {
        let params = Values::from([("W".into(), w.into())]);
        let d = compile("t", source, &params).unwrap();
        assert_eq!(d.signals[0].ty, Type::Uint((9 + 2 * w) as usize));
        assert_eq!(d.nodes.len(), 1);
        assert!(matches!(&d.nodes[0].op, Op::Const(n) if n==&(25 + 2*w).into()));
    }
    // $range endpoints are arbitrary precision; only the result length is bounded by 65536.
    let d = compile(
        "t",
        "module t(out n:uint[65]) {
        const BASE=18446744073709551616
        const R=$range(BASE,BASE+2)
        drive n=$at(R,1)
    }",
        &Values::new(),
    )
    .unwrap();
    assert!(matches!(&d.nodes[0].op, Op::Const(n) if n==&((1u128<<64)+1).into()));
}

#[test]
fn bad_transforms_blame_the_first_wrong_bound_field_or_mask_cell() {
    for (init, code, token) in [
        ("$range(0,0)", "E_RANGE", "0"),
        ("$range(3,1)", "E_RANGE", "1"),
        ("$range(-1,2)", "E_CONST", "-1"),
        ("$range(0,x)", "E_CONST", "x"),
        ("$range(0,65537)", "E_LIMIT", "$range"),
        ("$range(0,18446744073709551616)", "E_LIMIT", "$range"),
        ("$concat(R,B)", "E_FIELD", "B"),
        ("$concat(R,M)", "E_CONST", "M"),
        ("$concat(R.id,missing)", "E_NAME", "missing"),
        ("$concat(M,S)", "E_CONST_CYCLE", "S"),
        ("$filter(R,S.id)", "E_CONST_CYCLE", "id"),
        ("$filter(R,B.id)", "E_RANGE", "id"),
        ("$filter(R,Z)", "E_RANGE", "Z"),
        ("$filter(R,M)", "E_RANGE", "7"),
        ("$filter(R,x)", "E_CONST", "x"),
        ("$filter(R,B)", "E_CONST", "B"),
        ("$len($range(0,2))", "E_CALL", "$range"),
    ] {
        let s = format!(
            "module t(in x:bit) {{
            const R=[{{id=0}},{{id=1}}]
            const B=[{{id=9,w=8}}]
            const M=[1,7] const Z=[0,0]
            const S={init}
        }}"
        );
        reject(&s, code, token);
    }
    let source = "module t(in x:bit){
        const A=[{w=1,on=0},{w=44,on=1}]
        const B=[{on=1,w=44}]
        const C=$concat(A,B)
        const F=$filter(C,C.on)
        const N=$index(F.w,44)
    }";
    let e = reject(source, "E_DUP", "44");
    assert_eq!(e.at.line, 3);
    assert_eq!(e.context.unwrap().secondary.unwrap().1.line, 2);
}

#[test]
fn cell_limits_apply_before_copying_or_materializing_values() {
    let source = "module t(out n:uint[17]){
        const A=$range(0,32768)
        const B=$concat(A,A)
        const C=$range(0,65536)
        drive n=$at(C,65535)+$len(B)-65535
    }";
    let d = compile("t", source, &Values::new()).unwrap();
    assert!(matches!(&d.nodes[0].op,Op::Const(n) if n==&65_536u32.into()));
    reject(&source.replace("32768", "32769"), "E_LIMIT", "$concat");
    let source = "module t(in x:bit){
        const R=[{a=3,b=4}]
        const N=$range(0,16385)
        const O=$map(N,zero)
        const G=$gather(R,O)
        const F=$concat(G,G)
        const fn zero(n:nat)->nat{return 0}
    }";
    reject(source, "E_LIMIT", "$concat");
}

#[cfg(feature = "named-data")]
#[test]
fn layout_dependencies_reach_the_second_column_argument() {
    let s = "module t(in x:bit) {
        const R=[{k=$packed_width(Item)}]
        const A=[1]
        const M=$concat(A,R.k)
        const V=$filter(M,M)
        struct Item {word:uint[$len(V)]}
    }";
    let err = reject(s, "E_CONST_CYCLE", "k");
    assert!(err.message.contains("R -> Item -> V -> M -> R"));
}

#[cfg(feature = "static-generate")]
#[test]
fn stale_active_lanes_cannot_survive_an_edit_or_failed_build() {
    use std::collections::BTreeMap;
    use xumi::project::Project;
    let template = "module t(in data:uint[4],out q:uint[2]) {
        const A=$range(2,4)
        const B=$range(0,2)
        const ROUTES=$concat(A,B)
        const ENABLED=[1,0,1,0]
        const R=$filter(ROUTES,ENABLED)
        for i in $len(R) {
            inst pick[$at(R,i)]=lane(d=bit_at(data,$at(R,i)))
            if i==0 {let word[i]=pick[$at(R,i)].y}
            else {let word[i]=cat(pick[$at(R,i)].y,word[i-1])}
        }
        drive q=word[$len(R)-1]
    }";
    let mut live = Project::default();
    for (mask, ids) in [
        ("1,0,1,0", [2, 0]),
        ("0,1,1,0", [3, 0]),
        ("0,2,1,0", [3, 0]),
        ("0,1,1,0", [3, 0]),
        ("1,0,1,0", [2, 0]),
    ] {
        let files = BTreeMap::from([
            ("t.xum".into(), template.replace("1,0,1,0", mask)),
            (
                "lane.xum".into(),
                "module lane(in d:bit,out y:bit){drive y=d}".into(),
            ),
        ]);
        let build = |p: &mut Project| p.build(&files, "t.xum", &Values::new());
        let hot = build(&mut live);
        let cold = build(&mut Project::default());
        if mask.contains('2') {
            let e = hot.unwrap_err();
            assert_eq!(e.code, "E_RANGE");
            assert_eq!(e.at, cold.unwrap_err().at);
            continue;
        }
        let (hot, cold) = (hot.unwrap(), cold.unwrap());
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                hot.rtl(fmt, true, false).unwrap(),
                cold.rtl(fmt, true, false).unwrap()
            );
        }
        let map = hot.netmap(true).unwrap();
        assert_eq!(map, cold.netmap(true).unwrap());
        for id in ids {
            assert_eq!(map["paths"][format!("t.pick$gen${id}")], "lane");
        }
        let plan = hot.simulation_plan().unwrap();
        let mut sim = plan.interpreter().unwrap();
        for data in 0u32..16 {
            let value = sim
                .step(&Values::from([("data".into(), data.into())]))
                .unwrap()
                .after;
            let want = ((data >> ids[0]) & 1) | (((data >> ids[1]) & 1) << 1);
            assert_eq!(value["q"], want.into());
        }
    }
}

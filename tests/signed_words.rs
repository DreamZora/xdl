//! Signedness is a source type; external samples remain unsigned bit patterns.
use xumi::{
    compile, dump,
    ir::Design,
    sim::{Interpreter, Values},
};

fn design(source: &str) -> Design {
    compile("signed.xum", source, &Default::default()).unwrap()
}

fn reject(source: &str, code: &str) {
    let error = compile("signed.xum", source, &Default::default()).unwrap_err();
    assert_eq!(error.code, code, "{source}: {error:?}");
    assert!(error.at.column < error.at.end_column);
}

#[test]
fn signed_order_and_carry_across_the_sign_boundary() {
    for width in 1..=5 {
        let d = design(&format!(
            "module Compare(in a:sint[{width}],in b:sint[{width}],
          out gt:bit,out lt:bit,out ge:bit,out le:bit,
          out positive:bit,out rev:bit,out nonneg:bit,out zero_ge:bit,
          out full:sint[{width}+1],out diff:sint[{width}]) {{
            drive gt=a>b drive lt=a<b drive ge=a>=b drive le=a<=b
            drive positive=a>0 drive rev=0<a drive nonneg=a>=0 drive zero_ge=0>=a
            drive full=a+&b drive diff=a-%b
        }}"
        ));
        let mut sim = Interpreter::new(&d).unwrap();
        let n: i32 = 1 << width;
        for a in -n / 2..n / 2 {
            for b in -n / 2..n / 2 {
                let bits = |x: i32| (x.rem_euclid(n) as u32).into();
                let inputs = Values::from([("a".into(), bits(a)), ("b".into(), bits(b))]);
                let expected = Values::from([
                    ("gt".into(), (a > b).into()),
                    ("lt".into(), (a < b).into()),
                    ("ge".into(), (a >= b).into()),
                    ("le".into(), (a <= b).into()),
                    ("positive".into(), (a > 0).into()),
                    ("rev".into(), (a > 0).into()),
                    ("nonneg".into(), (a >= 0).into()),
                    ("zero_ge".into(), (a <= 0).into()),
                    ("full".into(), ((a + b).rem_euclid(n * 2) as u32).into()),
                    ("diff".into(), bits(a - b)),
                ]);
                assert_eq!(
                    sim.step(&inputs).unwrap().after,
                    expected,
                    "{width}: {a}, {b}"
                );
            }
        }
    }
}

#[test]
fn signed_literal_bounds_and_compile_time_naturals_are_distinct() {
    let source = "module T(out q:sint[3]) { drive q=-4 }";
    let d = design(source);
    assert_eq!(dump(&d)["format"], "xumi-ir-v2");
    assert_eq!(dump(&d)["nodes"][0]["value"], 4);
    for (mutation, code) in [
        ("4", "E_RANGE"),
        ("-5", "E_RANGE"),
        ("-n", "E_SYNTAX"),
        ("-1 + 1", "E_CONST"),
        ("as_sint(1)", "E_TYPE"),
    ] {
        reject(&source.replace("-4", mutation), code);
    }
    reject(&source.replace("sint", "uint"), "E_TYPE");
    reject(&source.replace("[3]", "[-3]"), "E_CONST");
    reject(&source.replace("[3]", "[1048577]"), "E_LIMIT");
    let s = "module T(out q:uint[4]){
        const fn width(w:pos) -> pos { return $packed_width(sint[w]) }
        drive q=width(4)
    }";
    assert_eq!(dump(&design(s))["nodes"][0]["value"], 4);
    reject(&s.replace("width(4)", "width(1048577)"), "E_LIMIT");
    reject(&s.replace("width(4)", "width(-1)"), "E_CONST");
}

#[test]
fn equal_width_never_implies_implicit_conversion() {
    let s = "module T(in a:sint[4], in b:uint[4], out q:bit){ drive q=a<as_sint(b) }";
    design(s);
    for expr in [
        "a<b",
        "a==b",
        "a==(a+%b)",
        "as_uint(a)==a",
        "a==as_sint(a)",
        "a==slice(a,3,0)",
    ] {
        reject(&s.replace("a<as_sint(b)", expr), "E_TYPE");
    }
}

#[cfg(feature = "full-product")]
#[test]
fn signed_product_and_legacy_product_differ_only_in_interpretation() {
    let s = "module P(in a:uint[3],in b:uint[2],out old:bit,out new:bit,out bits_out:uint[5]) {
        let p=smul(as_sint(a),as_sint(b))
        drive old=smul(a,b)>0 drive new=p>0 drive bits_out=as_uint(p)
    }";
    let d = design(s);
    let mut sim = Interpreter::new(&d).unwrap();
    let inputs = Values::from([("a".into(), 7u8.into()), ("b".into(), 1u8.into())]);
    let expected = Values::from([
        ("old".into(), 1u8.into()),
        ("new".into(), 0u8.into()),
        ("bits_out".into(), 31u8.into()),
    ]);
    assert_eq!(sim.step(&inputs).unwrap().after, expected);
    reject(&s.replace("as_sint(a)", "a"), "E_TYPE");
    reject(&s.replace("smul(", "umul("), "E_TYPE");
}

#[cfg(feature = "native")]
#[test]
fn named_types_and_cast_names_do_not_break_legacy_modules() {
    let s = "module Names(in data:uint[3],out result:uint[3]){
        struct sint { field:uint[3] }
        fn as_sint(x:uint[3]) -> uint[3] { return x +% 1 }
        let point:sint=sint(field=as_sint(data))
        drive result=point.field
    }";
    let d = design(s);
    assert_eq!(dump(&d)["format"], "xumi-ir-v1");
    let mut sim = Interpreter::new(&d).unwrap();
    assert_eq!(
        sim.step(&Values::from([("data".into(), 6u8.into())]))
            .unwrap()
            .after["result"],
        7u8.into()
    );
    reject(&s.replace("data:uint", "data:sint"), "E_NAME");
    reject(
        "module T(in a:sint[3],out y:sint[3]){
        const fn as_uint(x:nat) -> nat {return x}
        drive y=a
    }",
        "E_NAME",
    );
    let named_field = "module T(sink a:Link,out y:uint[3]){
        struct sint{field:uint[3]}
        interface Link{out field:sint}
        drive y=a.field
    }";
    reject(named_field, "E_TYPE");
    design(&named_field.replace("y=a.field", "y=a.field.field"));
}

#[cfg(feature = "native")]
#[test]
fn layout_queries_and_signed_fields_retain_identity_across_reset() {
    let d = design(
        "module T(in clk:clock,in rst:bit,in a:sint[$packed_width(Box)],
                   out y:sint[3],out raw:uint[3]){
        struct Box { delta:sint[$packed_width(Base)] }
        struct Base { flag:bit, word:uint[2] }
        sync rising(clk) reset high(rst) {
            reg sample:Box=Box(delta=-4)
            next sample=Box(delta=a)
            drive y=sample.delta drive raw=pack(sample)
        }
    }",
    );
    let mut sim = Interpreter::new(&d).unwrap();
    for (rst, want) in [(1u8, 4u8), (0, 7)] {
        let row = Values::from([("rst".into(), rst.into()), ("a".into(), 7u8.into())]);
        assert_eq!(
            sim.step(&row).unwrap().after,
            Values::from([("y".into(), want.into()), ("raw".into(), want.into())])
        );
    }
}

#![cfg(feature = "named-data")]
use xumi::{
    compile,
    sim::{Interpreter, Values},
};

#[test]
fn zero_is_a_value_not_a_variant_alias() {
    let source = "module readback(in clk:clock,in rst:bit,in raw:uint[4],out bits_out:uint[4],out legal:bit,out label:bit){
        enum Mode { idle, zero, read }
        struct Body { kind:Mode, flag:bit }
        struct Item { body:Body, zero:bit }
        sync rising(clk) reset high(rst) {
            reg saved:Item=Item.zero
            reg mode:Mode=Mode.zero
            next saved=unpack(Item,raw)
            next mode=Mode.zero
            drive bits_out=pack(saved)
            drive legal=enum_valid(saved.body.kind)
            drive label=(mode == saved.body.kind) & saved.zero
        }
    }";
    let d = compile("readback.xum", source, &Values::new()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for (rst, raw) in [(1u32, 15u32)]
        .into_iter()
        .chain((0..16).map(|v| (0, v)))
        .chain([(1, 7)])
    {
        let out = sim
            .step(&Values::from([
                ("rst".into(), rst.into()),
                ("raw".into(), raw.into()),
            ]))
            .unwrap()
            .after;
        let bits = if rst == 1 { 0 } else { raw };
        assert_eq!(out["bits_out"], bits.into());
        assert_eq!(out["legal"], u32::from(bits < 12).into());
        assert_eq!(
            out["label"],
            u32::from(bits / 4 == 1 && bits & 1 != 0).into()
        );
    }
}

#[test]
fn reinterpreting_a_record_requires_an_exact_unsigned_word() {
    let source = "module wire(in raw:uint[1], in valid:bit, in other:Other, out q:Item){
        struct Item { x:bit }
        struct Other { x:bit }
        enum Op { idle, active }
        drive q=unpack(Item,raw)
    }";
    compile("wire.xum", source, &Values::new()).unwrap();
    for (call, code) in [
        ("unpack(Item,0)", "E_TYPE"),
        ("unpack(Item,valid)", "E_TYPE"),
        ("unpack(Item,as_sint(raw))", "E_TYPE"),
        ("unpack(Item,other)", "E_TYPE"),
        ("unpack(Item,cat(valid,valid))", "E_TYPE"),
        ("unpack(Other,raw)", "E_TYPE"),
        ("Item.idle", "E_FIELD"),
        ("Other.zero", "E_TYPE"),
        ("unpack(Op,raw)", "E_TYPE"),
        ("unpack(raw,raw)", "E_TYPE"),
        ("unpack(Item)", "E_CALL"),
    ] {
        let bad = source.replace("unpack(Item,raw)", call);
        let e = compile("wire.xum", &bad, &Values::new()).unwrap_err();
        assert_eq!((e.code, e.at.line), (code, 5), "{call}: {e:?}");
    }
}

#[cfg(feature = "static-generate")]
#[test]
fn array_zero_retains_shape_across_reset_and_selection() {
    let source = "module delay(in clk:clock,in rst:bit,in clear:bit,in raw:uint[4],out q:Rows){
        array Rows[2,2]:bit
        array Flat[4]:bit
        sync rising(clk) reset high(rst) {
            reg samples:Rows=Rows.zero
            next samples=clear ? Rows.zero : Rows(raw)
            drive q=samples
        }
    }";
    let d = compile("delay.xum", source, &Values::new()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    for (rst, clear, want) in [(1u32, 0u32, 0u32), (0, 0, 11), (0, 1, 0)] {
        let pins = Values::from([
            ("raw".into(), 11u32.into()),
            ("rst".into(), rst.into()),
            ("clear".into(), clear.into()),
        ]);
        assert_eq!(sim.step(&pins).unwrap().after["q"], want.into());
    }
    for edit in ["=Rows.zero", "? Rows.zero"] {
        let bad = source.replace(edit, &edit.replace("Rows", "Flat"));
        let e = compile("delay.xum", &bad, &Values::new()).unwrap_err();
        assert_eq!(e.code, "E_TYPE", "{e:?}");
    }
}

#[cfg(feature = "static-generate")]
#[test]
fn concrete_wrappers_do_not_make_opaque_payloads_reconstructible() {
    use std::collections::BTreeMap;
    use xumi::project::Project;
    let top = "module top(in x:uint[2],out q:uint[2]){
        struct Tag { flag:bit }
        inst u=relay[T=Tag](x=x)
        drive q=u.q
    }";
    let child = "module relay[T:type](in x:uint[2],out q:uint[2]){
        array Row[2]:T
        struct Wrap { data:Row }
        let a=Wrap.zero
        drive q=pack(a.data)
    }";
    let files =
        |leaf: &str| BTreeMap::from([("top".into(), top.into()), ("relay".into(), leaf.into())]);
    let mut project = Project::default();
    let base = project
        .build(&files(child), "top", &Values::new())
        .unwrap()
        .dump();
    let bad = child.replace("Wrap.zero", "unpack(Wrap,x)");
    let e = project
        .build(&files(&bad), "top", &Values::new())
        .unwrap_err();
    assert_eq!(e.code, "E_TYPE");
    assert!(e.message.contains("concrete record"), "{e:?}");
    assert_eq!(e.context.unwrap().instance.as_deref(), Some("top.u"));
    assert_eq!(
        base,
        project
            .build(&files(child), "top", &Values::new())
            .unwrap()
            .dump()
    );
}

#[cfg(feature = "pure-functions")]
#[test]
fn preexisting_unpack_functions_keep_resolution_priority() {
    let old = "module m(in a:bit,in b:bit,out q:bit){
        fn unpack(left:bit,right:bit) -> bit { return left & right }
        drive q=unpack(a,b)
    }";
    compile("m.xum", old, &Values::new()).unwrap();
}

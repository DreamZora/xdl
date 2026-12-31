//! Public configuration changes elaboration; a bool never becomes a wire
//! or an integer, including on a direct replay of a previous snapshot.
use serde_json::json;
use std::collections::BTreeMap;
use xumi::{compile_configured, Parameter, Parameters};

fn reject(source: &str, args: Parameters, code: &str) {
    let error = compile_configured("unit.xum", source, &args, &[]).unwrap_err();
    assert_eq!(error.code, code, "{source}: {error:?}");
    assert!(error.at.column > 0 && error.at.end_column > error.at.column);
}

#[test]
fn defaults_are_checked_even_when_overridden() {
    let text = "module T[N:nat=0,B:bool=N==0](out q:bit)
        @verified(N == 0, B == true) {
        const fn value(flag:bool)->nat {return flag != false ? 1 : 0}
        drive q=value(B)
    }";
    for flag in [false, true] {
        let args = Parameters::from([("B".into(), Parameter::Bool(flag))]);
        let unit = compile_configured("unit", text, &args, &[]).unwrap();
        assert_eq!(unit.notices.is_empty(), flag);
        if !flag {
            assert_eq!(json!(&unit.notices[0])["parameters"]["B"], false);
        }
        assert_eq!(unit.timing_json()["parameters"], json!({"N":0,"B":flag}));
        assert_eq!(
            xumi::dump(&unit.design)["nodes"][0]["value"],
            u8::from(flag)
        );
        reject(&text.replace("bool=N==0", "bool=1"), args, "E_CONST");
    }
    reject(text, [("B".into(), 1u32.into())].into(), "E_PARAM");
    reject(
        text,
        [("N".into(), Parameter::Bool(false))].into(),
        "E_PARAM",
    );
    for (from, to, code) in [
        ("N:nat", "N:pos", "E_PARAM"),
        ("N:nat=0", "N:nat=-1", "E_CONST"),
        ("q:bit", "q:uint[N]", "E_RANGE"),
        ("q:bit", "q:uint[B]", "E_CONST"),
        ("drive q=value(B)", "drive q=B", "E_TYPE"),
        ("drive q=value(B)", "drive q=value(N)", "E_CONST"),
        ("B == true", "B == 1", "E_VERIFIED"),
        ("B == true", "B >= false", "E_VERIFIED"),
        ("N == 0", "N == false", "E_VERIFIED"),
        ("@verified", "where B == false @verified", "E_CONSTRAINT"),
        ("@verified", "where B == 1 @verified", "E_CONSTRAINT"),
    ] {
        reject(&text.replace(from, to), Parameters::new(), code);
    }
}

#[test]
fn literal_spellings_do_not_reserve_existing_names() {
    let source = "module T[true:pos=2, false:pos=true + 1](out q:uint[4]){
        const fn keep(true:nat)->nat {return true}
        drive q=keep(false)
    }";
    let design = xumi::compile("unit", source, &BTreeMap::new()).unwrap();
    assert_eq!(xumi::dump(&design)["nodes"][0]["value"], 3);
    xumi::compile(
        "unit",
        "module T(in true:bit, out false:bit){drive false=true}",
        &BTreeMap::new(),
    )
    .unwrap();
}

#[cfg(feature = "static-generate")]
#[test]
fn child_arguments_and_replay_distinguish_false_from_zero() {
    let source = "module top[N:nat=0, F:bool=false](in d:uint[8],out a:uint[8],out b:uint[8]) {
        const fn flip(f:bool)->bool {return !f}
        inst left=count[N=N,INVERT=F](d=d)
        inst right=count[N=N,INVERT=flip(F)](d=d)
        drive a=left.q drive b=right.q
    }";
    let mut files = BTreeMap::from([
        ("t".into(), source.into()),
        (
            "c".into(),
            include_str!("../experiments/stage158params/count.xum").into(),
        ),
    ]);
    let mut project = xumi::project::Project::default();
    let mut args = Parameters::from([
        ("F".into(), Parameter::Bool(false)),
        ("N".into(), 0u32.into()),
    ]);
    let empty = BTreeMap::new();
    for flag in [false, true, false] {
        args.insert("F".into(), Parameter::Bool(flag));
        let build = project
            .build_configured_ref(&files, "t", &args, &[], &empty, &empty)
            .unwrap();
        let map = build.netmap(true).unwrap();
        let symbols = &map["paths"];
        for (instance, value) in [("left", flag), ("right", !flag)] {
            let symbol = symbols[format!("top.{instance}")].as_str().unwrap();
            assert_eq!(symbol, format!("count$N$0$INVERT${value}"));
            assert_eq!(map["definitions"][symbol]["parameters"]["INVERT"], value);
        }
        assert_eq!(
            build.signature()["parameter_types"],
            json!({"F":"bool","N":"nat"})
        );
        args.insert("F".into(), u32::from(flag).into());
        let error = project
            .build_configured_ref(&files, "t", &args, &[], &empty, &empty)
            .unwrap_err();
        assert_eq!(error.code, "E_PARAM");
    }
    files.insert("t".into(), source.replace("INVERT=F", "INVERT=N"));
    let e = project.build(&files, "t", &BTreeMap::new()).unwrap_err();
    assert_eq!(e.code, "E_PARAM");
    let ctx = e.context.unwrap();
    assert_eq!(ctx.instance.as_deref(), Some("top.left"));
    assert_eq!(ctx.secondary.unwrap().0, "t");
    assert_eq!(ctx.parameters.unwrap()["INVERT"], 0u32.into());
}

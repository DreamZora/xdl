#![cfg(feature = "named-data")]

use std::collections::BTreeMap;
use xumi::{project::Project, sim::Values};

const HOLD: &str = "module hold[A:type(word), B:type, const N=$packed_width(A)](
    in clk:clock, in rst:bit, in en:bit, in a:A, in b:B, out x:A, out y:B, out bits_out:uint[N]){
    sync rising(clk) reset high(rst) {
        reg left:A=A.zero
        reg right:B=B.zero
        next left=en ? a : left
        next right=en ? b : right
        drive x=left
        drive y=right
        drive bits_out=pack(left)
    }
}";

const APP: &str = "module app[W:pos=5](in clk:clock, in rst:bit, in en:bit, in a:sint[W], in b:bit,
    out x:sint[W], out y:bit, out raw:uint[W], out negative:bit) {
    sync rising(clk) reset high(rst) {
        inst u=hold[B=bit,A=sint[W]](clk=clk,rst=rst,en=en,a=a,b=b)
        drive x=u.x drive y=u.y drive raw=u.bits_out drive negative=u.x < 0
    }
}";

fn files(top: &str, child: &str) -> BTreeMap<String, String> {
    BTreeMap::from([
        ("app.xum".into(), top.into()),
        ("hold.xum".into(), child.into()),
    ])
}

#[test]
fn words_retain_sign_and_scalar_type_across_state_and_incremental_changes() {
    let mut project = Project::default();
    let unsigned = APP.replace("sint[W]", "uint[W]");
    let mut definitions = vec![];
    for (app, w, signed) in [
        (APP, 1u32, true),
        (APP, 65, true),
        (&unsigned, 65, false),
        (APP, 1, true),
    ] {
        let sources = files(app, HOLD);
        let params = Values::from([("W".into(), w.into())]);
        let hot = project.build(&sources, "app.xum", &params).unwrap();
        let cold = Project::default()
            .build(&sources, "app.xum", &params)
            .unwrap();
        assert_eq!(hot.dump(), cold.dump());
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                hot.rtl(fmt, true, false).unwrap(),
                cold.rtl(fmt, true, false).unwrap()
            );
        }
        let child = &hot.root().design.instances[0].definition;
        definitions.push(child.clone());
        let ir = &hot.dump()["definitions"][child];
        assert_eq!(
            ir["format"],
            if signed { "xumi-ir-v2" } else { "xumi-ir-v1" }
        );
        assert_eq!(
            ir["signals"]["left"]["type"],
            format!("{}[{w}]", if signed { "sint" } else { "uint" })
        );
        assert_eq!(ir["signals"]["right"]["type"], "bit");
        assert_eq!(
            ir["type_parameters"]["A"]["type"],
            ir["signals"]["left"]["type"]
        );
        assert_eq!(ir["type_parameters"]["B"]["type"], "bit");
        assert_eq!(ir["signature"]["type_constraints"]["A"]["kind"], "word");
        let plan = hot.simulation_plan().unwrap();
        let mut sim = plan.interpreter().unwrap();
        let sign = 1u128 << (w - 1);
        for (rst, en, val, want) in [
            (1u8, 1u8, sign, 0),
            (0, 1, sign, sign),
            (0, 0, 0, sign),
            (0, 1, 0, 0),
        ] {
            let inputs = Values::from([
                ("rst".into(), rst.into()),
                ("en".into(), en.into()),
                ("a".into(), val.into()),
                ("b".into(), u8::from(val != 0).into()),
            ]);
            let out = sim.step(&inputs).unwrap().after;
            assert_eq!(out["x"], want.into());
            assert_eq!(out["raw"], want.into());
            assert_eq!(out["y"], u8::from(want != 0).into());
            assert_eq!(out["negative"], u8::from(signed && want != 0).into());
        }
    }
    assert_ne!(definitions[0], definitions[1]);
    assert_ne!(definitions[1], definitions[2]);
    assert_eq!(definitions[0], definitions[3]);
}

#[test]
fn constraints_do_not_grant_arithmetic_or_allow_crossing_formals() {
    let top = "module app(in a:uint[3], in b:uint[3], out x:uint[3],out y:uint[3]) {
        inst u=pair[A=uint[3], B=uint[3]](a=a,b=b) drive x=u.x drive y=u.y }";
    let leaf = "module pair[A:type(uint), B:type](in a:A,in b:B,out x:A,out y:B)
        where $packed_width(A) == $packed_width(B) {drive x=a drive y=b}";
    let mut project = Project::default();
    let expected = project
        .build(&files(top, leaf), "app.xum", &Values::new())
        .unwrap()
        .dump();
    for (app, child, code) in [
        (
            top.replace("B=uint[3]", "B=bit"),
            leaf.to_owned(),
            "E_CONSTRAINT",
        ),
        (
            top.replace("A=uint", "A=sint"),
            leaf.to_owned(),
            "E_CONSTRAINT",
        ),
        (
            top.replace("B=uint[3]", "B=uint[0]"),
            leaf.to_owned(),
            "E_RANGE",
        ),
        (
            top.replace("B=uint[3]", "B=uint[a]"),
            leaf.to_owned(),
            "E_CONST",
        ),
        (
            top.replace("B=uint[3]", "B=sint[1048577]"),
            leaf.to_owned(),
            "E_LIMIT",
        ),
        (
            top.replace("B=uint[3]", "B=bit,B=1"),
            leaf.to_owned(),
            "E_DUP",
        ),
        (
            top.replace("B=uint[3]", "C=uint[3]"),
            leaf.to_owned(),
            "E_PARAM",
        ),
        (top.to_owned(), leaf.replace("B:type", "A:type"), "E_DUP"),
        (
            top.to_owned(),
            leaf.replace("type(uint)", "type(record)"),
            "E_CONSTRAINT",
        ),
        (top.to_owned(), leaf.replace("x=a", "x=b"), "E_TYPE"),
        (top.to_owned(), leaf.replace("x=a", "x=a +% a"), "E_TYPE"),
        (top.to_owned(), leaf.replace("x=a", "x=B.zero"), "E_TYPE"),
        (top.to_owned(), leaf.replace("x=a", "x=pack(a)"), "E_TYPE"),
    ] {
        let err = project
            .build(&files(&app, &child), "app.xum", &Values::new())
            .unwrap_err();
        assert_eq!(err.code, code, "{app} {child}: {err:?}");
        assert_eq!(err.context.unwrap().instance.as_deref(), Some("app.u"));
        assert_eq!(
            project
                .build(&files(top, leaf), "app.xum", &Values::new())
                .unwrap()
                .dump(),
            expected
        );
    }
}

#[test]
fn nested_parameters_substitute_at_the_call_site_not_inside_the_shared_definition() {
    let top = "module app(in p:Pair, out q:Pair) {
        struct Pair { left:sint[3], right:bit }
        inst u=outer[Left=sint[3], Right=bit](a=p)
        drive q=u.q }";
    let outer = "module outer[Left:type(sint), Right:type(bit)](in a:Pair, out q:Pair) {
        struct Pair { left:Left, right:Right }
        inst u=inner[Y=Right, X=Left](a=a)
        drive q=u.q }";
    let inner = "module inner[X:type,Y:type](in a:Pair,out q:Pair) {
        struct Pair { left:X, right:Y }
        drive q=Pair(left=a.left, right=a.right) }";
    let mut inputs = files(top, outer);
    inputs.insert("leaf.xum".into(), inner.into());
    let build = Project::default()
        .build(&inputs, "app.xum", &Values::new())
        .unwrap();
    let sig = build.signature();
    for def in build.dump()["definitions"].as_object().unwrap().values() {
        assert_eq!(
            def["signature"]["outputs"]["q"]["layout"],
            sig["inputs"]["p"]["layout"]
        );
    }
    let plan = build.simulation_plan().unwrap();
    let mut sim = plan.interpreter().unwrap();
    for p in 0..16u8 {
        let out = sim
            .step(&Values::from([("p".into(), p.into())]))
            .unwrap()
            .after;
        assert_eq!(out["q"], p.into());
    }
}

#[cfg(feature = "interfaces")]
#[test]
fn shared_child_rebinds_forwarded_types_in_both_directions() {
    let top = "module app(sink src:Bus,source dst:Bus){
        enum Ack { Idle, Sent }
        interface Bus { out value:uint[1], in ready:Ack }
        inst u=bridge[Data=uint[1], Ret=Ack]()
        connect src -> u.a connect u.b -> dst }";
    let outer = "module bridge[Data:type,Ret:type(enum)](sink a:Bus, source b:Bus){
        interface Bus { out value:Data, in ready:Ret }
        inst x=relay[A=Data,B=Ret]()
        inst y=relay[B=Ret,A=Data]()
        connect a -> x.a connect x.b -> y.a connect y.b -> b }";
    let inner = "module relay[A:type, B:type](sink a:Link,source b:Link){
        interface Link { out value:A, in ready:B }
        connect a -> b }";
    let mut inputs = files(top, outer);
    inputs.insert("relay".into(), inner.into());
    let mut project = Project::default();
    let build = project.build(&inputs, "app.xum", &Values::new()).unwrap();
    assert_eq!(build.definitions.len(), 3);
    let plan = build.simulation_plan().unwrap();
    let mut sim = plan.interpreter().unwrap();
    let out = sim
        .step(&Values::from([
            ("src_value".into(), 1u8.into()),
            ("dst_ready".into(), 0u8.into()),
        ]))
        .unwrap()
        .after;
    assert_eq!(out["dst_value"], 1u8.into());
    assert_eq!(out["src_ready"], 0u8.into());
    for wrong in [
        top.replace("Data=uint[1]", "Data=bit"),
        top.replace("Data=uint[1]", "Data=sint[1]"),
    ] {
        inputs.insert("app.xum".into(), wrong);
        assert_eq!(
            project
                .build(&inputs, "app.xum", &Values::new())
                .unwrap_err()
                .code,
            "E_TYPE"
        );
    }
}

#[test]
fn a_bit_bound_to_a_payload_cannot_be_used_as_a_control() {
    let app = "module app(in clk:clock, in rst:bit, out y:bit) {
        sync rising(clk) reset high(rst) {
            inst u=leaf[T=bit](clk=clk, a=rst)
            drive y=u.y
        }
    }";
    let leaf = "module leaf[T:type](in clk:clock, in a:T, out y:bit) {
        sync rising(clk) reset high(a) { drive y=0 }
    }";
    let err = Project::default()
        .build(&files(app, leaf), "app.xum", &Values::new())
        .unwrap_err();
    assert_eq!(err.code, "E_CLOCK");
}

#[cfg(feature = "static-generate")]
#[test]
fn loop_variables_in_type_arguments_are_resolved_before_specialization() {
    let app = "module bank(in word:uint[3], out y:uint[3]) {
        for i in 3 {
            inst u[i] = pick[T=uint[i+1]](d=slice(word,i,0))
        }
        drive y=u[2].q
    }";
    let leaf = "module pick[T:type](in d:T,out q:T) { drive q=d }";
    let design = Project::default()
        .build(&files(app, leaf), "app.xum", &Values::new())
        .unwrap();
    assert_eq!(design.definitions.len(), 4);
    let ir = design.dump();
    for (i, call) in design.root().design.instances.iter().enumerate() {
        let params = &ir["definitions"][&call.definition]["type_parameters"];
        assert_eq!(params["T"]["width"], i + 1);
    }
}

#![cfg(all(feature = "pure-functions", feature = "named-data"))]

use num_bigint::BigUint;
use std::collections::BTreeMap;
use xumi::{compile, project::Project, sim::Values};

fn reject(text: &str, code: &str, token: &str) {
    let error = compile("numeric", text, &Values::new()).unwrap_err();
    assert_eq!(error.code, code, "{error:?}");
    let at = error.at;
    let line = text.lines().nth(at.line - 1).unwrap();
    assert_eq!(&line[at.column - 1..at.end_column - 1], token, "{error:?}");
}

#[test]
fn inference_never_guesses_a_literal_width_or_drops_an_operand() {
    let start = "module t(in x:uint[5], in y:sint[5], out q:uint[6]){
        fn sum[T:type(int)](a:T,b:T)->auto{return a +& b}
        drive q=sum(1,x)
    }";
    for call in [
        "sum(x,1)",
        "sum(bit_at(x,0) ? 1 : 2,x)",
        "sum(1,x)",
        "sum[T=uint[5]](12,31)",
    ] {
        compile("t", &start.replace("sum(1,x)", call), &Values::new()).unwrap();
    }
    for (call, code, token) in [
        ("sum(1,1)", "E_PARAM", "sum"),
        ("sum(1,32)", "E_PARAM", "sum"),
        ("sum(x,32)", "E_RANGE", "32"),
        ("sum(x,y)", "E_TYPE", "y"),
        ("sum[T=uint[5]](x,y)", "E_TYPE", "y"),
        ("sum(bit_at(x,1),1)", "E_CONSTRAINT", "sum"),
        ("sum[T=sint[5]](1,3)", "E_TYPE", "sum"),
    ] {
        reject(&start.replace("sum(1,x)", call), code, token);
    }
    reject(&start.replace("+&", "+%"), "E_TYPE", "sum");
    reject(&start.replace("->auto", "->T"), "E_TYPE", "+&");
    reject(&start.replace("a +& b", "a.cost"), "E_FIELD", "cost");
    reject(&start.replace("a +& b", "0"), "E_TYPE", "0");
}

#[test]
fn sign_width_and_forwarded_carries_survive_hot_edits() {
    let template = "module t[W:pos=5](in a:sint[W], in b:sint[W],out sum:sint[W+2],out lt:bit,out lesser:sint[W]) {
        fn pair[T:type(int)](x:T, y:T)->auto {return x +& y}
        fn twice[A:type(int)](x:A,y:A)->auto {let s=pair(x,y) return pair(s,s)}
        fn less[B:type(int)](x:B,y:B)->bit {return x < y}
        fn small[V:type(sint)](x:V,y:V)->V{return less(x,y) ? x : y}
        drive sum=twice(a,b)
        drive lt=less(a,b)
        drive lesser=small(a,b)
    }";
    let mut project = Project::default();
    for w in [1usize, 5, 65, 129, 5] {
        let files = BTreeMap::from([("t".to_string(), template.into())]);
        let args = Values::from([("W".into(), w.into())]);
        let warm = project.build(&files, "t", &args).unwrap();
        let cold = Project::default().build(&files, "t", &args).unwrap();
        assert_eq!(warm.dump(), cold.dump());
        for fmt in ["sv", "v", "rtlil", "gates"] {
            assert_eq!(
                warm.rtl(fmt, true, false).unwrap(),
                cold.rtl(fmt, true, false).unwrap()
            );
        }
        let plan = warm.simulation_plan().unwrap();
        let mut interp = plan.interpreter().unwrap();
        let hi = BigUint::from(1u32) << (w - 1);
        let inputs = Values::from([("a".into(), hi.clone()), ("b".into(), 0u32.into())]);
        let expected = Values::from([
            ("sum".into(), &hi * 6u32),
            ("lt".into(), 1u32.into()),
            ("lesser".into(), hi),
        ]);
        assert_eq!(interp.step(&inputs).unwrap().after, expected);
        #[cfg(feature = "llvm-orc")]
        assert_eq!(plan.orc().unwrap().step(&inputs).unwrap().after, expected);
    }
}

#[cfg(feature = "full-product")]
#[test]
fn mixed_width_full_product_requires_a_common_sign() {
    let source = include_str!("../experiments/stage145/triple.xum");
    reject(
        &source.replace("product(i,j)", "product(x,j)"),
        "E_TYPE",
        "product",
    );
    reject(
        &source.replace("product(x,y)", "product[A=sint[3]](x,j)"),
        "E_TYPE",
        "x",
    );
    reject(&source.replace("sint[7]", "sint[6]"), "E_TYPE", "product");
    let d = compile("triple", source, &Values::new()).unwrap();
    let mut sim = xumi::sim::Interpreter::new(&d).unwrap();
    for x in 0..8u32 {
        for y in 0..16u32 {
            let row = Values::from([
                ("x".into(), x.into()),
                ("y".into(), y.into()),
                ("i".into(), x.into()),
                ("j".into(), y.into()),
            ]);
            let got = sim.step(&row).unwrap().after;
            let signed = |n: u32, s: u32| (n ^ s) as i32 - s as i32;
            assert_eq!(got["a"], (x * y).into());
            assert_eq!(
                got["b"],
                ((signed(x, 4) * signed(y, 8)) as u32 & 127).into()
            );
            assert_eq!(got["d"], (2 * x).into());
        }
    }
}

#[test]
fn user_identifiers_and_generic_record_identity_are_preserved() {
    let text = "module t(in x:auto, out y:auto){
        struct auto{n:uint[4]}
        fn mul[T:type](x:T)->T{return x}
        fn array_map(x:auto)->auto{return mul(x)}
        fn array_reduce(x:auto)->auto{return array_map(x)}
        drive y=array_reduce(x)
    }";
    compile("t", text, &Values::new()).unwrap();
}

#[cfg(feature = "static-generate")]
#[test]
fn map_and_balanced_reduce_handle_odd_lengths_and_singletons() {
    let text = "module t[N:pos=5](in d:Row,out doubled:Wide,out difference:uint[4]){
        array Row[N]:uint[4]
        array Wide[N]:uint[5]
        fn sub[T:type(int)](x:T,y:T)->T{return x -% y}
        fn twice[T:type(int)](v:T)->auto{return v +& v}
        drive doubled=array_map(Wide,d,twice)
        drive difference=array_reduce(d,sub)
    }";
    let d = compile("t", text, &Values::new()).unwrap();
    let mut sim = xumi::sim::Interpreter::new(&d).unwrap();
    let got = sim
        .step(&Values::from([("d".into(), 0x54321u32.into())]))
        .unwrap()
        .after;
    assert_eq!(got["difference"], 11u32.into()); // ((1-2)-(3-4))-5
    assert_eq!(
        got["doubled"],
        (2u32 | 4 << 5 | 6 << 10 | 8 << 15 | 10 << 20).into()
    );
    let one = text.replace("N:pos=5", "N:pos=1");
    compile("t", &one, &Values::new()).unwrap();
    for (a, b, code, token) in [
        ("Wide[N]", "Wide[N,1]", "E_TYPE", "array_map"),
        ("Wide[N]:uint[5]", "Wide[N]:uint[4]", "E_TYPE", "twice"),
        ("d,sub", "d,twice", "E_CALL", "twice"),
        ("d,sub", "d,unknown", "E_CALL", "unknown"),
        (
            "->T{return x -% y}",
            "->auto{return x +& y}",
            "E_TYPE",
            "sub",
        ),
    ] {
        reject(&one.replace(a, b), code, token);
    }
}

#[test]
fn deep_implicit_calls_obey_the_expression_limit() {
    let source = format!(
        "module m(in a:bit,out q:bit){{fn relay[T:type](v:T)->T{{return v}} drive q={}a{} }}",
        "relay(".repeat(96),
        ")".repeat(96)
    );
    compile("m", &source, &Values::new()).unwrap();
}

#[cfg(feature = "static-generate")]
#[test]
fn mapped_records_keep_nominal_identity_and_callbacks_cannot_capture_inputs() {
    let text = "module m(in x:Src,out y:Dest) {
        struct Tag{code:uint[3]}
        struct Other{code:uint[3]}
        array Src[2,3]:Tag
        array Dest[2,3]:Tag
        fn relay[A:type](a:A)->A {return a}
        drive y=array_map(Dest,x,relay)
    }";
    let d = compile("t", text, &Values::new()).unwrap();
    let mut sim = xumi::sim::Interpreter::new(&d).unwrap();
    let bits = BigUint::from(0x23456u32);
    assert_eq!(
        sim.step(&Values::from([("x".into(), bits.clone())]))
            .unwrap()
            .after["y"],
        bits
    );
    reject(
        &text.replace("Dest[2,3]:Tag", "Dest[2,3]:Other"),
        "E_TYPE",
        "relay",
    );
    reject(&text.replace("return a", "return x"), "E_NAME", "x");
    let recursive = "module m(in x:Src,out y:uint[3]) {
        array Src[2]:uint[3]
        fn recur(x:uint[3],y:uint[3])->uint[3] {
            return array_reduce(array_of(Src,x,y),recur)
        }
        drive y=array_reduce(x,recur)
    }";
    reject(recursive, "E_RECURSION", "recur");
}

#[test]
fn numeric_work_can_be_forwarded_without_exposing_the_callers_type() {
    let leaf = "module leaf[A:type(int)](in a:A,out q:sint[4]) {
        fn pair[T:type(int)](x:T,y:T)->auto{return x +& y}
        drive q=pair(a,a)
    }";
    let top = "module top(in x:sint[3],out y:sint[4]) {
        inst c=leaf[A=sint[3]](a=x)
        drive y=c.q
    }";
    let files = BTreeMap::from([
        ("top".to_string(), top.into()),
        ("leaf".to_string(), leaf.into()),
    ]);
    let build = Project::default()
        .build(&files, "top", &Values::new())
        .unwrap();
    let mut sim = build.simulation_plan().unwrap().interpreter().unwrap();
    assert_eq!(
        sim.step(&Values::from([("x".into(), 7u32.into())]))
            .unwrap()
            .after["y"],
        14u32.into()
    );
}

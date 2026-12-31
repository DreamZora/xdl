//! Only independent equations move. Local values never become forward
//! declarations and the new position of a next is not a second clock edge.
use std::collections::BTreeMap;
use xumi::project::Project;
use xumi::{compile, rtl};

const SWAP: &str = include_str!("../experiments/stage158order/swap.xum");

fn rejected(src: &str, code: &str) -> xumi::Error {
    let error = compile("input.xum", src, &Default::default()).unwrap_err();
    assert_eq!(error.code, code, "{error:?} for {src}");
    error
}

#[test]
fn simultaneous_swap_preserves_reset_and_source_coordinates() {
    use xumi::sim::{Interpreter, Values};
    let d = compile("swap.xum", SWAP, &Default::default()).unwrap();
    let mut sim = Interpreter::new(&d).unwrap();
    let mut prior = None;
    for (rst, x, y) in [(1u32, 0u32, 1u32), (0, 1, 0), (0, 0, 1), (1, 0, 1)] {
        let sample = sim
            .step(&Values::from([("rst".into(), rst.into())]))
            .unwrap();
        assert_eq!(sample.before, prior);
        assert_eq!(sample.after["x"], x.into());
        assert_eq!(sample.after["y"], y.into());
        prior = Some(sample.after);
    }
    for format in ["sv", "v"] {
        let rtl = rtl::emit(&d, format, true).unwrap();
        for (statement, position) in [
            ("a <= b;", "5:18"),
            ("assign x = a;", "6:19"),
            ("wire prior", "7:13"),
            ("assign y = b;", "8:19"),
            ("b <= prior;", "9:18"),
        ] {
            assert!(
                rtl.lines()
                    .any(|l| l.contains(statement) && l.ends_with(position)),
                "{rtl}"
            );
        }
    }
}

#[test]
fn no_implicit_priority_or_forward_locals() {
    let later = SWAP.replace("next a = b", "next a = prior");
    let err = rejected(&later, "E_NAME");
    assert_eq!((err.at.line, err.at.column), (5, 18));
    rejected(&SWAP.replace("next b = prior", "next a = prior"), "E_DUP");
    rejected(&SWAP.replace("drive y = b", "drive x = b"), "E_DUP");
    rejected(&SWAP.replace("next b = prior", ""), "E_MISSING");
    rejected("module P(in x:bit,out q:bit){drive q=t let t=x}", "E_NAME");
    rejected(
        "module P(in x:bit,out q:bit){drive q=x let t=x next t=x}",
        "E_CLOCK",
    );
    rejected("module P(in x:bit,out q:bit){drive q=x let t=q}", "E_NAME");

    let ram = include_str!("../examples/storage/ram.xum");
    let late = ram
        .replace("waddr, wdata", "waddr, copy")
        .replace("drive q = result", "drive q = result let copy = wdata");
    let err = rejected(&late, "E_NAME");
    assert!(err.message.contains("copy"));
    compile(
        "ram",
        &late.replace("waddr, copy", "waddr, wdata"),
        &Default::default(),
    )
    .unwrap();
}

#[test]
fn forward_instance_connections_still_require_a_real_break_in_the_path() {
    let top = "module Top(in d:bit, out direct:bit,out q:bit){
        drive direct=d inst a=Pass(x=b.y) let view=a.y
        drive q=view inst b=Pass(x=d)
    }";
    let build = |text: &str| {
        Project::default().build(
            &BTreeMap::from([
                ("top.xum".into(), text.into()),
                (
                    "pass.xum".into(),
                    "module Pass(in x:bit,out y:bit){drive y=x}".into(),
                ),
            ]),
            "top.xum",
            &BTreeMap::new(),
        )
    };
    let ok = build(top).unwrap();
    let map = ok.netmap(true).unwrap();
    assert_eq!(map["paths"]["Top.a"], "Pass");
    assert_eq!(map["paths"]["Top.b"], "Pass");
    assert_eq!(
        build(&top.replace("(x=d)", "(x=a.y)")).unwrap_err().code,
        "E_COMB_LOOP"
    );
    assert_eq!(
        build(&top.replace("b.y", "view")).unwrap_err().code,
        "E_NAME"
    );
}

#[test]
fn late_aliases_belong_to_their_declaring_clock() {
    let src = include_str!("../examples/clocks/phases.xum")
        .replace(
            "drive a_q = first",
            "drive a_q = first let source_alias = first",
        )
        .replace("next second = b", "next second = source_alias");
    rejected(&src, "E_CDC");
}

#[cfg(feature = "static-generate")]
#[test]
fn static_expansion_cannot_move_a_binding_across_a_prior_use() {
    let top = "module T[N:pos=3](in x:bit, out y:bit,out q:bit,out z:bit){
        drive y=x for j in 0 {let absent[j]=x}
        drive z=!x if N==3 {let kept=y_local[0]} else {let unused=x}
        for k in N {let y_local[k]=x}
        drive q=kept
    }";
    let good = top.replace("kept=y_local[0]", "kept=x");
    compile("t", &good, &Default::default()).unwrap();
    for bad in [
        top.to_owned(),
        good.replace("z=!x", "z=kept"),
        good.replace("z=!x", "z=y_local[1]"),
        good.replace("q=kept", "q=absent[0]"),
        good.replace("q=kept", "q=unused"),
    ] {
        rejected(&bad, "E_NAME");
    }
    for bad in ["drive q=x", "next b=x"] {
        rejected(&good.replace("let unused=x", bad), "E_SYNTAX");
    }
}

//! Structural checks at the symbolic boundary. Independent downstream
//! elaboration and per-edge comparisons live in experiments/stage171.
#![cfg(all(feature = "named-data", feature = "static-generate"))]

use serde_json::{json, Value};
use xumi::{project::Project, rtl::parametric};

fn render(text: &str) -> xumi::Result<(String, Value, Value)> {
    let source = "inputs/leaf.xum";
    let files = [(source.into(), text.into())].into();
    let build = Project::default().build(&files, source, &Default::default())?;
    parametric::emit(&build)
}

#[test]
fn zero_default_retains_the_loop_and_both_tag_orders() {
    let (sv, params, map) = render(include_str!("../experiments/hdl_history/Trial.xum")).unwrap();
    assert!(sv.contains("for (genvar i = 0;"));
    assert!(sv.contains("TAG_MSB ? {valid, data} : {data, valid}"));
    assert_eq!(params["parameters"][1]["default"], 0);
    assert_eq!(params["parameters"][2]["kind"], "bool");
    assert_eq!(params["parameters"][2]["default"], true);
    assert!(sv.contains("XUMI_INVALID_SHAPE_"));
    assert_eq!(map["source"], "inputs/leaf.xum");
    for (n, line) in sv.lines().enumerate() {
        let site = &map["lines"][n];
        assert_eq!(site["sv_line"], n + 1);
        assert!(line.ends_with(&format!(":{}:{}", site["at"]["line"], site["at"]["column"])));
    }
}

#[test]
fn symbolic_names_take_precedence_except_on_the_literal_side_of_verified() {
    let (sv, _, _) = render(
        "module select_mode[true:bool=false,N:pos=5](in d:uint[N],in other:uint[N],out q:uint[N])
           @verified(true == true) {
             if true {let selected=d} else {let selected=other}
             drive q=selected
           }",
    )
    .unwrap();
    assert!(sv.contains("true ? d : other"));
    assert!(sv.contains("true == 1'b1"));
    let (sv, params, _) = render(
        "module numbers[true:pos=7,false:pos=true+1,const W=$ceil_div(false,4)](
           in d:uint[W],out q:uint[W]) where W>=2 {drive q=d +% 1}",
    )
    .unwrap();
    assert!(sv.contains("$unsigned(true)"));
    assert!(sv.contains("$unsigned(false)"));
    assert!(sv.contains("localparam W ="));
    assert_eq!(params["parameters"][1]["default"], json!(8));
    assert_eq!(params["derived"][0]["expression"], "$ceil_div(false, 4)");
}

#[test]
fn reject_unselected_or_unsupported_hardware_at_the_source() {
    let e = render(
        "module flip[F:bool=true](in a:uint[2],out q:uint[2]) {
             if F { let x=a } else { let x=shl(a,1) }
             drive q=x
         }",
    )
    .unwrap_err();
    assert_eq!(e.code, "E_PARAMETRIC");
    assert_eq!(e.at.line, 2);
    assert!(e.message.contains("shl"));
    let e = render(include_str!("../examples/storage/ram.xum")).unwrap_err();
    assert_eq!(e.code, "E_PARAMETRIC");
    assert_eq!(e.at.line, 9);
}

#[test]
fn exact_division_and_fit_have_independent_guards() {
    let (sv, contract, _) =
        render("module repeat_count[N:pos=128,D:pos=2,const Q=N / D](out q:uint[8]){drive q=Q}")
            .unwrap();
    assert_eq!(contract["parameters"].as_array().unwrap().len(), 2);
    assert_eq!(contract["derived"][0]["name"], "Q");
    assert!(sv.contains("XUMI_INVALID_DIVISOR"));
    assert!(sv.contains("XUMI_INVALID_EXACT_DIVISION"));
    assert!(sv.contains("XUMI_INVALID_CONSTANT_FIT"));
}

//! Structural checks for symbolic call boundaries. The isolated receiver
//! exercises these same contracts in Icarus and Yosys (experiments/stage180).
#![cfg(all(feature = "named-data", feature = "static-generate"))]

use serde_json::{json, Value};
use xumi::{project::Project, rtl::parametric};

const RELAY: &str = include_str!("../experiments/stage180/relay.xum");
const DELAY: &str = include_str!("../experiments/stage180/delay_word.xum");

fn render(top: &str, children: &[&str]) -> xumi::Result<(String, Value, Value)> {
    let mut files = std::collections::BTreeMap::from([("top.xum".into(), top.into())]);
    for (i, child) in children.iter().enumerate() {
        files.insert(format!("child{i}.xum"), (*child).to_owned());
    }
    let build = Project::default().build(&files, "top.xum", &Default::default())?;
    parametric::emit(&build)
}

#[test]
fn three_levels_share_definitions_but_not_argument_bindings() {
    let (sv, params, map) = render(
        include_str!("../examples/hierarchy/Pair.xum"),
        &[
            include_str!("../examples/hierarchy/Lane.xum"),
            include_str!("../examples/counter/next.xum"),
        ],
    )
    .unwrap();
    assert_eq!(params["definitions"], json!(["Counter", "Lane", "Pair"]));
    assert_eq!(sv.matches("endmodule").count(), 3);
    assert!(sv.contains("Lane #(.W($unsigned(W))) narrow("));
    assert!(sv.contains("Counter #(.W($unsigned(W))) counter("));
    assert!(sv.contains("assign a = narrow$data;") && sv.contains("assign b = wide$data;"));
    let modules = &params["modules"];
    let calls = &modules["Pair"]["instances"];
    assert_eq!(calls["narrow"]["parameters"]["W"], "W");
    assert_eq!(calls["wide"]["parameters"]["W"], "2 * W");
    assert_eq!(modules["Lane"]["where"][0]["expression"], "W <= 64");
    for (i, line) in sv.lines().enumerate() {
        let site = &map["lines"][i];
        assert_eq!(site["sv_line"], i + 1);
        assert_eq!(
            site["source"],
            modules[site["module"].as_str().unwrap()]["source"]
        );
        if line.contains("XUMI_INVALID_WHERE_") {
            assert_eq!(site["source"], "child0.xum");
            assert_eq!(site["at"]["line"], 3);
        }
    }
}

#[test]
fn child_default_depends_on_the_supplied_formal_not_an_unrelated_caller_name() {
    let child = "module leaf[W:pos=1,N:pos=W+1](in a:uint[N],out b:uint[N]) { drive b=a }";
    let top = "module parent[W:pos=5,N:pos=6](in d:uint[N],out q:uint[N]) {
        inst lane=leaf[W=W](a=d)
        drive q=lane.b
    }";
    let (sv, p, _) = render(top, &[child]).unwrap();
    assert!(sv.contains("leaf #(.W($unsigned(W))) lane("));
    assert_eq!(p["modules"]["leaf"]["parameters"][1]["expression"], "W + 1");
    assert!(sv.contains("XUMI_INVALID_CONNECTION_L2_"));
    assert!(sv.contains("XUMI_INVALID_CONNECTION_L3_"));
}

#[test]
fn invalid_connections_cannot_resolve_to_user_modules_or_internal_nets() {
    let (_, params, _) = render(RELAY, &[DELAY]).unwrap();
    let name = params["requirements"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|requirement| requirement["diagnostic"].as_str())
        .find(|name| name.starts_with("XUMI_INVALID_CONNECTION_L8_"))
        .unwrap();
    let top = RELAY.replace("delay_word", name).replace("first", "xumi");
    let (sv, _, _) = render(&top, &[&DELAY.replace("delay_word", name)]).unwrap();
    assert!(sv.contains(&format!("module {name} #(")));
    assert!(sv.contains(&format!("{name}$ xumi$guard")));
    assert!(sv.contains(".q(xumi$pin$q)") && sv.contains(".d(xumi$pin$q)"));
}

#[test]
fn reject_topology_changes_even_when_default_omits_the_instance() {
    let top = "module parent[W:pos=1](in d:bit,out q:bit) {
        if W>1 { inst extra=missing() }
        drive q=d
    }";
    let e = render(top, &[]).unwrap_err();
    assert_eq!(e.code, "E_PARAMETRIC");
    assert_eq!(e.at.line, 2);
}

#[test]
fn a_default_without_a_cycle_does_not_prove_feedback_for_another_branch() {
    let child = "module leaf[B:bool=false](in a:bit,in other:bit,out q:bit) {
        if B { let y=a } else { let y=other }
        drive q=y
    }";
    let top = "module parent[B:bool=false](in d:bit,out q:bit) {
        inst lane=leaf[B=B](a=lane.q,other=d)
        drive q=lane.q
    }";
    let e = render(top, &[child]).unwrap_err();
    assert_eq!(e.code, "E_PARAMETRIC");
    assert!(e.message.contains("feedback"), "{e:?}");
    assert_eq!(e.at.line, 2);
    // An ordinary, statically identical dependency graph retains its proof.
    let fixed = child.replace("if B { let y=a } else { let y=other }", "let y=other");
    let (sv, _, _) = render(top, &[&fixed]).unwrap();
    assert!(sv.contains(".a(lane$q)"));
}

#[cfg(feature = "word-ops")]
#[test]
fn child_diagnostics_use_the_original_file() {
    let e = render(
        RELAY,
        &[&DELAY.replace("next saved = d", "next saved = shl(d,1)")],
    )
    .unwrap_err();
    assert_eq!(e.code, "E_PARAMETRIC");
    assert_eq!(e.source.as_deref(), Some("child0.xum"));
    assert_eq!(e.at.line, 6);
}

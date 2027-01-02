//! Logical constants share a driver. The two physical islands below do not.
use xumi::fabric::{
    description::compile,
    pir::{incremental::Proposal, Algorithm, Fabric, Synthesis},
    profile::Profile,
    PinMap,
};

const DEVICE: &str = r#"
schema=2
part="split"
package="three"
revision="1"
requires=["fixed","routing","pools"]
bits=8
ones=[4]
recipe={order="lsb",crc="ccitt_false",frames=[{source=[0,1]}]}
wires=["left","right","middle","a","b","c"]
resources=["left","right","a","b","c"]
pools={sources=2}
sites=[
 {name="left",mode="tie",x=0,y=100,resources=["left"],claims={sources=1},pins={p="left"}},
 {name="right",mode="tie",x=0,y=0,resources=["right"],claims={sources=1},pins={p="right"},writes=[{bit=4,value=false}]},
 {name="a",mode="put",pad="a",x=1,y=0,resources=["a"],pins={p="a"}},
 {name="b",mode="put",pad="b",x=1,y=100,resources=["b"],pins={p="b"}},
 {name="c",mode="put",pad="c",x=1,y=2,resources=["c"],pins={p="c"}},
]
switches=[
 {name="first",from="left",to="a",writes=[{bit=0,value=true}]},
 {name="other",from="right",to="middle",writes=[{bit=1,value=true}]},
 {name="last",from="middle",to="b",writes=[{bit=2,value=true}]},
 {name="shared",from="left",to="c",writes=[{bit=3,value=true}]},
]
[modes]
tie={role="fixed",inputs=[],output="p",truth="0"}
put={role="output",input="p"}
"#;

#[test]
fn a_constant_is_replicated_only_across_disjoint_exits() {
    let pins: PinMap = ["a", "b", "c"].map(|p| (p.into(), p.into())).into();
    for bit in [0, 1] {
        let text = format!(
            "module ties(out a:bit, out b:bit, out c:bit) {{
              drive a = {bit}
              drive b = {bit}
              drive c = {bit}
            }}"
        );
        let design = xumi::compile("ties.xum", &text, &Default::default()).unwrap();
        let view = Synthesis {
            design: &design,
            timing: &Default::default(),
        };
        let raw = DEVICE.replace("truth=\"0\"", &format!("truth=\"{bit}\""));
        let desc = compile(&raw).unwrap();
        let fabric = Fabric::from_description(&desc).for_session();
        let run =
            |f: &Fabric<'_>, policy| view.run_indexed(f, &desc.bindings, &pins, 1, policy, None);
        for policy in [None, Some(Profile::Area3)] {
            let mut got = run(&fabric, policy).unwrap();
            assert!(got.mapping.contains("-reachable-constants"));
            assert_eq!(got.image, [15]);
            let cells = &got.circuit.cells;
            assert_eq!(cells.len(), 5);
            let net = |name: &str| cells.iter().find(|c| c.name == name).unwrap().inputs["I"];
            assert_eq!(net("a"), net("c"));
            assert_ne!(net("a"), net("b"));
            for (i, cell) in cells.iter().enumerate().filter(|(_, c)| c.kind != "output") {
                assert_eq!(cell.kind, format!("truth:{bit}"));
                assert!(cell.inputs.is_empty());
                let site = &desc.device.sites[got.layout.sites[i]];
                assert_eq!(
                    cell.outputs["O"],
                    net(if site.name == "left" { "a" } else { "b" })
                );
                assert_eq!(got.layout.routes[&cell.outputs["O"]].len(), 2);
            }
            if policy.is_some() {
                assert_eq!(got.optimization["candidates"][0]["occupied"]["sources"], 2);
            }
            let saved = Proposal::capture(&fabric, &mut got).unwrap();
            let (hot, _) = saved
                .reconsider(&view, &fabric, &desc.bindings, &pins, None)
                .unwrap()
                .unwrap();
            assert_eq!(hot.circuit, got.circuit);
            assert_eq!(hot.image, got.image);
            assert_eq!(hot.layout.routes, got.layout.routes);
        }
        // Both nearer sources feed the wrong island. Explicit placers must
        // not rely on a small-graph exhaustive search to repair the swap.
        for algorithm in [Algorithm::Negotiated, Algorithm::Branch { threads: 1 }] {
            let got = view
                .run_indexed(&fabric, &desc.bindings, &pins, 1, None, Some(algorithm))
                .unwrap();
            assert_eq!(got.image, [15]);
        }
        for off in ["other", "last"] {
            let cut = fabric.with_disabled_switches(&[off.into()]).unwrap();
            assert!(run(&cut, None).is_err());
        }
        let inverted = raw.replace("name=\"other\"", "name=\"other\",invert=true");
        let paired = inverted.replace("name=\"last\"", "name=\"last\",invert=true");
        assert_eq!(
            view.run(&compile(&paired).unwrap(), &pins, 1, None)
                .unwrap()
                .image,
            [15]
        );
        for bad in [
            inverted,
            raw.replace("from=\"middle\",to=\"b\"", "from=\"b\",to=\"middle\""),
            raw.replace("sources=2", "sources=1"),
        ] {
            assert!(view.run(&compile(&bad).unwrap(), &pins, 1, None).is_err());
        }
        assert_eq!(run(&fabric, None).unwrap().image, [15]);
        let joined = compile(&raw.replace("from=\"right\"", "from=\"left\"")).unwrap();
        let original = view.run(&joined, &pins, 1, None).unwrap();
        assert_eq!(original.image, [31]);
        assert_eq!(original.circuit.cells.len(), 4);
        assert!(!original.mapping.contains("-reachable-constants"));
    }
}

use serde_json::json;
use std::collections::BTreeMap;
use xumi::project::Project;

#[test]
fn pair_follows_local_nodes_to_two_levels_of_specialization() {
    let sources = BTreeMap::from([
        (
            "main".into(),
            include_str!("../examples/hierarchy/Pair.xum").into(),
        ),
        (
            "lane".into(),
            include_str!("../examples/hierarchy/Lane.xum").into(),
        ),
        (
            "leaf".into(),
            include_str!("../examples/counter/next.xum").into(),
        ),
    ]);
    let build = Project::default()
        .build(&sources, "main", &Default::default())
        .unwrap();
    let project = build.dump();
    assert_eq!(project["format"], "xumi-project-v1");
    assert_eq!(project["top"], "Pair");
    let defs = &project["definitions"];
    assert_eq!(defs.as_object().unwrap().len(), 5);
    let top = &defs["Pair"];
    assert_eq!(top["signature"], build.signature());
    assert_eq!(top["signature"]["format"], "xumi-signature-v1");
    assert_eq!(top["signature"]["parameters"], json!({"W":8}));
    assert!(top["signature"].get("nodes").is_none());
    assert_eq!(top["signature"]["inputs"]["clk"]["type"], "clock");
    assert_eq!(top["signature"]["domains"]["default"]["edge"], "rising");
    assert_eq!(
        top["signature"]["domains"]["default"]["reset"]["signal"],
        "rst"
    );
    for (name, pin, out, width, line) in
        [("narrow", "en_a", "a", 8, 7), ("wide", "en_b", "b", 16, 8)]
    {
        let call = &top["instances"][name];
        assert_eq!(call["definition"], format!("Lane$W${width}"));
        assert_eq!(call["domain"], "default");
        assert_eq!(call["at"]["line"], line);
        assert_eq!(call["at"]["column"], 14);
        assert_eq!(call["controls"], json!({"clk":"clk", "rst":"rst"}));
        let run = call["inputs"]["run"].as_u64().unwrap() as usize;
        assert_eq!(top["nodes"][run]["signal"], pin);
        let output = call["outputs"]["data"].as_str().unwrap();
        assert_eq!(output, format!("{name}.data"));
        let signal = &top["signals"][output];
        assert_eq!(signal["role"], "instance_output");
        assert_eq!(signal["at"], call["at"]);
        assert_eq!(signal["width"], width);
        assert_eq!(signal["domain"], "default");
        let drive = top["signals"][out]["drive"].as_u64().unwrap() as usize;
        assert_eq!(top["nodes"][drive]["signal"], output);
        let lane = &defs[call["definition"].as_str().unwrap()];
        assert_eq!(lane["signature"]["source"], "lane");
        assert_eq!(lane["signature"]["outputs"]["data"]["width"], width);
        assert_eq!(lane["signature"]["constraints"], lane["constraints"]);
        assert_eq!(lane["constraints"][0]["text"], "W <= 64");
        assert_eq!(
            lane["constraints"][0]["at"],
            json!({"line":3, "column":3, "end_column":8})
        );
        let child = lane["instances"]["counter"]["definition"].as_str().unwrap();
        assert_eq!(child, format!("Counter$W${width}"));
        assert_eq!(defs[child]["signals"]["count"]["width"], width);
    }
}

#[test]
fn aliases_share_a_definition_and_preserve_distinct_call_sites() {
    let sources = BTreeMap::from([
        (
            "main".into(),
            "module Top(in a:uint[1],out y:bit) {
            inst first=Gate(x=a)
            inst second=Gate[W=1](x=a)
            drive y=first.z & second.z
        }"
            .into(),
        ),
        (
            "lib".into(),
            "module Gate[W:pos=1](in x:uint[W],out z:bit) where W <= 16 {
            drive z=bit_at(x,0)
        }"
            .into(),
        ),
    ]);
    let build = Project::default()
        .build(&sources, "main", &Default::default())
        .unwrap();
    let project = build.dump();
    let defs = &project["definitions"];
    assert_eq!(defs.as_object().unwrap().len(), 2);
    let sig = &defs["Gate$W$1"]["signature"];
    assert_eq!(sig["inputs"]["x"]["type"], "uint[1]");
    assert_eq!(sig["outputs"]["z"]["type"], "bit");
    let calls = &defs["Top"]["instances"];
    assert_eq!(calls["first"]["definition"], "Gate$W$1");
    assert_eq!(calls["second"]["definition"], "Gate$W$1");
    assert_ne!(calls["first"]["outputs"], calls["second"]["outputs"]);
    assert_ne!(calls["first"]["at"], calls["second"]["at"]);
}

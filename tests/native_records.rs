//! Exercise the user-facing, external field tables, not language record syntax.
mod table_cli;
use serde_json::{json, Value};
use table_cli::Work;

#[test]
fn repeated_signed_fields_keep_bit_positions_types_and_source_chain() {
    let dir = Work::new("pair");
    let path = "字段 表.json";
    dir.write(
        path,
        include_str!("../experiments/stage130records/fields.json"),
    );
    let export: Value = serde_json::from_str(&dir.ok(&["records", "export", path])).unwrap();
    assert_eq!(export["format"], "xumi-records-v1");
    assert_eq!(
        export["records"]["Pair"]["members"][2],
        json!({
            "pin":"lane_1_delta","path":"lane[1].delta","low":4,"high":6,"type":"sint[3]",
            "origins":["字段 表.json#/records/Pair/fields/0","字段 表.json#/records/Sample/fields/0"]
        })
    );
    let code = dir.ok(&["records", "codec", path, "Pair"]);
    dir.write("pair.xum", &code);
    let signature: Value =
        serde_json::from_str(&dir.ok(&["pair.xum", "--emit", "signature"])).unwrap();
    for (pin, ty) in [
        ("packed_word", "uint[9]"),
        ("read_lane_1_delta", "sint[3]"),
        ("read_lane_1_valid", "bit"),
        ("read_tag", "uint[1]"),
    ] {
        assert_eq!(signature["outputs"][pin]["type"], ty);
    }
    dir.write(
        "vectors",
        include_str!("../experiments/stage130records/pair.jsonl"),
    );
    dir.simulate("pair.xum", 2);

    dir.write(
        path,
        r#"{"records":{"One":{"width":1,"fields":[["delta",0,"sint[1]"]]}}}"#,
    );
    dir.write("one.xum", &dir.ok(&["records", "codec", path, "One"]));
    dir.write("vectors",r#"{"inputs":{"raw_word":0,"value_delta":1},"expect":{"read_delta":0,"packed_word":1,"mask_delta":1}}"#);
    dir.simulate("one.xum", 1);
}

#[test]
fn malformed_tables_do_not_expand_or_emit_partial_products() {
    let dir = Work::new("layout");
    let cmd = ["records", "codec", "spec", "Word"];
    for (fields, error) in [
        (json!([["a", 0, "bit"], ["b", 0, "bit"]]), "overlap"),
        (json!([["a", 1, "bit"]]), "gap"),
        (json!([["a", 0, "bit"]]), "missing bits"),
        (json!([["a", 0, "Word"]]), "recursive record"),
        (json!([["a", 0, "uint[4096]", 4096]]), "extends beyond"),
        (json!([["a", 0, "sint[02]"]]), "unknown data type"),
        (json!([["a", 0, "bit", true]]), "expected count"),
        (
            json!([["a", 0, "bit", 1], ["a_0", 1, "bit"]]),
            "ambiguous flat pin",
        ),
    ] {
        dir.write(
            "spec",
            &json!({"records":{"Word":{"width":2,"fields":fields}}}).to_string(),
        );
        dir.reject(&cmd, error);
    }
    dir.write("spec", r#"{"records":{},"rec\u006frds":{}}"#);
    dir.reject(&cmd, "duplicate key");
    let mut records = json!({"T0":{"width":1,"fields":[["x",0,"bit"]]}});
    for i in 1..=64 {
        records[format!("T{i}")] = json!({"width":1,"fields":[["x",0,format!("T{}",i-1)]]});
    }
    dir.write("spec", &json!({"records":records}).to_string());
    dir.reject(&["records", "export", "spec"], "nesting exceeds 64");
    records.as_object_mut().unwrap().remove("T64");
    dir.write("spec", &json!({"records":records}).to_string());
    dir.ok(&["records", "codec", "spec", "T63"]);
}

#[test]
fn actual_pin_sources_and_independent_intent_must_both_match_the_plan() {
    let dir = Work::new("connections");
    let spec = include_str!("../experiments/stage47b/records.json");
    let plan = include_str!("../experiments/stage47b/RoundRobinTx.json");
    let intent = include_str!("../experiments/stage47b/RoundRobinTx.intent.json");
    let template = include_str!("../experiments/stage21/templates/RoundRobinTx.xum.in");
    dir.write("spec", spec);
    dir.write("plan", plan);
    dir.write("intent", intent);
    dir.write("template", template);
    dir.write(
        "grant.xum",
        include_str!("../examples/round_robin/Grant.xum"),
    );
    dir.write("fifo.xum", include_str!("../examples/fifo2/next.xum"));
    dir.write("uart.xum", include_str!("../examples/uart/UartTx.xum"));
    let args = [
        "--intent",
        "intent",
        "--lib",
        "grant.xum",
        "--lib",
        "fifo.xum",
        "--lib",
        "uart.xum",
    ];
    let connect = [
        &["records", "connect", "spec", "plan", "template"][..],
        &args,
    ]
    .concat();
    let check = [
        &["records", "check", "spec", "plan", "caller.xum"][..],
        &args,
    ]
    .concat();

    let generated = dir.ok(&connect);
    dir.write("caller.xum", &generated);
    let report: Value = serde_json::from_str(&dir.ok(&check)).unwrap();
    assert_eq!(report["format"], "xumi-connections-v1");
    assert_eq!(report["members"].as_object().unwrap().len(), 9);
    assert_eq!(report["members"]["a.ready_out"]["direction"], "reverse");
    assert_eq!(report["members"]["a.ready_out"]["source"], "grant.take_a");
    assert_eq!(
        report["checked"]["RoundRobinTx.grant.valid_a"]["expression"],
        "caller.xum:16:40-49"
    );

    dir.write(
        "caller.xum",
        &generated.replace("data_a = a.data_out", "data_a = b.data_out"),
    );
    dir.reject(&check, "expected RoundRobinTx.a.data_out");
    dir.write("caller.xum", &generated);
    let mut swapped: Value = serde_json::from_str(plan).unwrap();
    swapped["links"][0][0] = "b.Queue".into();
    swapped["links"][1][0] = "a.Queue".into();
    dir.write("plan", &swapped.to_string());
    dir.reject(&connect, "intent#/checks/RoundRobinTx.grant.valid_a");
    dir.write("plan", &plan.replace("ready_out", "rst"));
    dir.reject(&check, "expected data bit, got reset");
    dir.write("plan", plan);
    dir.write(
        "spec",
        &spec.replace("[\"valid\", 0, \"bit\"]", "[\"valid\", 0, \"uint[1]\"]"),
    );
    dir.reject(&check, "expected data uint[1], got data bit");
    dir.write("spec", spec);
    let mut changed: Value = serde_json::from_str(intent).unwrap();
    changed["checks"]["RoundRobinTx.ready_a"] = json!(["drive", 1, "b.ready_in"]);
    dir.write("intent", &changed.to_string());
    dir.reject(&connect, "expected RoundRobinTx.b.ready_in");
    changed["checks"]
        .as_object_mut()
        .unwrap()
        .remove("RoundRobinTx.grant.data_a");
    dir.write("intent", &changed.to_string());
    dir.reject(&connect, "missing independent check");
    dir.write("intent", intent);
    dir.write("template", &template.replace("{{a}}", "{{a}} {{a}}"));
    dir.reject(&connect, "duplicate input slot");
    dir.write("template", template);
    dir.reject(
        &[connect.as_slice(), &["-P", "DIV=4"]].concat(),
        "expected UartTx$DIV$3",
    );
    assert_eq!(dir.ok(&connect), generated);
    assert_eq!(
        serde_json::from_str::<Value>(&dir.ok(&check)).unwrap(),
        report
    );
}

#[cfg(feature = "named-data")]
#[test]
fn a_named_pair_is_not_its_physical_word() {
    let dir = Work::new("logical");
    dir.write(
        "catalog",
        r#"{
        "records":{"Frame":{"width":4,"fields":[["payload",0,"uint[4]"]]}},
        "interfaces":{"Wire":{"forward":"Frame"}}
    }"#,
    );
    dir.write("plan",r#"{
        "top":"top","views":{
            "send":{"side":"left","definition":"src","interface":"Wire","pins":{"payload":"sent"}},
            "receive":{"side":"right","definition":"dst","interface":"Wire","pins":{"payload":"recv"}}
        },"links":[["a.send","b.receive"]]
    }"#);
    dir.write(
        "intent",
        r#"{"top":"top","checks":{"top.b.recv":["input",4,"a.sent"]}}"#,
    );
    dir.write(
        "top.xum",
        "module top(in data:uint[4],out q:uint[4]) {
        inst a=src(data=data) inst b=dst(recv=a.sent) drive q=b.word
    }",
    );
    dir.write(
        "src.xum",
        "module src(in data:uint[4],out sent:Pair) {
        struct Pair { y:uint[2],x:uint[2] }
        drive sent=Pair(y=slice(data,1,0),x=slice(data,3,2))
    }",
    );
    dir.write(
        "dst.xum",
        "module dst(in recv:Pair,out word:uint[4]) {
        struct Pair { y:uint[2],x:uint[2] }
        drive word=pack(recv)
    }",
    );
    let args = [
        "records", "check", "catalog", "plan", "top.xum", "--intent", "intent", "--lib", "src.xum",
        "--lib", "dst.xum",
    ];
    dir.reject(&args, "expected data uint[4], got named layout \"Pair\"");
    dir.write(
        "src.xum",
        "module src(in data:uint[4],out sent:uint[4]) { drive sent=data }",
    );
    dir.write(
        "dst.xum",
        "module dst(in recv:uint[4],out word:uint[4]) { drive word=recv }",
    );
    dir.ok(&args);
}

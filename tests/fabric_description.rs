//! The external oracle is a wiring diagram and one byte, not the placer.
use serde_json::{json, Value};
use std::{fs, process::Command};
use xumi::fabric::description::compile;

const DEVICE: &str = include_str!("../experiments/stage184/description/device.toml");
const PINS: &str = include_str!("../experiments/stage184/description/examples/pins.json");
const TOP: &str = include_str!("../experiments/stage184/description/examples/demo.xum");
const TABLE: &str =
    r#"nodes = [{name = "f", op = "table", address = ["high", "low"], offsets = [0, 2, 1, 3]}]"#;

fn reject(text: &str, expected: &str) {
    let msg = compile(text).unwrap_err();
    assert!(
        msg.contains("device.toml") && msg.contains(expected),
        "{msg}"
    );
}

#[test]
fn named_switches_preserve_parallel_edges_and_source_identities() {
    let other = r#"
[[switches]]
name = "inverse"
from = "east"
to = "south"
delay_ps = 81
invert = true
writes = [{bit=7, value=false}]
"#;
    for text in [
        format!("{DEVICE}{other}"),
        DEVICE.replacen("[[switches]]", &format!("{other}\n[[switches]]"), 1),
    ] {
        let d = compile(&text).unwrap();
        assert_eq!(d.device.schema, 2);
        assert_eq!(d.bindings["revision"], "named-r1");
        assert_eq!(
            d.bindings["modes"]["lookup"]["ports"],
            json!({"I0":"low","I1":"high","O":"z"})
        );
        assert_eq!(d.bindings["sites"][2]["name"], "cell");
        assert!(d.bindings["sites"][2]["line"].as_u64().unwrap() > 1);
        assert_eq!(
            d.device.sites[2].params,
            [vec![1], vec![3], vec![5], vec![7]]
        );
        let records = d.bindings["switches"].as_array().unwrap();
        for (name, invert, delay, write) in [("a", false, 7, 9), ("inverse", true, 81, 14)] {
            let entry = records.iter().find(|e| e["name"] == name).unwrap();
            assert_eq!(entry["from"], 0);
            let edge = d.graph.edges[0][entry["index"].as_u64().unwrap() as usize];
            assert_eq!((edge.to, edge.invert, edge.delay_ps), (2, invert, delay));
            assert_eq!(d.graph.settings(edge), [write]);
        }
        reject(&text.replace("inverse", "a"), "duplicate switch");
    }
}

#[test]
fn local_functions_select_physical_rows_instead_of_trusting_mode_names() {
    let split = r#"nodes = [
        {name="f",op="mux",select="high",low="lower",high="flipped"},
        {name="flipped",op="not",input="upper"},
        {name="upper",op="table",address=["low"],start=2},
        {name="lower",op="table",address=["low"],start=0}
    ]"#;
    let text = DEVICE.replace(TABLE, split);
    let d = compile(&text).unwrap();
    assert_eq!(
        d.device.sites[2].params,
        [vec![1], vec![3], vec![4], vec![6]]
    );
    reject(&text.replace("high=\"flipped\"", "high=\"f\""), "cycle");
    reject(
        &text.replace("select=\"high\"", "select=\"upper\""),
        "depends on configuration",
    );
    let alias = text.replace("start=2", "start=1");
    reject(&alias, "aliased parameter");
    reject(&alias.replace("high=\"flipped\"", "high=\"f\""), "cycle");
    let bad_base = alias.replace("base = 0", "base = 4294967295");
    let err = compile(&bad_base).unwrap_err();
    assert!(err.contains("aliased parameter offset 1"), "{err}");
    assert!(!err.contains("configuration bit"), "{err}");
    let scrambled = DEVICE.replace(
        TABLE,
        r#"nodes = [
        {name="f",op="table",address=["bit","high"],start=0},
        {name="bit",op="xor",left="high",right="low"}
    ]"#,
    );
    assert_eq!(
        compile(&scrambled).unwrap().device.sites[2].params,
        [vec![1], vec![3], vec![7], vec![5]]
    );
}

#[test]
fn mixed_tables_use_their_own_arity_and_high_address_bit() {
    let text = r#"
schema=2
part="island"
package="bare"
revision="r1"
bits=520
wires=["a","b","c","d","e","f","g","h","i","j","k"]
resources=["p","q"]
[recipe]
order="msb"
crc="ccitt_false"
frames=[{source=[0,65]}]
[modes.narrow]
role="logic"
inputs=["a"]
output="out"
result="x"
nodes=[{name="x",op="table",address=["a"],start=0}]
[modes.wide]
role="logic"
inputs=["a","b","c","d","e","f","g","h","i"]
output="out"
result="y"
nodes=[
    {name="lo",op="table",address=["i","b","c","d","e","f","g","h"],start=0},
    {name="hi",op="table",address=["i","b","c","d","e","f","g","h"],start=256},
    {name="y",op="mux",select="a",low="lo",high="hi"}
]
[[sites]]
name="one"
mode="narrow"
resources=["p"]
x=1
y=2
base=512
pins={a="a",out="k"}
[[sites]]
name="nine"
mode="wide"
resources=["q"]
x=1
y=2
base=0
pins={a="a",b="b",c="c",d="d",e="e",f="f",g="g",h="h",i="i",out="j"}
"#;
    let d = compile(text).unwrap().device;
    assert_eq!(d.lut_inputs, 9);
    assert_eq!(d.sites[0].params, [vec![1025], vec![1027]]);
    assert_eq!(d.sites[1].params.len(), 512);
    for row in 0..512 {
        let address = (row & 254) | ((row & 1) << 8) | ((row & 256) >> 8);
        assert_eq!(d.sites[1].params[row], [2 * address as u32 + 1]);
    }
    let inputs: Vec<_> = (0..65).map(|i| format!("x{i}")).collect();
    reject(
        &text.replace("inputs=[\"a\"]", &format!("inputs={}", json!(inputs))),
        "row budget",
    );
    reject(&text.replace("start=256", "start=255"), "aliased parameter");
}

#[test]
fn fixed_functions_clock_and_register_roles_do_not_need_a_lut() {
    let text = r#"
schema=2
part="gates"
package="three"
revision="r1"
bits=8
wires=["u","v","w","r","s"]
resources=["port","reg","gate"]
timing_source="example"
[recipe]
order="lsb"
crc="x25"
frames=[{source=[0,1]}]
[modes.clock]
role="fixed"
inputs=["tick","clk"]
output="q"
truth="0001"
[modes.feed]
role="clock"
output="data"
[modes.cell]
role="register"
input="CLK"
clock="Q"
output="D"
edge="rising"
arcs=[
    {kind="setup",from="CLK",to="Q",delay_ps=-3},
    {kind="tcq",from="Q",to="D",delay_ps=21}
]
[[sites]]
name="a"
mode="clock"
x=0
y=0
resources=["gate"]
pins={tick="u",clk="v",q="w"}
[[sites]]
name="b"
mode="feed"
x=1
y=0
resources=["port"]
pad="9"
pins={data="r"}
[[sites]]
name="c"
mode="cell"
x=2
y=0
resources=["reg"]
pins={CLK="w",Q="r",D="s"}
"#;
    let d = compile(text).unwrap().device;
    assert_eq!(d.lut_inputs, 0);
    assert_eq!(d.sites[0].kind, "truth:0001");
    assert!(d.sites[0].params.is_empty());
    assert_eq!(d.sites[1].kind, "clock");
    assert_eq!(d.sites[2].kind, "dff");
    assert_eq!(d.sites[2].pins["CLK"], 3);
    assert_eq!(d.timing.cells["dff"].setup["D"], -3);
    assert_eq!(d.timing.cells["dff"].tcq["Q"], 21);
    assert_eq!(
        compile(&text.replace("0001", "0010")).unwrap().device.sites[0].kind,
        "truth:0010"
    );
    for value in ["0x01", "001"] {
        reject(&text.replace("0001", value), "4 binary rows");
    }
    let falling = compile(&text.replace("rising", "falling")).unwrap().device;
    assert_eq!(falling.sites[2].kind, "dff_falling");
    assert_eq!(falling.timing.cells["dff_falling"].setup["D"], -3);
    reject(&text.replace("rising", "both"), "edge");
    reject(&text.replace("to=\"Q\"", "to=\"D\""), "timing role");
    reject(&text.replace("role=\"clock\"", ""), "role");
}

#[test]
fn preserve_distinct_mode_timing_and_resource_claims() {
    let text = format!("pools={{track=2}}\nregions=[\"upper\"]\n{DEVICE}")
        .replace(
            "base = 0",
            "base = 0\nregion=\"upper\"\nclaims={track=1}\nshare=\"trunk\"",
        )
        .replace(
            "name = \"q\"",
            "name = \"q\"\nclaims={track=1}\nshare=\"trunk\"",
        );
    let text = format!(
        r#"{text}
[modes.other]
role="input"
output="z"
arcs=[{{kind="comb",from="PAD",to="z",delay_ps=12}}]
[[sites]]
name="replacement"
mode="other"
x=0
y=0
resources=["a_pad"]
pad="1"
pins={{z="east"}}
"#
    );
    let d = compile(&text).unwrap();
    assert!(!d.device.timing.cells.contains_key("input"));
    assert_eq!(
        d.bindings["modes"]["read"]["timing"]["comb"]["PAD"]["O"],
        11
    );
    assert_eq!(
        d.bindings["modes"]["other"]["timing"]["comb"]["PAD"]["O"],
        12
    );
    assert_eq!(d.bindings["sites"][2]["claims"]["track"], 1);
    assert_eq!(d.bindings["switches"][2]["share"], "trunk");
    let scenarios = format!(
        r#"{text}
[scenarios]
source="fixture"
hold_scale_ps=1
pulse_scale_ps=1
[scenarios.corners.slow]
switches={{a=[6,8]}}
[scenarios.corners.slow.cells.lookup.comb]
low={{z=[16,18]}}
"#
    );
    let d = compile(&scenarios).unwrap();
    assert_eq!(
        d.bindings["scenarios"]["corners"]["slow"]["switches"]["a"],
        json!([6, 8])
    );
    reject(
        &scenarios.replace("a=[6,8]", "unknown=[6,8]"),
        "unknown timing switch",
    );
    reject(
        &scenarios.replace("low={z=", "I0={z="),
        "invalid combinational source",
    );
    reject(
        &text.replacen("track=1", "track=2", 1),
        "incompatible claims",
    );
    reject(&text.replace("track=1", "track=3"), "capacity");
    reject(
        &text.replace("region=\"upper\"", "region=\"other\""),
        "unknown region",
    );
}

#[test]
fn reject_incomplete_fields_before_using_a_design_or_seed() {
    let cases = [
        ("schema = 2", "schema = 1", "schema 2"),
        ("bits = 8", "bits = 8\nbits = 8", "duplicate"),
        ("[\"logic\",", "[\"new_operation\",", "required capability"),
        ("offsets =", "offests =", "offests"),
        ("0, 2, 1, 3", "0, 1, 1, 3", "aliased parameter"),
        ("0, 2, 1, 3", "0, 1, 2", "4 offsets"),
        ("base = 0", "base = 4294967295", "out of range"),
        (
            "base = 0",
            "base = 0\nwrites=[{bit=2,value=true}]",
            "aliased parameter",
        ),
        ("high = \"north\",", "", "missing pin"),
        ("low = \"south\"", "low = \"missing\"", "unknown wire"),
        ("bit = 5", "bit = 8", "out of range"),
        ("source = [0, 1]", "source = [1, 1]", "recipe"),
        (
            "role = \"input\"",
            "program = \"exec\"\nrole = \"input\"",
            "program",
        ),
    ];
    for (from, to, error) in cases {
        reject(&DEVICE.replace(from, to), error);
    }
    reject(DEVICE.trim_end().strip_suffix(']').unwrap(), "device.toml");
    assert!(compile(DEVICE).is_ok());
}

#[test]
fn image_bytes_recover_the_asymmetric_function_after_edit_and_restore() {
    let root = std::env::temp_dir().join(format!("xumi-named-{}", std::process::id()));
    fs::create_dir(&root).unwrap();
    fs::create_dir(root.join("part")).unwrap();
    let run =
        |device: &str, expression: &str, pins: &str, out: &str, expected: Result<u8, &str>| {
            fs::write(root.join("part/device.toml"), device).unwrap();
            fs::write(root.join("demo.xum"), TOP.replace("a ^ b", expression)).unwrap();
            fs::write(root.join("pins.json"), pins).unwrap();
            let result = Command::new(env!("CARGO_BIN_EXE_xumi"))
                .current_dir(&root)
                .args([
                    "implement",
                    "demo.xum",
                    "--device-data",
                    "part",
                    "--pins",
                    "pins.json",
                    "--out",
                    out,
                ])
                .output()
                .unwrap();
            let error = String::from_utf8_lossy(&result.stderr);
            assert_eq!(result.status.success(), expected.is_ok(), "{error}");
            let bundle = root.join(out);
            match expected {
                Err(message) => {
                    assert!(error.contains(message), "{error}");
                    assert!(!bundle.exists());
                }
                Ok(byte) => {
                    let report: Value = serde_json::from_slice(&result.stdout).unwrap();
                    let paths = report["timing_analysis"]["paths"].as_array().unwrap();
                    let mut delays: Vec<_> = paths
                        .iter()
                        .map(|p| p["delay_ps"].as_i64().unwrap())
                        .collect();
                    delays.sort_unstable();
                    assert_eq!(delays, [55, 57]);
                    let image = fs::read(bundle.join("image.bit")).unwrap();
                    assert_eq!(image, [byte]);
                    // Switches and frame ordering come from the physical diagram.
                    assert_eq!(image[0] & 0x0f, 0x0e);
                    for a in 0..=1 {
                        for b in 0..=1 {
                            let index = if out == "swap" { 2 * a + b } else { a + 2 * b };
                            let q = (image[0] >> (7 - index)) & 1;
                            let expected = match expression {
                                "a ^ b" => a ^ b,
                                "a & b" => a & b,
                                "a & !b" => a & (1 - b),
                                _ => unreachable!(),
                            };
                            assert_eq!(q, expected, "{out}: a={a}, b={b}");
                        }
                    }
                }
            }
        };
    run(DEVICE, "a ^ b", PINS, "first", Ok(0x6e));
    run(DEVICE, "a & b", PINS, "change", Ok(0x1e));
    run(DEVICE, "a ^ b", PINS, "restore", Ok(0x6e));
    run(DEVICE, "a & !b", PINS, "asymmetric", Ok(0x4e));
    let renamed = DEVICE
        .replace("lookup", "turn")
        .replace("high", "lane_A")
        .replace("low", "lane_B");
    run(&renamed, "a & !b", PINS, "rename", Ok(0x4e));
    let swap = DEVICE.replace("[\"high\", \"low\"]", "[\"low\", \"high\"]");
    run(&swap, "a & !b", PINS, "swap", Ok(0x2e));
    run(
        DEVICE,
        "a ^ b",
        &PINS.replace("three", "other"),
        "retry",
        Err("part/package mismatch"),
    );
    run(
        &DEVICE.replace("0, 2, 1, 3", "0, 2, 2, 3"),
        "a ^ b",
        PINS,
        "retry",
        Err("aliased parameter"),
    );
    run(
        &DEVICE.replace("bit = 5, value = true", "bit = 4, value = false"),
        "a ^ b",
        PINS,
        "retry",
        Err("E_IMPLEMENT"),
    );
    run(DEVICE, "a ^ b", PINS, "retry", Ok(0x6e));
    fs::remove_dir_all(root).unwrap();
}

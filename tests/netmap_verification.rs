use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::project::{Build, Project};
use xumi::SavedMap;

const INPUT: &str = "源\\\"unit.xum";
const XOR: &str = "module X(in a:uint[3], in b:uint[3], out q:uint[3]) { drive q = a ^ b }";

fn build(text: &str) -> Build {
    Project::default()
        .build(
            &BTreeMap::from([(INPUT.into(), text.into())]),
            INPUT,
            &Default::default(),
        )
        .unwrap()
}

fn rejected(build: &Build, map: &Value) {
    let borrowed = build.verify_netmap(map, true).unwrap_err();
    let owned = SavedMap::parse(&map.to_string())
        .unwrap()
        .verify(build, true, false)
        .unwrap_err();
    assert_eq!(borrowed.code, "E_STALE_MAP");
    assert_eq!(borrowed.code, owned.code);
    assert_eq!(borrowed.message, owned.message);
    assert_eq!(borrowed.source, owned.source);
    assert_eq!(borrowed.at, owned.at);
    let generated = build.netmap_with_outputs(true, &[]).unwrap();
    let checked = generated
        .verify(SavedMap::parse(&map.to_string()).unwrap())
        .unwrap_err();
    assert_eq!(checked.code, borrowed.code);
    assert_eq!(checked.message, borrowed.message);
    assert_eq!(checked.at, borrowed.at);
}

#[test]
fn one_dialect_never_satisfies_a_dual_map_contract() {
    let project = build(XOR);
    let (_, mut single) = project.rtl_with_map("v", true, false).unwrap();
    assert_eq!(
        project
            .verify_rtl_map(&single, true, false)
            .unwrap_err()
            .code,
        "E_STALE_MAP"
    );
    single["format"] = "xumi-rtl-map-v1".into();
    single.as_object_mut().unwrap().remove("target");
    let saved = SavedMap::parse(&single.to_string()).unwrap();
    assert_eq!(
        saved.verify(&project, true, false).unwrap_err().code,
        "E_STALE_MAP"
    );
}

#[test]
fn compact_serialization_matches_full_json_with_empty_and_large_trace_tables() {
    for text in [
        "module Pass(in x:bit, out y:bit) { drive y = x }",
        XOR,
        include_str!("../examples/storage/ram.xum"),
    ] {
        let project = build(text);
        for comments in [true, false] {
            let map = project.netmap(comments).unwrap();
            let raw = project.netmap_text(comments).unwrap();
            assert_eq!(raw, serde_json::to_string_pretty(&map).unwrap() + "\n");
            assert_eq!(
                project.netmap_json(comments).unwrap().get(),
                map.to_string()
            );
            project.verify_netmap(&map, comments).unwrap();
            SavedMap::parse(&raw)
                .unwrap()
                .verify(&project, comments, false)
                .unwrap();
        }
    }
}

#[test]
fn library_rejects_simulation_for_direct_maps_before_freshness_checks() {
    let project = build(XOR);
    for comments in [true, false] {
        let mut map = project.netmap(comments).unwrap();
        for stale in [false, true] {
            if stale {
                map["top"] = "changed".into();
            }
            let saved = SavedMap::parse(&map.to_string()).unwrap();
            assert!(saved.direct());
            let err = saved.verify(&project, comments, true).unwrap_err();
            assert_eq!(err.code, "E_TARGET");
            assert_eq!(err.source.as_deref(), Some(INPUT));
            assert_eq!(err.at, project.root().design.at);
            assert_eq!(err.message, "--sim-rtl does not apply to netmap");
        }
        for simulation in [false, true] {
            let rtl = project.rtl_map(comments, simulation).unwrap();
            let raw = rtl.to_string();
            let saved = SavedMap::parse(&raw).unwrap();
            assert!(!saved.direct());
            saved.verify(&project, comments, simulation).unwrap();
            let before = project
                .verify_rtl_map(&rtl, comments, !simulation)
                .unwrap_err();
            let after = SavedMap::parse(&raw)
                .unwrap()
                .verify(&project, comments, !simulation)
                .unwrap_err();
            assert_eq!(before.code, "E_STALE_MAP");
            assert_eq!(before.code, after.code);
            assert_eq!(before.message, after.message);
        }
    }
}

#[test]
fn external_arrays_and_missing_or_extra_keys_never_equal_packed_rows() {
    let project = build(XOR);
    let good = project.netmap(true).unwrap();
    for target in ["rtlil", "gates"] {
        for (table, a, b) in [("cells", "type", "output"), ("wires", "msb", "lsb")] {
            let rows = good["definitions"]["X"]["netlists"][target][table]
                .as_object()
                .unwrap();
            let (name, row) = rows.iter().next().unwrap();
            let loc = &row["source"];
            let packed = json!([
                row["line"],
                row[a],
                row[b],
                loc["line"],
                loc["column"],
                loc["end_column"]
            ]);
            for fake in [packed, Value::Null, Value::Bool(true)] {
                let mut map = good.clone();
                map["definitions"]["X"]["netlists"][target][table][name] = fake;
                rejected(&project, &map);
            }

            let mut map = good.clone();
            let slot = &mut map["definitions"]["X"]["netlists"][target][table][name];
            let moved = slot["source"]
                .as_object_mut()
                .unwrap()
                .remove("column")
                .unwrap();
            slot["source"]["other"] = moved;
            rejected(&project, &map);

            let mut map = good.clone();
            let altered = map["definitions"]["X"]["netlists"][target][table]
                .as_object_mut()
                .unwrap();
            let moved = altered.remove(name).unwrap();
            altered.insert("unrelated".into(), moved);
            rejected(&project, &map);

            let mut map = good.clone();
            map["definitions"]["X"]["netlists"][target][table][name]["extra"] = true.into();
            rejected(&project, &map);
        }
        let mut map = good.clone();
        map["definitions"]["X"]["netlists"][target] = Value::Null;
        rejected(&project, &map);
        map["definitions"]["X"]["netlists"]
            .as_object_mut()
            .unwrap()
            .remove(target);
        rejected(&project, &map);
    }
    SavedMap::parse(&good.to_string())
        .unwrap()
        .verify(&project, true, false)
        .unwrap();
}

#[test]
fn trace_keys_support_escapes_and_strict_parsing_precedes_stale_rows() {
    let project = build(XOR);
    let raw = project.netmap(true).unwrap().to_string();
    let escaped = raw
        .replace(r#""cells""#, r#""\u0063ells""#)
        .replace(r#""line""#, r#""\u006cine""#);
    assert_ne!(raw, escaped);
    SavedMap::parse(&escaped)
        .unwrap()
        .verify(&project, true, false)
        .unwrap();

    let broken = r#"{"definitions":{"X":{"netlists":{"gates":{"cells":{"bad":[],"next":{"line":0,"\u006cine":1}}}}}}}"#;
    let duplicate = SavedMap::parse(broken).err().unwrap().to_string();
    assert!(
        duplicate.starts_with(r#"duplicate key "line" at line 1 column "#),
        "{duplicate}"
    );
    let syntax = SavedMap::parse(&format!("{broken} !"))
        .err()
        .unwrap()
        .to_string();
    assert!(syntax.starts_with("trailing characters"), "{syntax}");
}

// Compiled only in separate test trees. No environment variables or hooks in the measured binaries.
use crate::project::Project;
use crate::SavedMap;
use serde_json::{json, Value};
use std::cell::Cell;
use std::collections::BTreeMap;
use std::panic::{catch_unwind, AssertUnwindSafe};

type Mutation = (&'static str, &'static str, u8);
thread_local! {
    static FAULT: Cell<Option<Mutation>> = const { Cell::new(None) };
}

pub(super) fn drift(target: &str, table: &str, mut row: Value) -> Value {
    let Some((wanted, kind, mutation)) = FAULT.get() else {
        return row;
    };
    if target != wanted || table != kind {
        return row;
    }
    match mutation {
        0 => row["future"] = json!(1),
        1 => {
            row["source"].as_object_mut().unwrap().remove("column");
        }
        2 => row = Value::Null,
        3 => row = json!([1, 2, 3, 4, 5, 6]),
        _ => unreachable!(),
    }
    row
}

#[test]
fn guard_generator_schema_fails_closed_and_recovers() {
    let src = "module X(in a:uint[3], in b:uint[3], out q:uint[3]) { drive q = a ^ b }";
    let build = Project::default()
        .build(
            &BTreeMap::from([("Unit.xdl".into(), src.into())]),
            "Unit.xdl",
            &Default::default(),
        )
        .unwrap();
    let original = build.netmap(true).unwrap();
    let verify = |map: &Value| {
        SavedMap::parse(&map.to_string())
            .unwrap()
            .verify(&build, true, false)
    };
    let (mut panics, mut rejected, mut recovered) = (0, 0, 0);
    for target in ["rtlil", "gates"] {
        for table in ["wires", "cells"] {
            for mutation in 0..4 {
                for corrupt_input in [false, true] {
                    let mut saved = original.clone();
                    let rows = saved["definitions"]["X"]["netlists"][target][table]
                        .as_object_mut()
                        .unwrap();
                    assert!(!rows.is_empty());
                    if corrupt_input {
                        for row in rows.values_mut() {
                            *row = Value::Null;
                        }
                    }
                    FAULT.set(Some((target, table, mutation)));
                    let result = catch_unwind(AssertUnwindSafe(|| verify(&saved)));
                    FAULT.set(None);
                    match result {
                        Ok(Err(e)) => {
                            assert_eq!(e.code, "E_TARGET");
                            assert_eq!(e.source.as_deref(), Some("Unit.xdl"));
                            assert_eq!(e.at.line, 1);
                            assert!(e.message.starts_with(&format!(
                                "incompatible generated {target} {table} trace for "
                            )));
                            rejected += 1;
                        }
                        Ok(Ok(())) => panic!("malformed generated trace accepted"),
                        Err(payload) => {
                            let text = payload
                                .downcast_ref::<String>()
                                .map(String::as_str)
                                .or_else(|| payload.downcast_ref::<&str>().copied());
                            assert_eq!(text, Some("generated trace row must match its schema"));
                            panics += 1;
                        }
                    }
                    verify(&original).unwrap();
                    recovered += 1;
                }
            }
        }
    }
    println!("GUARD panics={panics} rejected={rejected} recovered={recovered}");
    assert_eq!((panics, rejected, recovered), (0, 32, 32));
}

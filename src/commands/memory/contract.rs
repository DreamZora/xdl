//! Compare logical intent by expanded path. A missing design object differs
//! from an unreviewed additional bank, even when the inventory size matches.
use serde_json::{json, Value};
use std::collections::BTreeMap;

fn inventory(input: &Value) -> Result<BTreeMap<&str, &Value>, String> {
    let object = input.as_object().ok_or("expected a contract object")?;
    if object.len() != 3 || input["format"] != "xumi-memory-contract-v1" {
        return Err("expected format xumi-memory-contract-v1, top and banks".into());
    }
    let top = input["top"]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or("missing top")?;
    let mut banks = BTreeMap::new();
    for (i, bank) in input["banks"]
        .as_array()
        .ok_or("expected banks array")?
        .iter()
        .enumerate()
    {
        let path = bank["path"]
            .as_str()
            .filter(|p| {
                p.split_once('.')
                    .is_some_and(|(owner, name)| owner == top && !name.is_empty())
            })
            .ok_or_else(|| format!("banks[{i}]: expected a full path below {top}"))?;
        if !bank
            .as_object()
            .is_some_and(|o| o.len() == 6 && o.contains_key("write"))
            || !bank["depth"].as_u64().is_some_and(|n| n > 0)
            || !bank["width"].as_u64().is_some_and(|n| n > 0)
            || !bank["word"]["type"].is_string()
            || !bank["read"].is_object()
            || !(bank["write"].is_null() || bank["write"].is_object())
        {
            return Err(format!(
                "{path}: expected path, depth, width, word, read and write"
            ));
        }
        if banks.insert(path, bank).is_some() {
            return Err(format!("duplicate bank path: {path}"));
        }
    }
    Ok(banks)
}

pub(super) fn compare(report: &Value, file: &str) -> Result<(Value, u8), String> {
    let text = crate::read_source(file)?;
    let input = xumi::strict_json(&text).map_err(|e| format!("{file}: E_MEMORY_CONTRACT: {e}"))?;
    let mut expected = inventory(&input).map_err(|e| format!("{file}: E_MEMORY_CONTRACT: {e}"))?;
    let mut uncovered = Vec::new();
    let mut differences = Vec::new();
    let mut checked = 0;
    if input["top"] != report["top"] {
        differences.push(json!({"field":"top", "expected":input["top"], "actual":report["top"]}));
    }
    for bank in report["banks"].as_array().unwrap() {
        let path = bank["path"].as_str().unwrap();
        let Some(intent) = expected.remove(path) else {
            uncovered.push(path);
            continue;
        };
        checked += 1;
        // Compare each field as a whole, including the complete nested
        // layout and reset binding. Source lines are locations, not identity.
        for field in ["depth", "width", "word", "read", "write"] {
            let mut actual = bank[field].clone();
            let mut line = &bank["line"];
            if matches!(field, "read" | "write") && !actual.is_null() {
                line = &bank[field]["line"];
                actual.as_object_mut().unwrap().remove("line");
            }
            if intent[field] != actual {
                differences.push(json!({"path":path, "source":bank["source"], "line":line,
                    "field":field, "expected":intent[field], "actual":actual}));
            }
        }
    }
    let (status, code) = if !differences.is_empty() || !expected.is_empty() {
        ("mismatch", 2)
    } else if !uncovered.is_empty() {
        ("incomplete", 3)
    } else {
        ("matched", 0)
    };
    Ok((
        json!({"format":"xumi-memory-check-v1","scope":"logical","top":report["top"],
        "status":status,"checked":checked,"missing":expected.into_keys().collect::<Vec<_>>(),
        "uncovered":uncovered,"differences":differences}),
        code,
    ))
}

//! V2 consumes a trusted schema-2 extension task. The caller supplies the
//! contract, never executable commands or artifact names from the receipt.
use super::{contract::Joint, decode, digest, read, Fields};
use serde_json::Value;
use std::{
    collections::BTreeMap,
    path::{Component, Path},
};

pub(super) fn artifacts(
    receipt: &Path,
    spec: &Joint,
    inputs: &mut Fields<String>,
) -> Result<BTreeMap<&'static str, Vec<u8>>, String> {
    let task: Value = decode("task", &read(receipt)?)?;
    let package = spec.task.split_once(':').ok_or("invalid task id")?.0;
    if task["format"] != "xumi-task-v1"
        || task["task"] != spec.task
        || task["lock"]["packages"][package]["files"][&spec.contract] != inputs["contract"]
    {
        return Err("task or locked coverage contract mismatch".into());
    }
    let dir = receipt
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."))
        .canonicalize()
        .map_err(|e| e.to_string())?;
    let steps = task["steps"].as_array().ok_or("missing task steps")?;
    let mut raw = BTreeMap::new();
    for (key, name) in [
        ("netlist", &spec.netlist),
        ("mapping", &spec.mapping),
        ("source", &spec.source),
        ("routed", &spec.routed),
        ("report", &spec.report),
        ("sdf", &spec.sdf),
    ] {
        let path = Path::new(name);
        if path.as_os_str().is_empty()
            || !path.components().all(|c| matches!(c, Component::Normal(_)))
        {
            return Err(format!("invalid {key} task path"));
        }
        let path = dir.join(path);
        if path.canonicalize().ok().as_ref() != Some(&path) || !path.is_file() {
            return Err(format!("missing or redirected task output {name}"));
        }
        let data = read(&path)?;
        let id = digest(&data);
        let mut witnesses = steps.iter().filter_map(|step| step["outputs"].get(name));
        if witnesses.next().and_then(Value::as_str) != Some(&id) || witnesses.next().is_some() {
            return Err(format!("task receipt does not bind {name}"));
        }
        inputs.insert(key.to_owned(), id);
        raw.insert(key, data);
    }
    Ok(raw)
}

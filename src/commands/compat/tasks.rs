//! The task interface is determined by the checked recipe. Do not run a
//! tool, expand a caller's filesystem paths, or infer trust from a lock.
use super::{failure, Result};
use crate::extensions::tasks::Task;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

fn conflict(message: impl std::fmt::Display) -> Value {
    failure("E_COMPAT", message)
}

pub(super) fn interface(task: &Task) -> Result<Value> {
    let products: BTreeSet<_> = task.steps.iter().flat_map(|s| s.products()).collect();
    let mut result = json!({
        "alias":task.alias, "references":task.references().map_err(conflict)?, "outputs":products,
        "transient":task.transient, "inputs":task.sha256, "defaults":task.defaults,
        "identifiers":task.identifiers, "optional":task.optional_inputs.keys().collect::<Vec<_>>(),
        "parameters":task.steps.iter().any(|s| s.parameters),
        "libraries":task.steps.iter().any(|s| s.libraries), "data":task.data
    });
    if let Some(profile) = &task.physical {
        result["physical"] = profile.clone().into();
    }
    Ok(result)
}

fn exports(build: &Value) -> Result<BTreeMap<String, Value>> {
    let mut public = BTreeMap::new();
    let Some(lock) = build.get("extensions") else {
        return Ok(public);
    };
    let dir = Path::new(build["design"]["lockfile"].as_str().unwrap())
        .parent()
        .unwrap();
    let packages = &lock["packages"];
    let names = lock["roots"]
        .as_object()
        .unwrap()
        .values()
        .map(|v| v.as_str().unwrap())
        .collect::<BTreeSet<_>>();
    let dirs = names
        .iter()
        .map(|name| {
            dir.join(packages[*name]["path"].as_str().unwrap())
                .display()
                .to_string()
        })
        .collect::<Vec<_>>();
    if let Some(registry) =
        crate::extensions::load(&dirs, &mut BTreeMap::new()).map_err(conflict)?
    {
        for name in names {
            for id in packages[name]["tasks"].as_array().into_iter().flatten() {
                let key = format!("{name}:{}", id.as_str().unwrap());
                let task = registry.task(&key).map_err(conflict)?.task;
                if let Some(alias) = &task.alias {
                    registry.task(alias).map_err(conflict)?;
                }
                public.insert(key, interface(task)?);
            }
        }
    }
    Ok(public)
}

pub(super) fn compare(previous: &Value, candidate: &Value) -> Result<()> {
    let next = exports(candidate)?;
    for (name, abi) in exports(previous)? {
        let new = next
            .get(&name)
            .ok_or_else(|| conflict(format!("missing public task {name}")))?;
        if let Some(field) = abi.as_object().unwrap().keys().find(|k| abi[*k] != new[*k]) {
            return Err(conflict(format!("changed {name} task interface: {field}")));
        }
    }
    Ok(())
}

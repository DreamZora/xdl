//! Install only the declared, locked input closure. Keep the old closure
//! beside the new one so a rollback switches sources and lock together.
use super::{failure, invalid, locked, Checked, Result, FORMAT};
use crate::extensions::output::Staging;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::fs;
use std::path::{Component, Path, PathBuf};

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Receipt {
    format: String,
    manifest: PathBuf,
    events: bool,
    previous_inputs: Value,
    candidate_inputs: Value,
}

fn output(e: impl std::fmt::Display) -> Value {
    failure("E_OUTPUT", e)
}
fn input(e: impl std::fmt::Display) -> Value {
    failure("E_INPUT", e)
}
fn incompatible(e: impl std::fmt::Display) -> Value {
    failure("E_COMPAT", e)
}

fn entry(manifest: &Path) -> Result<()> {
    if manifest.extension().is_some_and(|ext| ext == "toml")
        && manifest
            .components()
            .all(|c| matches!(c, Component::Normal(_)))
    {
        Ok(())
    } else {
        Err(invalid(
            "expected a relative .toml manifest without parent components",
        ))
    }
}

fn directory(path: &Path) -> Result<PathBuf> {
    if !path.symlink_metadata().map_err(input)?.is_dir() {
        return Err(input(format!(
            "expected a directory, not a link: {}",
            path.display()
        )));
    }
    path.canonicalize().map_err(input)
}

fn local(path: &Path, root: &Path) -> Result<PathBuf> {
    let normalized = crate::source_key(path);
    let relative = normalized.strip_prefix(root).map_err(|_| {
        input(format!(
            "input {} is outside the selected root {}",
            normalized.display(),
            root.display()
        ))
    })?;
    if normalized.canonicalize().map_err(input)? != normalized {
        return Err(input(format!(
            "indirect migration input {}",
            path.display()
        )));
    }
    Ok(relative.to_owned())
}

// Never enumerate or recursively copy the user's directory. Inputs are
// paths reported by the native project resolver, not paths from the receipt.
fn snapshot(root: &Path, manifest: &Path, events: bool, dest: &Path) -> Result<Checked> {
    let root = directory(root)?;
    let path = root.join(manifest);
    local(&path, &root)?;
    let lock = local(&path.with_extension("lock"), &root)?;
    let base = path.parent().unwrap();
    let build = locked(&path, events)?;
    let mut files = BTreeSet::from([lock]);
    for unit in build
        .reports()
        .flat_map(|report| report["inputs"].as_object().unwrap().values())
    {
        for name in unit["sha256"].as_object().unwrap().keys() {
            files.insert(local(&base.join(name), &root)?);
        }
        // An explicitly configured, currently unused root still has to exist.
        for dir in unit["library_roots"].as_array().into_iter().flatten() {
            let dir = local(&base.join(dir.as_str().unwrap()), &root)?;
            fs::create_dir_all(dest.join(dir)).map_err(output)?;
        }
    }
    for file in files {
        let copy = dest.join(&file);
        fs::create_dir_all(copy.parent().unwrap()).map_err(output)?;
        fs::copy(root.join(file), copy).map_err(output)?;
    }
    let copy = locked(&dest.join(manifest), events)?;
    if copy.configs.keys().ne(build.configs.keys())
        || copy.reports().zip(build.reports()).any(|(copied, source)| {
            ["inputs", "lock", "units"]
                .iter()
                .any(|&key| copied[key] != source[key])
        })
    {
        return Err(failure(
            "E_CHANGED",
            format!("{} changed while relocating", path.display()),
        ));
    }
    Ok(copy)
}

fn root(build: &Value) -> &Value {
    &build["units"][build["unit"].as_str().unwrap()]
}

// A source move may change all line numbers. Keep the actual declaration
// order, span-independent endpoint identity, signedness and packed layouts.
fn interface(build: &Value) -> Value {
    let mut signature = root(build)["signature"].clone();
    let mut pins = vec![];
    for direction in ["inputs", "outputs"] {
        for (name, pin) in signature[direction].as_object().unwrap() {
            let at = &pin["at"];
            let field = &signature["interface_pins"][name]["field_at"];
            let pos = |at: &Value| (at["line"].as_u64(), at["column"].as_u64());
            pins.push((pos(at), pos(field), name.clone()));
        }
    }
    pins.sort();
    signature["port_order"] = json!(pins
        .into_iter()
        .map(|(_, _, name)| name)
        .collect::<Vec<_>>());
    signature.as_object_mut().unwrap().remove("source");
    for field in [
        "inputs",
        "outputs",
        "domains",
        "interface_pins",
        "type_constraints",
    ] {
        if let Some(group) = signature.get_mut(field) {
            for entry in group.as_object_mut().unwrap().values_mut() {
                let metadata = entry.as_object_mut().unwrap();
                for key in ["at", "field_at", "type_at"] {
                    metadata.remove(key);
                }
            }
        }
    }
    if let Some(latch) = signature["latch"].as_object_mut() {
        latch.remove("at");
    }
    for clause in signature["constraints"].as_array_mut().unwrap() {
        clause.as_object_mut().unwrap().remove("at");
    }
    signature
}

fn compare(previous: &Value, candidate: &Value) -> Result<()> {
    let old = interface(previous);
    let new = interface(candidate);
    if previous["unit"] != candidate["unit"] || old != new {
        let changed = old
            .as_object()
            .unwrap()
            .keys()
            .chain(new.as_object().unwrap().keys())
            .find(|key| old[*key] != new[*key])
            .map(String::as_str)
            .unwrap_or("unit");
        return Err(incompatible(format!(
            "public project interface changed: {changed}"
        )));
    }
    let tests = previous["design"]["tests"].as_object().unwrap();
    if tests.is_empty()
        || !root(previous)["traces"]
            .as_object()
            .unwrap()
            .values()
            .any(|t| t["checked"] != 0)
    {
        return Err(incompatible(
            "migration requires checked top-level stimulus",
        ));
    }
    for (name, source) in tests {
        let new = candidate["design"]["tests"][name]
            .as_str()
            .ok_or_else(|| incompatible(format!("missing top-level test {name}")))?;
        if fs::read(source.as_str().unwrap()).map_err(input)? != fs::read(new).map_err(input)?
            || root(previous)["traces"][name] != root(candidate)["traces"][name]
        {
            return Err(incompatible(format!(
                "changed stimulus or observation for {name}"
            )));
        }
    }
    Ok(())
}

pub(super) fn migrate(mut args: impl Iterator<Item = String>) -> Result<Value> {
    let mut path = || {
        args.next()
            .map(PathBuf::from)
            .ok_or_else(|| invalid(super::HELP))
    };
    let old = path()?;
    let new = path()?;
    let manifest = path()?;
    entry(&manifest)?;
    let mut out = None;
    let mut events = false;
    while let Some(option) = args.next() {
        match option.as_str() {
            "--out" if out.is_none() => {
                out = Some(args.next().ok_or_else(|| invalid("missing --out DIR"))?)
            }
            "--events" if !events => events = true,
            _ => return Err(invalid(format!("unexpected argument {option}"))),
        }
    }
    let out = PathBuf::from(out.ok_or_else(|| invalid("expected --out DIR"))?);
    let stage = Staging::new(&out).map_err(output)?;
    let before = snapshot(&old, &manifest, events, &stage.products.join("standby"))?;
    let after = snapshot(&new, &manifest, events, &stage.products.join("active"))?;
    compare(&before.base, &after.base)?;
    super::tasks::compare(&before.base, &after.base)?;
    for (name, old) in &before.configs {
        let new = after
            .configs
            .get(name)
            .ok_or_else(|| incompatible(format!("missing configuration {name}")))?;
        compare(old, new).map_err(|mut error| {
            error["config"] = json!(name);
            error
        })?;
    }
    let previous_inputs = before.inventory();
    let candidate_inputs = after.inventory();
    if previous_inputs == candidate_inputs {
        return Err(incompatible("identical project inputs; no migration"));
    }
    let receipt = Receipt {
        format: "xumi-migration-v1".into(),
        manifest,
        events,
        previous_inputs,
        candidate_inputs,
    };
    let record = serde_json::to_vec_pretty(&receipt).map_err(output)?;
    fs::write(stage.products.join("migration.json"), record).map_err(output)?;
    stage.publish().map_err(output)?;
    Ok(json!({
        "format":FORMAT, "status":"migrated", "manifest":out.join("active").join(receipt.manifest),
        "module":root(&after.base)["top"], "configs":after.configs.keys().collect::<Vec<_>>(),
        "previous_tests":root(&before.base)["traces"], "candidate_tests":root(&after.base)["traces"]
    }))
}

#[cfg(target_os = "linux")]
pub(super) fn rollback(out: &Path) -> Result<Value> {
    use rustix::fs::{renameat_with, RenameFlags, CWD};
    let out = directory(out)?;
    let record = out.join("migration.json");
    local(&record, &out)?;
    // Serialize concurrent rollbacks across the recheck and exchange.
    let file = fs::File::open(record).map_err(input)?;
    file.try_lock().map_err(output)?;
    let receipt: Receipt = serde_json::from_reader(&file).map_err(input)?;
    if receipt.format != "xumi-migration-v1" {
        return Err(incompatible("expected xumi-migration-v1"));
    }
    entry(&receipt.manifest)?;
    let active = directory(&out.join("active"))?;
    let standby = directory(&out.join("standby"))?;
    let path = standby.join(&receipt.manifest);
    local(&path, &standby)?;
    local(&path.with_extension("lock"), &standby)?;
    let checked = locked(&path, receipt.events)?;
    let inputs = checked.inventory();
    if inputs != receipt.previous_inputs {
        return Err(failure(
            "E_CHANGED",
            if inputs == receipt.candidate_inputs {
                "standby is the candidate, not the previous revision"
            } else {
                "previous inputs changed"
            },
        ));
    }
    // A broken candidate must not prevent recovery. Keep it intact in standby.
    renameat_with(CWD, &active, CWD, &standby, RenameFlags::EXCHANGE).map_err(output)?;
    Ok(json!({
        "format":FORMAT, "status":"rolled_back", "manifest":active.join(receipt.manifest),
        "module":root(&checked.base)["top"], "traces":root(&checked.base)["traces"],
        "configs":checked.configs.keys().collect::<Vec<_>>()
    }))
}

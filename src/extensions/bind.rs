//! Resolve each specialization once. The interpreter always consumes its
//! original Xumi state machine; the optional physical view affects only RTL.
use super::{contract, hash, schema, Registry};
use crate::{Files, Members};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::PathBuf;
use xumi::project::Build;
use xumi::rtl::CellInstance;

struct Candidate<'a> {
    key: String,
    spec: &'a Value,
}

#[derive(Default)]
struct Plan {
    cells: BTreeMap<String, CellInstance>,
    definitions: BTreeMap<String, Value>,
    instances: BTreeMap<String, Value>,
}

fn expressions(map: &Value) -> BTreeMap<String, String> {
    map.as_object()
        .into_iter()
        .flatten()
        .map(|(key, v)| {
            (
                key.clone(),
                v.as_str().map_or_else(|| v.to_string(), str::to_owned),
            )
        })
        .collect()
}

// Keep connections.*.{v,sv} relative to the ordinary logical RTL (v1).
// The caller is never a replaced leaf, so only its starting row moves.
fn bound_connections(
    site: &mut Value,
    path: &str,
    mapping: &Value,
    starts: &BTreeMap<String, usize>,
    lang: &str,
) -> Result<(), String> {
    let invalid = || format!("E_BIND: invalid caller location for {path} in {lang}");
    let (caller, _) = path.rsplit_once('.').ok_or_else(invalid)?;
    let symbol = mapping["paths"][caller].as_str().ok_or_else(invalid)?;
    let original = mapping["definitions"][symbol][lang]["line"]
        .as_u64()
        .ok_or_else(invalid)?;
    let bound = *starts.get(symbol).ok_or_else(invalid)? as u64;
    let mut pins = site["bound_connections"].take();
    for (name, pin) in site["connections"].as_object().ok_or_else(invalid)? {
        let mut location = pin[lang].clone();
        let line = location["line"]
            .as_u64()
            .and_then(|n| n.checked_sub(original))
            .and_then(|offset| offset.checked_add(bound))
            .ok_or_else(invalid)?;
        location["line"] = json!(line);
        pins[name][lang] = location;
    }
    site["bound_connections"] = pins;
    Ok(())
}

impl Registry {
    fn candidates(&self) -> BTreeMap<&str, Vec<Candidate<'_>>> {
        let mut by_member = BTreeMap::<_, Vec<_>>::new();
        for prefix in &self.roots {
            for (name, spec) in &self.packages[prefix].bindings {
                let logical = spec["logical"].as_str().expect("validated logical key");
                by_member.entry(logical).or_default().push(Candidate {
                    key: format!("{prefix}.{name}"),
                    spec,
                });
            }
        }
        by_member
    }

    fn plan(
        &self,
        members: &Members,
        ir: &Value,
        mapping: &Value,
        device: &str,
        selected: &BTreeSet<String>,
    ) -> Result<Plan, String> {
        let mut paths = BTreeMap::<_, Vec<_>>::new();
        for (path, symbol) in mapping["paths"]
            .as_object()
            .ok_or("E_BIND: physical instance map exceeds the hierarchy limit")?
        {
            paths
                .entry(symbol.as_str().ok_or("E_BIND: invalid path index")?)
                .or_default()
                .push(path);
        }
        let candidates = self.candidates();
        let clocks = contract::clocks(mapping);
        let mut result = Plan::default();
        let mut used = BTreeSet::new();
        for (ident, block) in ir["definitions"]
            .as_object()
            .ok_or("E_BIND: expected project IR")?
        {
            let source = block["source"].as_str().ok_or("E_BIND: missing source")?;
            let Some(logical) = members.get(source) else {
                continue;
            };
            let Some(entries) = candidates.get(logical.as_str()) else {
                continue;
            };
            let sites = paths
                .get(ident.as_str())
                .ok_or_else(|| format!("E_BIND: no sites for {ident}"))?;
            let mut options: Vec<_> = entries
                .iter()
                .filter(|c| {
                    c.spec["device"] == device && c.spec["parameters"] == block["parameters"]
                })
                .collect();
            if options.iter().any(|c| selected.contains(&c.key)) {
                options.retain(|c| selected.contains(&c.key));
            }
            let [choice] = options.as_slice() else {
                let names: Vec<_> = entries.iter().map(|c| c.key.as_str()).collect();
                return Err(format!("{source}: E_SELECT: {logical} {sites:?} {device} {}: {} matching candidates, registered {names:?}",
                    block["parameters"],options.len()));
            };
            let spec = choice.spec;
            let key = &choice.key;
            used.insert(key.clone());
            let context = |e: String| format!("{source}: {logical} {key} {sites:?}: {e}");
            let def = &mapping["definitions"][ident];
            let names = contract::contract(block, def, spec, "v").map_err(context)?;
            // Both dialects use the same identifier escaping policy.
            if contract::contract(block, def, spec, "sv").map_err(context)? != names {
                return Err(context("E_PIN: inconsistent RTL port spellings".into()));
            }
            let pins = schema::pin_connections(spec, &names).map_err(context)?;
            let cell = spec["cell"].as_str().ok_or("E_PIN: expected a cell")?;
            if mapping["definitions"].get(cell).is_some() {
                return Err(context(format!("E_PIN: conflicting cell name {cell}")));
            }
            result.cells.insert(
                ident.clone(),
                CellInstance {
                    logical: logical.clone(),
                    cell: cell.into(),
                    parameters: expressions(&spec["cell_parameters"]),
                    pins: expressions(&pins),
                },
            );
            let mut entry = spec.clone();
            if entry.get("cell_parameters").is_none() {
                entry["cell_parameters"] = json!({});
            }
            entry["binding"] = json!(key);
            entry["ports"] = names;
            entry["source"] = json!(source);
            entry["at"] = block["at"].clone();
            entry["verification"] = json!({"status":"not_run","cases":0});
            entry["pins"] = pins;
            result.definitions.insert(ident.clone(), entry);
            for path in sites {
                let mut site = contract::instance(path, ident, mapping, spec, "v", &clocks)
                    .map_err(context)?;
                site["binding"] = json!(key);
                result.instances.insert((*path).clone(), site);
            }
        }
        if let Some(name) = selected.difference(&used).next() {
            return Err(format!("E_SELECT: unused --select {name}"));
        }
        if result.cells.is_empty() {
            return Err(format!(
                "E_SELECT: no matching public logical members for {device}"
            ));
        }
        Ok(result)
    }

    pub(crate) fn binding_model(
        &self,
        key: &str,
        entry: &Value,
        external: &mut BTreeMap<String, String>,
    ) -> Result<(PathBuf, String), String> {
        if let Some(id) = entry["model"].as_str() {
            let (owner, _) = key.rsplit_once('.').expect("selected package key");
            let package = &self.packages[owner];
            let path = &package.files[id];
            return Ok((path.clone(), package.hashes[path].clone()));
        }
        let path = external
            .remove(key)
            .ok_or_else(|| format!("E_MODEL: {key}: missing --model {key}=FILE"))?;
        let absolute =
            std::fs::canonicalize(&path).map_err(|e| format!("E_MODEL: {key}: {path}: {e}"))?;
        let hash = entry["model_sha256"]
            .as_str()
            .expect("validated model digest");
        Ok((absolute, hash.to_owned()))
    }
}

pub(crate) struct BindingBundle {
    pub(crate) report: Value,
    pub(crate) rtl: BTreeMap<String, String>,
    pub(crate) mapping: Value,
}

impl Files {
    fn select_bindings(
        &self,
        build: &Build,
        members: &Members,
        device: &str,
        selected: &BTreeSet<String>,
        comments: bool,
        targets: &[&str],
    ) -> Result<(Plan, Value), String> {
        let registry = self
            .extensions
            .as_ref()
            .ok_or("E_EXTENSION: missing packages")?;
        let mapping = build
            .cached_rtl_map(comments, targets)
            .map_err(|e| self.diagnostic(e))?;
        let plan = registry.plan(members, &build.dump(), &mapping, device, selected)?;
        Ok((plan, mapping))
    }

    pub(crate) fn bind(
        &self,
        build: &Build,
        members: &Members,
        device: &str,
        selected: &BTreeSet<String>,
        target: &str,
        comments: bool,
    ) -> Result<Value, String> {
        if target == "binding" {
            return Ok(self
                .binding_bundle(build, members, device, selected, comments)?
                .report);
        }
        let (plan, _) =
            self.select_bindings(build, members, device, selected, comments, &[target])?;
        if target == "simulate" {
            return Ok(Value::Null);
        }
        build
            .rtl_with_cells(target, comments, &plan.cells)
            .map(|rtl| Value::String(rtl.text))
            .map_err(|e| self.diagnostic(e))
    }

    // The CLI bundle and --emit binding must use identical physical renders
    // for the pin coordinates, checksums and files delivered to Icarus.
    pub(crate) fn binding_bundle(
        &self,
        build: &Build,
        members: &Members,
        device: &str,
        selected: &BTreeSet<String>,
        comments: bool,
    ) -> Result<BindingBundle, String> {
        let (mut plan, mapping) =
            self.select_bindings(build, members, device, selected, comments, &["sv", "v"])?;
        let registry = self.extensions.as_ref().expect("selected registry");
        let mut outputs = BTreeMap::new();
        let mut checksums = BTreeMap::new();
        for (lang, field) in [("v", "rtl_line"), ("sv", "sv_line")] {
            let mut starts = BTreeMap::new();
            let rtl = build
                .rtl_with_cell_locations(lang, comments, &plan.cells, |symbol, row| {
                    starts.insert(symbol.to_owned(), row);
                })
                .map_err(|e| self.diagnostic(e))?;
            checksums.insert(format!("bound.{lang}"), hash(&rtl.text));
            outputs.insert(format!("bound.{lang}"), rtl.text);
            for (symbol, line) in &rtl.lines {
                plan.definitions
                    .get_mut(symbol)
                    .ok_or("E_BIND: unknown definition")?[field] = json!(line);
            }
            for (path, site) in &mut plan.instances {
                let id = site["definition"]
                    .as_str()
                    .ok_or("E_BIND: missing definition")?;
                site[field] = json!(rtl.lines[id]);
                bound_connections(site, path, &mapping, &starts, lang)?;
            }
        }
        let report = json!({"format":"xumi-cell-bindings-v1","device":device,"top":build.top,
            "lock":registry.lock,"sources":mapping["sources"],"definitions":plan.definitions,
            "instances":plan.instances,"sha256":checksums,"simulation":"xumi",
            "physical_verification":"not_run"});
        Ok(BindingBundle {
            report,
            rtl: outputs,
            mapping,
        })
    }
}

//! A flat compiler request contains every package. Check actual instance
//! edges and memory use against each package's own visibility after elaboration.
use super::*;

fn site(file: &Value, span: &Value) -> Value {
    let mut location = span.clone();
    location["file"] = file.clone();
    location
}

// Inspect live builds through the same policy as saved IR and overlays.
// No need to dump nodes, memory contents, signatures or timing for this walk.
pub(super) fn check_build(unit: &Closure<'_>, build: &xumi::project::Build) -> Result<()> {
    let mut ir = json!({"top":build.top,"definitions":{}});
    for (symbol, definition) in &build.definitions {
        let design = &definition.design;
        let mut node = json!({"source":design.source});
        for edge in &design.instances {
            node["instances"][&edge.name] = json!({"definition":edge.definition,"at":edge.at});
        }
        for bank in &design.memories {
            if let Some(image) = &bank.image {
                node["memories"][&bank.name] = json!({"image":image,"init_at":bank.init_at});
            }
        }
        ir["definitions"][symbol] = node;
    }
    check(unit, &ir)
}

pub(super) fn check(unit: &Closure<'_>, ir: &Value) -> Result<()> {
    let Some(defs) = ir["definitions"].as_object() else {
        return Ok(());
    };
    let mut owners = BTreeMap::new();
    let mut imports = BTreeMap::new();
    for pkg in &unit.units {
        owners.extend(pkg.sources().map(|p| (p, pkg)));
        imports.extend(pkg.imports.iter());
    }
    let locate = |node: &Value| -> Result<PathBuf> {
        let name = node["source"]
            .as_str()
            .ok_or_else(|| Error::new("E_VISIBILITY", "missing definition source"))?;
        let path = crate::source_key(&unit.root.base().join(name));
        if !owners.contains_key(&path) && !imports.contains_key(&path) {
            return Err(Error::at(
                "E_VISIBILITY",
                &path,
                "unknown source in project IR",
            ));
        }
        Ok(path)
    };
    let top = ir["top"]
        .as_str()
        .ok_or_else(|| Error::new("E_TOP", "missing project top"))?;
    let mut pending = vec![(top, unit.root)];
    let mut visited = BTreeSet::new();
    while let Some((key, caller)) = pending.pop() {
        let node = defs
            .get(key)
            .ok_or_else(|| Error::new("E_VISIBILITY", format!("unknown definition {key}")))?;
        let path = locate(node)?;
        // Imported modules inherit image scope; a new package starts its own.
        let owner = owners.get(&path).map_or(caller, |u| **u);
        if !visited.insert((key, &owner.name)) {
            continue;
        }
        for bank in node["memories"]
            .as_object()
            .into_iter()
            .flat_map(|m| m.values())
        {
            if let Some(image) = bank["image"].as_str() {
                if !owner.images.contains_key(image) {
                    return Err(Error::new(
                        "E_IMAGE",
                        format!("{}: undeclared image {image} in {key}", owner.name),
                    )
                    .with("unit", owner.name.clone())
                    .with("primary", site(&node["source"], &bank["init_at"])));
                }
            }
        }
        for (instance, edge) in node["instances"].as_object().into_iter().flatten() {
            let child = edge["definition"].as_str().unwrap();
            let src = locate(&ir["definitions"][child])?;
            let allowed = match (imports.get(&path), imports.get(&src)) {
                (Some(parent), Some(member)) => {
                    member["public"] == true
                        || (member["key"] == parent["key"]
                            && member["library"] == parent["library"])
                }
                (None, Some(member)) => {
                    member["public"] == true && owner.imports.contains_key(&src)
                }
                (Some(_), None) => false,
                (None, None) => {
                    let callee = owners[&src];
                    owner.name == callee.name
                        || (owner.dependencies.contains(&callee.name) && callee.source == src)
                }
            };
            if !allowed {
                let mut error=Error::new("E_VISIBILITY",format!("{}: {key}.{instance} cannot access {child}; require a direct dependency and exported module",owner.name))
                    .with("primary",site(&node["source"],&edge["at"]));
                if let Some(provider) = owners.get(&src) {
                    error = error.with("provider", provider.name.clone());
                }
                return Err(error);
            }
            pending.push((child, owner));
        }
    }
    Ok(())
}

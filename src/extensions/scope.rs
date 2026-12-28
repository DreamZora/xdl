//! A key resolved during discovery may still belong to a private dependency.
//! Check all import sites (including unused ones) before publishing any members.
use super::Registry;
use serde::Deserialize;
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

#[derive(Deserialize)]
struct Graph<'a> {
    format: &'a str,
    #[serde(borrow)]
    files: Vec<File<'a>>,
    #[serde(borrow)]
    bindings: Vec<Edge<'a>>,
    #[serde(borrow)]
    relative_bindings: Vec<Edge<'a>>,
}

#[derive(Deserialize)]
struct File<'a> {
    path: &'a str,
    name: &'a str,
    kind: &'a str,
    library: Option<&'a str>,
    public: bool,
    sha256: &'a str,
    owner: Option<&'a str>,
    key: Option<&'a str>,
}

#[derive(Deserialize)]
struct Edge<'a> {
    source: &'a str,
    path: &'a str,
    line: usize,
    column: usize,
    key: Option<&'a str>,
}

struct Source<'a> {
    file: File<'a>,
    package: Option<&'a str>,
    exported: bool,
}

fn physical(path: &str) -> Result<PathBuf, String> {
    // V1 may contain ordinary sources that have not been saved to disk yet.
    // Keep their lexical identity, but never treat other I/O errors as absence.
    let file = Path::new(path);
    let resolved = match file.canonicalize() {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            std::path::absolute(file).map(|p| crate::source_key(&p))
        }
        result => result,
    };
    resolved.map_err(|e| format!("{path}: E_EXTENSION: source path: {e}"))
}

// Hard links can give a private member a second, unregistered spelling.
// Only build the identity index when a source has more than one name.
#[cfg(unix)]
fn reject_alias<'a>(
    path: &Path,
    registered: impl Iterator<Item = &'a PathBuf>,
    ids: &mut Option<BTreeMap<(u64, u64), &'a Path>>,
) -> Result<(), String> {
    use std::os::unix::fs::MetadataExt;
    let meta = match path.metadata() {
        Ok(m) if m.nlink() > 1 => m,
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => {
            return Err(format!("{}: E_EXTENSION: {e}", path.display()));
        }
        _ => return Ok(()),
    };
    if ids.is_none() {
        let mut aliases = BTreeMap::new();
        for original in registered {
            let id = crate::file_id(original)
                .map_err(|e| format!("{}: E_CHANGED: {e}", original.display()))?;
            aliases.insert(id, original.as_path());
        }
        *ids = Some(aliases);
    }
    if let Some(source) = ids
        .as_ref()
        .and_then(|index| index.get(&(meta.dev(), meta.ino())))
    {
        return Err(format!(
            "{}: E_EXTENSION: undeclared alias of {}",
            path.display(),
            source.display()
        ));
    }
    Ok(())
}

pub(super) fn validate(
    registry: &Registry,
    graph: &Value,
) -> Result<BTreeMap<String, String>, String> {
    let graph = Graph::deserialize(graph)
        .map_err(|e| format!("E_EXTENSION: expected source graph: {e}"))?;
    if graph.format != "xdl-source-graph-v1" {
        return Err("E_EXTENSION: expected xdl-source-graph-v1".into());
    }
    let mut owners = BTreeMap::new();
    let mut exports = BTreeMap::new();
    for (name, package) in &registry.packages {
        for path in package.files.values() {
            owners.insert(path, name.as_str());
        }
        for (short, path) in &package.libraries {
            exports
                .entry(path)
                .or_insert_with(BTreeSet::new)
                .insert(format!("{name}.{short}"));
        }
    }

    let mut files = BTreeMap::new();
    #[cfg(unix)]
    let mut hard_links = None;
    for file in graph.files {
        let path = physical(file.path)?;
        let package = owners.get(&path).copied();
        if let Some(name) = package {
            if registry.packages[name]
                .hashes
                .get(&path)
                .map(String::as_str)
                != Some(file.sha256)
            {
                return Err(format!(
                    "{}: E_CHANGED: extension {name} changed during source discovery",
                    file.path
                ));
            }
        }
        #[cfg(unix)]
        if package.is_none() {
            reject_alias(&path, owners.keys().copied(), &mut hard_links)?;
        }
        let exported = file.kind == "library"
            && exports
                .get(&path)
                .is_some_and(|keys| file.key.is_none_or(|key| keys.contains(key)));
        files.insert(
            file.path,
            Source {
                file,
                package,
                exported,
            },
        );
    }
    let mut members = BTreeMap::new();
    for (path, source) in &files {
        let file = &source.file;
        if file.kind != "module" {
            continue;
        }
        let Some(owner) = file.owner else {
            if source.package.is_some() || file.library.is_some() {
                return Err(format!("{path}: E_EXTENSION: missing owning library"));
            }
            continue;
        };
        let index = files
            .get(owner)
            .filter(|s| s.file.kind == "library")
            .ok_or_else(|| format!("{path}: E_EXTENSION: invalid owning library {owner}"))?;
        if source.package != index.package {
            return Err(format!(
                "{owner}: E_EXTENSION: member {path} must belong to the same [files]"
            ));
        }
        // Physical selection requires a public logical identity. A relative
        // import alone has no key and cannot confer one by a matching name.
        if let (Some(package), Some(key)) = (source.package, file.key) {
            if registry.roots.contains(package)
                && file.public
                && index.exported
                && index.file.key == Some(key)
            {
                members.insert(file.path.into(), format!("{key}.{}", file.name));
            }
        }
    }

    for edge in graph.bindings.iter().chain(&graph.relative_bindings) {
        let caller = files.get(edge.source).filter(|s| s.file.kind == "module");
        let target = files.get(edge.path).filter(|s| s.file.kind == "library");
        let (Some(caller), Some(target)) = (caller, target) else {
            return Err(format!(
                "E_EXTENSION: invalid import {} -> {}",
                edge.source, edge.path
            ));
        };
        let allowed = match (caller.package, target.package) {
            (None, None) => true,
            (Some(_), None) => false,
            (None, Some(to)) => target.exported && registry.roots.contains(to),
            (Some(from), Some(to)) if from == to => edge.key.is_none() || target.exported,
            (Some(from), Some(to)) => {
                target.exported && registry.packages[from].dependencies.contains(to)
            }
        };
        if !allowed || edge.key.is_some() && edge.key != target.file.key {
            return Err(format!(
                "{}:{}:{}: E_EXTENSION: inaccessible library {} ({})",
                edge.source,
                edge.line,
                edge.column,
                edge.key.unwrap_or(edge.path),
                edge.path
            ));
        }
    }
    Ok(members)
}

#[cfg(test)]
mod tests {
    use super::*;
    use xdl::project::{load_mapped_imports_at, source_graph_with_libraries};

    fn probe(import: &str, edit: bool) -> (Registry, Value) {
        let mut bindings = BTreeMap::new();
        let registry = super::super::load(&["examples/stage54bind/local".into()], &mut bindings)
            .unwrap()
            .unwrap();
        let mut sources = BTreeMap::from([(
            "Buffer.xdl".to_owned(),
            format!("{import}\nmodule Buffer(in d: bit, out y: bit) {{ drive y = d }}"),
        )]);
        load_mapped_imports_at(&mut sources, &bindings, |path, _, _| {
            let mut source = std::fs::read_to_string(path)?;
            if edit && path.ends_with("SampleReg.xdl") {
                source.push_str("\n// modified in an editor");
            }
            Ok::<_, std::io::Error>(source)
        })
        .unwrap();
        let graph = source_graph_with_libraries(&sources, &bindings).unwrap();
        (registry, graph)
    }

    #[test]
    fn logical_membership_is_required_for_physical_selection() {
        let (registry, graph) = probe("import local.cells.logic as L", false);
        let members = validate(&registry, &graph).unwrap();
        assert_eq!(members.len(), 4);
        assert!(members
            .iter()
            .any(|(path, name)| path.ends_with("SampleReg.xdl")
                && name == "local.cells.logic.SampleReg"));
        let (registry, graph) = probe(
            r#"import Logic from "examples/stage54bind/local/Logic.xdl""#,
            false,
        );
        assert!(validate(&registry, &graph).unwrap().is_empty());
    }

    #[test]
    fn changed_unused_package_members_are_detected_in_the_snapshot() {
        let (registry, graph) = probe("import local.cells.logic as L", true);
        let error = validate(&registry, &graph).unwrap_err();
        assert!(error.contains("SampleReg.xdl: E_CHANGED"), "{error}");
    }
}

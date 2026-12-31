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

fn physical(path: &str, base: &Path, owners: &BTreeMap<&Path, &str>) -> Result<PathBuf, String> {
    let file = Path::new(path);
    let normalized;
    let declared = if file.is_absolute() {
        file
    } else {
        normalized = crate::source_key(&base.join(file));
        &normalized
    };
    // An index and its members can move behind the same directory symlink
    // between registration and discovery. Checking the resolved path alone
    // would classify the entire package as ordinary, unverified sources.
    // Only exact registered spellings are known to be normalized. Path
    // equality alone would also admit a trailing slash or a redundant "./".
    if let Some((&original, _)) = owners.get_key_value(file) {
        if original.as_os_str() == file.as_os_str() && super::resolved_without_links(original) {
            return Ok(original.to_owned());
        }
    }
    match file.canonicalize() {
        Ok(path) if path == declared || !owners.contains_key(declared) => Ok(path),
        Ok(_) => Err(format!("{path}: E_CHANGED: registered source redirected")),
        // V1 accepts new ordinary editor buffers without a physical file.
        Err(e) if e.kind() == std::io::ErrorKind::NotFound && !owners.contains_key(declared) => {
            Ok(declared.to_owned())
        }
        Err(e) => Err(format!("{path}: E_EXTENSION: source path: {e}")),
    }
}

// Hard links can give a private member a second, unregistered spelling.
// Only build the identity index when a source has more than one name.
#[cfg(unix)]
fn reject_alias<'a>(
    path: &Path,
    registered: impl Iterator<Item = &'a Path>,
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
            aliases.insert(id, original);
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
    if graph.format != "xumi-source-graph-v1" {
        return Err("E_EXTENSION: expected xumi-source-graph-v1".into());
    }
    let mut owners = BTreeMap::new();
    let mut exports = BTreeMap::new();
    for (name, package) in &registry.packages {
        for path in package.files.values() {
            owners.insert(path.as_path(), name.as_str());
        }
        for (short, path) in &package.libraries {
            exports
                .entry(path)
                .or_insert_with(BTreeSet::new)
                .insert(format!("{name}.{short}"));
        }
    }

    let base =
        std::env::current_dir().map_err(|e| format!("E_EXTENSION: working directory: {e}"))?;
    let mut files = BTreeMap::new();
    #[cfg(unix)]
    let mut hard_links = None;
    for file in graph.files {
        let path = physical(file.path, &base, &owners)?;
        let package = owners.get(path.as_path()).copied();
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
    use xumi::project::{load_mapped_imports_at, source_graph_with_libraries};

    fn probe(import: &str, edit: bool) -> (Registry, Value) {
        let mut bindings = BTreeMap::new();
        let registry = super::super::load(&["examples/stage54bind/local".into()], &mut bindings)
            .unwrap()
            .unwrap();
        let mut sources = BTreeMap::from([(
            "Buffer.xum".to_owned(),
            format!("{import}\nmodule Buffer(in d: bit, out y: bit) {{ drive y = d }}"),
        )]);
        load_mapped_imports_at(&mut sources, &bindings, |path, _, _| {
            let mut source = std::fs::read_to_string(path)?;
            if edit && path.ends_with("SampleReg.xum") {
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
            .any(|(path, name)| path.ends_with("SampleReg.xum")
                && name == "local.cells.logic.SampleReg"));
        let (registry, graph) = probe(
            r#"import Logic from "examples/stage54bind/local/Logic.xum""#,
            false,
        );
        assert!(validate(&registry, &graph).unwrap().is_empty());
    }

    #[test]
    fn changed_unused_package_members_are_detected_in_the_snapshot() {
        let (registry, graph) = probe("import local.cells.logic as L", true);
        let error = validate(&registry, &graph).unwrap_err();
        assert!(error.contains("SampleReg.xum: E_CHANGED"), "{error}");
    }

    #[cfg(unix)]
    #[test]
    fn exact_spelling_required_even_if_the_path_key_is_equal() {
        let base = std::env::current_dir().unwrap();
        let original = base.join("examples/stage54bind/local/Logic.xum");
        let owners = BTreeMap::from([(original.as_path(), "local.cells")]);
        let spelling = original.to_str().unwrap();
        assert_eq!(physical(spelling, &base, &owners).unwrap(), original);
        // Path equality ignores trailing '/' but an OS file lookup must fail.
        let slash = format!("{spelling}/");
        assert!(owners.contains_key(Path::new(&slash)));
        assert!(physical(&slash, &base, &owners)
            .unwrap_err()
            .contains("E_EXTENSION"));
    }

    #[cfg(unix)]
    #[test]
    fn a_package_replaced_by_a_directory_link_cannot_become_an_ordinary_library() {
        use std::fs;
        use std::os::unix::fs::symlink;

        let root = std::env::temp_dir().join(format!("xumi-scope-changed-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let package = root.join("models");
        fs::create_dir(&package).unwrap();
        fs::write(
            package.join("package.toml"),
            r#"schema=1
name="sample"
version="1.0.0"
[files]
model="Cell.xum"
index="Ops.xum"
[libraries]
ops="index"
"#,
        )
        .unwrap();
        fs::write(
            package.join("Ops.xum"),
            r#"library Ops { export Cell from "Cell.xum" }"#,
        )
        .unwrap();
        fs::write(
            package.join("Cell.xum"),
            "module Cell(in d:bit,out y:bit) { drive y=d }",
        )
        .unwrap();
        let mut bindings = BTreeMap::new();
        let registry = super::super::load(&[package.to_str().unwrap().into()], &mut bindings)
            .unwrap()
            .unwrap();
        let moved = root.join("moved");
        fs::rename(&package, &moved).unwrap();
        fs::write(
            moved.join("Cell.xum"),
            "module Cell(in d:bit,out y:bit) { drive y=!d }",
        )
        .unwrap();
        symlink(&moved, &package).unwrap();
        let mut sources = BTreeMap::from([(
            "Buffer.xum".to_owned(),
            "import sample.ops as M
module Buffer(in d: bit, out y: bit) { drive y=d }"
                .to_owned(),
        )]);
        load_mapped_imports_at(&mut sources, &bindings, |path, _, _| {
            fs::read_to_string(path)
        })
        .unwrap();
        let graph = source_graph_with_libraries(&sources, &bindings).unwrap();
        let result = validate(&registry, &graph);
        fs::remove_dir_all(root).unwrap();
        assert!(result.unwrap_err().contains("E_CHANGED"));
    }
}

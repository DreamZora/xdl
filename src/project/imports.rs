//! An explicit, relocatable source graph. Only the caller performs I/O.
use super::locate;
use crate::syntax::{self, Header, Name};
use crate::{Error, Result};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;

type Texts = BTreeMap<String, String>;

// Lexical normalization makes the same source key usable in an editor buffer,
// a recorded failure, and an in-memory Project without consulting the host.
fn relative(base: &str, path: &str) -> String {
    let joined = Path::new(base).parent().unwrap_or(Path::new("")).join(path);
    let mut out = PathBuf::new();
    for part in joined.components() {
        match part {
            Component::CurDir => (),
            Component::ParentDir if out.file_name().is_some() => {
                out.pop();
            }
            Component::ParentDir if out.has_root() => (),
            _ => out.push(part),
        }
    }
    out.into_os_string()
        .into_string()
        .expect("UTF-8 source paths")
}

/// Normalize a UTF-8 path exactly as used by the import graph (no host I/O).
pub fn source_path(path: &str) -> String {
    relative("", path)
}

/// Logical keys are explicitly bound. No directory search or file suffix inference.
pub fn valid_library_key(key: &str) -> bool {
    key.split('.').all(|part| {
        let mut bytes = part.bytes();
        bytes
            .next()
            .is_some_and(|c| c.is_ascii_alphabetic() || c == b'_')
            && bytes.all(|c| c.is_ascii_alphanumeric() || c == b'_')
    })
}

fn entry(path: &str, item: &syntax::Import, roots: &Texts) -> Option<String> {
    if item.logical {
        roots.get(&item.path.text).map(|p| relative("", p))
    } else {
        Some(relative(path, &item.path.text))
    }
}

/// Whether a snapshot uses library declarations or imports. Callers doing I/O
/// can use this to check file identity even when all members are preloaded.
pub fn has_imports(sources: &Texts) -> bool {
    sources.values().any(|text| !ordinary(text))
}

/// Add every referenced library and member to a snapshot, exactly once per
/// logical file. Defer syntax and graph diagnostics to the project index, so
/// the same malformed input can also be captured and replayed offline.
pub fn load_imports<E>(
    sources: &mut Texts,
    mut read: impl FnMut(&str) -> std::result::Result<String, E>,
) -> std::result::Result<(), E> {
    load_imports_at(sources, |path, _, _| read(path))
}

/// Like [load_imports], with the path of the importing source and the quoted
/// declaration span, so an I/O failure can identify both ends of an edge.
pub fn load_imports_at<E>(
    sources: &mut Texts,
    read: impl FnMut(&str, &str, crate::Span) -> std::result::Result<String, E>,
) -> std::result::Result<(), E> {
    load_mapped_imports_at(sources, &BTreeMap::new(), read)
}

/// Load the reachable library graph. Missing bindings are semantic errors in
/// the index, so a failing request remains replayable without a filesystem.
/// Paths are compared lexically. Filesystem callbacks must reject aliases
/// (e.g. a directory symlink back into the same graph) before returning text.
pub fn load_mapped_imports_at<E>(
    sources: &mut Texts,
    roots: &Texts,
    read: impl FnMut(&str, &str, crate::Span) -> std::result::Result<String, E>,
) -> std::result::Result<(), E> {
    load_imports_with_resolver(sources, |key, _, _| Ok(roots.get(key).cloned()), read)
}

/// Visit the same reachable headers with a caller-provided logical-key lookup.
/// The resolver receives the key, importing source and span. It can record the
/// resulting key-to-index bindings for use by the source manifest and build.
/// Returning None leaves the missing import for the normal graph diagnostic.
pub fn load_imports_with_resolver<E>(
    sources: &mut Texts,
    mut resolve: impl FnMut(&str, &str, crate::Span) -> std::result::Result<Option<String>, E>,
    mut read: impl FnMut(&str, &str, crate::Span) -> std::result::Result<String, E>,
) -> std::result::Result<(), E> {
    if !has_imports(sources) {
        return Ok(());
    }
    let mut todo: Vec<_> = sources
        .keys()
        .rev()
        .map(|path| (path.clone(), None))
        .collect();
    // Only a path identifies a file during discovery. A member of the
    // second same-named index may itself supply the first index's logical
    // key. Catalog::index checks names after all reachable headers are in.
    // Filesystem readers reject physical aliases before expanding them.
    while let Some((path, expected)) = todo.pop() {
        let Ok(header) = syntax::header(&sources[&path]) else {
            continue;
        };
        let mut add = |file: String, item: Name, library: bool| -> std::result::Result<(), E> {
            if !sources.contains_key(&file) {
                sources.insert(file.clone(), read(&file, &path, item.at)?);
                todo.push((file, Some(library)));
            }
            Ok(())
        };
        match header {
            Header::Module { imports, .. } if expected != Some(true) => {
                for item in imports {
                    let file = if item.logical {
                        let Some(file) = resolve(&item.path.text, &path, item.path.at)? else {
                            continue;
                        };
                        relative("", &file)
                    } else {
                        relative(&path, &item.path.text)
                    };
                    add(file, item.path, true)?;
                }
            }
            Header::Library { members, .. } if expected != Some(false) => {
                for item in members {
                    add(relative(&path, &item.path.text), item.path, false)?;
                }
            }
            _ => (),
        }
    }
    Ok(())
}

/// Non-importing sources stay on the original single-file indexing path.
pub(super) fn ordinary(text: &str) -> bool {
    let mut rest = text.trim_start();
    while let Some(line) = rest.strip_prefix("//") {
        let Some((_, next)) = line.split_once('\n') else {
            return true;
        };
        rest = next.trim_start();
    }
    !(rest.starts_with("import") || rest.starts_with("library"))
}

#[derive(Debug, Default, PartialEq, Eq)]
pub(super) struct Scope {
    owner: Option<String>,
    exports: BTreeMap<String, (String, Arc<BTreeSet<String>>)>,
}

impl Scope {
    pub(super) fn qualify(&self, name: &mut String) {
        if let Some(library) = &self.owner {
            *name = format!("{}$${name}", library.replace('.', "$"));
        }
    }

    pub(super) fn missing_module(&self, module: &Name, path: &str) -> Error {
        let name = &module.text;
        let message = match &self.owner {
            Some(owner) => format!(
                "unknown module {name} at {path}, declare the member in library {owner} \
                 or import a library and qualify its exported module"
            ),
            None => format!("unknown module {name} at {path}, supply it with --lib"),
        };
        Error::new(module.at, "E_MODULE", message)
    }

    pub(super) fn resolve(&self, name: &Name) -> Result<Name> {
        let mut resolved = name.clone();
        if let Some((lib, member)) = name.text.split_once('.') {
            let Some((key, exports)) = self.exports.get(lib) else {
                return Err(Error::new(
                    name.at,
                    "E_IMPORT",
                    format!("library {lib} is not imported in this module"),
                ));
            };
            if !exports.contains(member) {
                return Err(Error::new(
                    name.at,
                    "E_VISIBILITY",
                    format!("{lib} does not export {member}"),
                ));
            }
            resolved.text = format!("{}$${member}", key.replace('.', "$"));
        } else {
            // A member cannot accidentally bind an unrelated --lib module.
            self.qualify(&mut resolved.text);
        }
        Ok(resolved)
    }
}

#[derive(Default)]
pub(super) struct Catalog {
    pub modules: BTreeMap<String, (Name, Scope)>,
    pub libraries: Texts,
    private: BTreeSet<String>,
    mapped: Texts,
    declarations: BTreeMap<String, (String, String)>,
}

// Only inventory requests collect JSON. The original sources format has
// no relative import array, even when a file is reachable by both routes.
pub(super) struct BindingRows {
    logical: Vec<serde_json::Value>,
    relative: Option<Vec<serde_json::Value>>,
}

fn problem(path: &str, item: &Name, code: &'static str, why: impl Into<String>) -> Error {
    locate(Error::new(item.at, code, why), path)
}

impl Catalog {
    pub fn check_top(&self, path: &str) -> Result<()> {
        if self.private.contains(path) {
            return Err(problem(
                path,
                &self.modules[path].0,
                "E_VISIBILITY",
                "a private library member cannot serve as the project top",
            ));
        }
        Ok(())
    }

    pub fn index(
        sources: &Texts,
        roots: &Texts,
        mut bindings: Option<&mut BindingRows>,
    ) -> Result<Self> {
        let mut catalog = Self::default();
        let mut headers = BTreeMap::new();
        let mut libs = BTreeMap::new();
        let mut owners = BTreeMap::new();
        let mut paths = BTreeMap::new();
        for (path, text) in sources {
            let head = syntax::header(text).map_err(|e| locate(e, path))?;
            // A caller can supply extra keys even without any filesystem.
            // Do not allow a second spelling to create a global definition.
            if let Some(first) = paths.insert(relative("", path), path) {
                let (Header::Library { name, .. } | Header::Module { name, .. }) = &head;
                return Err(problem(
                    path,
                    name,
                    "E_LIBRARY",
                    format!("same logical source as {first}"),
                ));
            }
            if let Header::Module { imports, .. } = &head {
                for item in imports.iter().filter(|item| item.logical) {
                    let file = entry(path, item, roots).ok_or_else(|| {
                        problem(
                            path,
                            &item.path,
                            "E_IMPORT",
                            format!(
                                "unbound library {}. Supply --library {}=FILE",
                                item.path.text, item.path.text
                            ),
                        )
                    })?;
                    if let Some(other) = catalog.mapped.insert(file.clone(), item.path.text.clone())
                    {
                        if other != item.path.text {
                            return Err(problem(
                                path,
                                &item.path,
                                "E_LIBRARY",
                                format!("{file} is already bound as {other}"),
                            ));
                        }
                    }
                }
            }
            headers.insert(path.as_str(), head);
        }
        // Ownership comes from the declaring library, never file order.
        for (path, head) in &headers {
            let Header::Library { name, members } = head else {
                continue;
            };
            let id = catalog.mapped.get(*path).unwrap_or(&name.text);
            let public: BTreeSet<_> = members
                .iter()
                .filter(|m| m.public)
                .map(|m| m.name.text.clone())
                .collect();
            if let Some((_, first)) = catalog
                .declarations
                .insert(id.clone(), (name.text.clone(), path.to_string()))
            {
                return Err(problem(
                    path,
                    name,
                    "E_LIBRARY",
                    format!("duplicate library {id}, also in {first}"),
                ));
            }
            catalog
                .libraries
                .insert((*path).into(), sources[*path].clone());
            libs.insert(*path, (id.clone(), name.text.clone(), Arc::new(public)));
            for member in members {
                let file = relative(path, &member.path.text);
                let Some(Header::Module { name: declared, .. }) = headers.get(file.as_str()) else {
                    return Err(problem(
                        path,
                        &member.path,
                        "E_LIBRARY",
                        format!("expected module {} in {file}", member.name.text),
                    ));
                };
                if declared.text != member.name.text {
                    return Err(problem(
                        path,
                        &member.name,
                        "E_LIBRARY",
                        format!(
                            "expected module {}, found {} in {file}",
                            member.name.text, declared.text
                        ),
                    )
                    .related(&file, declared.at));
                }
                if let Some(first) = owners.insert(file.clone(), id.clone()) {
                    return Err(problem(
                        path,
                        &member.path,
                        "E_LIBRARY",
                        format!("{file} already belongs to library {first}"),
                    ));
                }
                if !member.public {
                    catalog.private.insert(file);
                }
            }
        }
        let mut edges: BTreeMap<_, Vec<_>> = BTreeMap::new();
        let mut seen = BTreeMap::new();
        for (path, head) in headers {
            let Header::Module { name, imports } = head else {
                continue;
            };
            let mut scope = Scope {
                owner: owners.remove(path),
                ..Scope::default()
            };
            for item in imports {
                let file = entry(path, &item, roots).expect("logical keys checked above");
                let Some((id, declared, public)) = libs.get(file.as_str()) else {
                    return Err(problem(
                        path,
                        &item.path,
                        "E_IMPORT",
                        format!("expected library {} in {file}", item.path.text),
                    ));
                };
                if !item.logical && declared != &item.name.text {
                    return Err(problem(
                        path,
                        &item.name,
                        "E_IMPORT",
                        format!(
                            "expected library {}, found {declared} in {file}",
                            item.name.text
                        ),
                    ));
                }
                // Avoid allocating JSON during normal elaboration.
                if let Some(rows) = bindings
                    .as_deref_mut()
                    .filter(|r| item.logical || r.relative.is_some())
                {
                    let mut row = serde_json::json!({
                        "source": path, "local": item.name.text, "path": file,
                        "library": declared, "line": item.path.at.line, "column": item.path.at.column,
                    });
                    if item.logical {
                        row["key"] = id.as_str().into();
                        rows.logical.push(row);
                    } else if let Some(relative) = &mut rows.relative {
                        relative.push(row);
                    }
                }
                if let Some(owner) = &scope.owner {
                    edges.entry(owner.clone()).or_default().push((
                        path,
                        Name {
                            text: id.clone(),
                            at: item.path.at,
                        },
                    ));
                }
                scope
                    .exports
                    .insert(item.name.text, (id.clone(), public.clone()));
            }
            let mut key = name.text.clone();
            scope.qualify(&mut key);
            if let Some((first, at)) = seen.insert(key.clone(), (path, name.at)) {
                return Err(problem(
                    path,
                    &name,
                    "E_MODULE",
                    format!("duplicate module {key}, also in {first}"),
                )
                .related(first, at));
            }
            catalog.modules.insert(path.to_owned(), (name, scope));
        }
        check_cycles(&edges)?;
        Ok(catalog)
    }
}

// Keep the call stack bounded even for a long chain of source libraries.
fn check_cycles(edges: &BTreeMap<String, Vec<(&str, Name)>>) -> Result<()> {
    let mut finished = BTreeSet::new();
    for root in edges.keys() {
        if finished.contains(root) {
            continue;
        }
        let mut active = BTreeSet::from([root]);
        let mut stack = vec![(root, edges[root].iter())];
        while let Some((owner, calls)) = stack.last_mut() {
            if let Some((file, call)) = calls.next() {
                if finished.contains(&call.text) {
                    continue;
                }
                if !active.insert(&call.text) {
                    return Err(problem(
                        file,
                        call,
                        "E_CYCLE",
                        format!("cyclic library import from {owner} to {}", call.text),
                    ));
                }
                if let Some(children) = edges.get(&call.text) {
                    stack.push((&call.text, children.iter()));
                } else {
                    active.remove(&call.text);
                    finished.insert(&call.text);
                }
            } else {
                finished.insert(*owner);
                active.remove(*owner);
                stack.pop();
            }
        }
    }
    Ok(())
}

/// Header-only inventory for project locks, dependency watchers and editors.
pub fn source_manifest(sources: &Texts) -> Result<serde_json::Value> {
    source_manifest_with_libraries(sources, &Texts::new())
}

/// List logical binding edges as well as the source file inventory.
pub fn source_manifest_with_libraries(sources: &Texts, roots: &Texts) -> Result<serde_json::Value> {
    inventory(sources, roots, false)
}

/// Include relative import edges and each member's owning index so callers
/// can check dependency boundaries even for mixed logical and path imports.
pub fn source_graph_with_libraries(sources: &Texts, roots: &Texts) -> Result<serde_json::Value> {
    inventory(sources, roots, true)
}

fn inventory(sources: &Texts, roots: &Texts, detailed: bool) -> Result<serde_json::Value> {
    let mut bindings = BindingRows {
        logical: Vec::new(),
        relative: detailed.then(Vec::new),
    };
    let graph = Catalog::index(sources, roots, Some(&mut bindings))?;
    let names: BTreeMap<_, _> = graph
        .declarations
        .values()
        .map(|(name, path)| (path, name.as_str()))
        .collect();
    let mut files = vec![];
    for (path, text) in sources {
        let (name, library, kind, key, owner) = if let Some((name, scope)) = graph.modules.get(path)
        {
            let owner = scope.owner.as_ref().map(|id| &graph.declarations[id]);
            (
                name.text.clone(),
                owner.map(|(declared, _)| declared.as_str()),
                "module",
                owner.and_then(|(_, index)| graph.mapped.get(index)),
                owner.map(|(_, index)| index),
            )
        } else {
            let name = names[path];
            (
                name.to_owned(),
                Some(name),
                "library",
                graph.mapped.get(path),
                None,
            )
        };
        let hash = Sha256::digest(text.as_bytes());
        let sha256: String = hash.iter().map(|b| format!("{b:02x}")).collect();
        let mut row = serde_json::json!({
            "path":path, "name":name, "library":library, "kind":kind,
            "public":!graph.private.contains(path), "sha256":sha256
        });
        if let Some(key) = key {
            row["key"] = key.as_str().into();
        }
        if let Some(index) = owner.filter(|_| detailed) {
            row["owner"] = index.as_str().into();
        }
        files.push(row);
    }
    if let Some(relative) = bindings.relative {
        return Ok(serde_json::json!({
            "format":"xumi-source-graph-v1", "files":files,
            "bindings":bindings.logical, "relative_bindings":relative
        }));
    }
    let mut result = serde_json::json!({"format":"xumi-sources-v1","files":files});
    if !bindings.logical.is_empty() {
        result["bindings"] = bindings.logical.into();
    }
    Ok(result)
}

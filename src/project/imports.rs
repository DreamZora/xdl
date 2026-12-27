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
    let mut libraries = BTreeSet::new();
    while let Some((path, expected)) = todo.pop() {
        let Ok(header) = syntax::header(&sources[&path]) else {
            continue;
        };
        let mut add = |item: Name, library: bool| -> std::result::Result<(), E> {
            let file = relative(&path, &item.text);
            if !sources.contains_key(&file) {
                sources.insert(file.clone(), read(&file, &path, item.at)?);
                todo.push((file, Some(library)));
            }
            Ok(())
        };
        match header {
            Header::Module { imports, .. } if expected != Some(true) => {
                for item in imports {
                    add(item.path, true)?;
                }
            }
            Header::Library { name, members }
                if expected != Some(false) && libraries.insert(name.text.clone()) =>
            {
                for item in members {
                    add(item.path, false)?;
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
    exports: BTreeMap<String, Arc<BTreeSet<String>>>,
}

impl Scope {
    pub(super) fn qualify(&self, name: &mut String) {
        if let Some(library) = &self.owner {
            *name = format!("{library}$${name}");
        }
    }

    pub(super) fn resolve(&self, name: &Name) -> Result<Name> {
        let mut resolved = name.clone();
        if let Some((lib, member)) = name.text.split_once('.') {
            let Some(exports) = self.exports.get(lib) else {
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
            resolved.text = format!("{lib}$${member}");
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

    pub fn index(sources: &Texts) -> Result<Self> {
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
            if let Header::Library { name, members } = &head {
                let public: BTreeSet<String> = members
                    .iter()
                    .filter(|m| m.public)
                    .map(|m| m.name.text.clone())
                    .collect();
                if let Some((first, _)) =
                    libs.insert(name.text.clone(), (path.as_str(), Arc::new(public)))
                {
                    return Err(problem(
                        path,
                        name,
                        "E_LIBRARY",
                        format!("duplicate library {}, also in {first}", name.text),
                    ));
                }
                catalog.libraries.insert(path.clone(), text.clone());
            }
            headers.insert(path.as_str(), head);
        }
        // Ownership comes from the declaring library, never file order.
        for (path, head) in &headers {
            let Header::Library { name, members } = head else {
                continue;
            };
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
                if let Some(first) = owners.insert(file.clone(), name.text.clone()) {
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
                let file = relative(path, &item.path.text);
                let Some((declared, public)) = libs.get(&item.name.text) else {
                    return Err(problem(
                        path,
                        &item.name,
                        "E_IMPORT",
                        format!("expected library {} in {file}", item.name.text),
                    ));
                };
                if *declared != file {
                    return Err(problem(
                        path,
                        &item.path,
                        "E_IMPORT",
                        format!(
                            "library {} is declared in {declared}, not {file}",
                            item.name.text
                        ),
                    ));
                }
                if let Some(owner) = &scope.owner {
                    edges
                        .entry(owner.clone())
                        .or_default()
                        .push((path, item.name.clone()));
                }
                scope.exports.insert(item.name.text, public.clone());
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
    let graph = Catalog::index(sources)?;
    let mut files = vec![];
    for (path, text) in sources {
        let (name, library, kind) = if let Some((name, scope)) = graph.modules.get(path) {
            (name.text.clone(), scope.owner.clone(), "module")
        } else {
            let Header::Library { name, .. } = syntax::header(text)? else {
                unreachable!()
            };
            (name.text.clone(), Some(name.text), "library")
        };
        let hash = Sha256::digest(text.as_bytes());
        let sha256: String = hash.iter().map(|b| format!("{b:02x}")).collect();
        files.push(serde_json::json!({
            "path":path, "name":name, "library":library, "kind":kind,
            "public":!graph.private.contains(path), "sha256":sha256
        }));
    }
    Ok(serde_json::json!({"format":"xdl-sources-v1","files":files}))
}

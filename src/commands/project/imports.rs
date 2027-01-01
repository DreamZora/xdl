//! Discover each package separately: an import cannot borrow its sibling's
//! search roots. Only exact, checked library bindings are merged for linking.
use super::*;
use crate::{extensions, libraries};
use xumi::project::{has_imports, valid_library_key};

pub(super) fn absolute(paths: &Paths) -> BTreeMap<String, String> {
    paths
        .iter()
        .map(|(k, p)| (k.clone(), p.to_str().unwrap().into()))
        .collect()
}

fn extension_error(e: impl ToString) -> Error {
    Error::new("E_EXTENSION", e.to_string())
}

pub(super) struct Extensions {
    pub public: Paths,
    pub lock: Value,
    pub files: BTreeMap<PathBuf, String>,
    registry: Option<extensions::Registry>,
    candidates: Paths,
    aliases: BTreeMap<String, String>,
}

impl Extensions {
    pub fn load(base: &Path, entries: Option<toml::Value>, extra: &[PathBuf]) -> Result<Self> {
        let mut aliases = BTreeMap::new();
        let mut dirs = vec![];
        let mut add = |value: &toml::Value, alias: Option<&str>| -> Result<()> {
            let raw = value
                .as_str()
                .ok_or_else(|| extension_error("expected an extension path"))?;
            let path = manifest::directory(base, raw)?;
            if let Some(name) = alias {
                if !valid_library_key(name) {
                    return Err(extension_error(format!("invalid alias {name}")));
                }
                aliases.insert(path.clone(), name.to_owned());
            }
            dirs.push(path.to_str().unwrap().to_owned());
            Ok(())
        };
        match entries {
            None => (),
            Some(toml::Value::Array(paths)) => {
                for p in paths {
                    add(&p, None)?;
                }
            }
            Some(toml::Value::Table(paths)) => {
                for (key, p) in paths {
                    add(&p, Some(&key))?;
                }
            }
            _ => return Err(extension_error("expected extension directories or aliases")),
        }
        dirs.extend(extra.iter().map(|p| p.to_string_lossy().into_owned()));
        let mut exact = BTreeMap::new();
        let registry = extensions::load(&dirs, &mut exact).map_err(extension_error)?;
        let mut lock = registry
            .as_ref()
            .map(|r| r.lock.clone())
            .unwrap_or_else(|| json!({"format":"xumi-extensions-v1","roots":{},"packages":{}}));
        let mut files = BTreeMap::new();
        let mut public = Paths::new();
        let mut roots = BTreeMap::new();
        let mut keys = BTreeMap::new();
        let mut candidates: Paths = exact.iter().map(|(k, p)| (k.clone(), p.into())).collect();
        let cwd = fs::canonicalize(".").map_err(extension_error)?;
        let exposed = lock["roots"].take();
        for (name, package) in lock["packages"].as_object_mut().unwrap() {
            let dir = crate::source_key(&cwd.join(package["path"].as_str().unwrap()));
            package["path"] = relative(base, &dir).into();
            for (file, hash) in package["files"].as_object().unwrap() {
                files.insert(dir.join(file), hash.as_str().unwrap().to_owned());
            }
            if exposed.get(name).is_none() {
                continue;
            }
            let alias = aliases.get(&dir).unwrap_or(name);
            if roots.insert(alias.clone(), name.clone()).is_some() {
                return Err(extension_error(format!("duplicate alias {alias}")));
            }
            for (key, path) in &exact {
                let Some(short) = key.strip_prefix(&format!("{name}.")) else {
                    continue;
                };
                let index = PathBuf::from(path);
                if package["files"].get(relative(&dir, &index)).is_none() {
                    continue;
                }
                let local = format!("{alias}.{short}");
                if public.insert(local.clone(), index.clone()).is_some()
                    || candidates
                        .insert(local.clone(), index.clone())
                        .is_some_and(|p| p != index)
                {
                    return Err(extension_error(format!(
                        "conflicting extension library {local}"
                    )));
                }
                keys.insert(local, key.clone());
            }
        }
        lock["roots"] = json!(roots);
        Ok(Self {
            public,
            lock,
            files,
            registry,
            candidates,
            aliases: keys,
        })
    }

    fn check(&self, graph: &Value, is_root: bool) -> Result<()> {
        let Some(registry) = &self.registry else {
            return Ok(());
        };
        // Alias keys are private to the manifest. Validate caller rights before
        // restoring canonical package keys for the native extension checker.
        let mut normalized = graph.clone();
        for field in ["bindings", "relative_bindings"] {
            for row in normalized[field].as_array_mut().unwrap() {
                let src = Path::new(row["source"].as_str().unwrap());
                let path = Path::new(row["path"].as_str().unwrap());
                let key = row["key"].as_str();
                if !self.files.contains_key(src) && self.files.contains_key(path) {
                    let allowed = is_root
                        && match key {
                            Some(k) => self.public.get(k).is_some_and(|p| p == path),
                            None => self.public.values().any(|p| p == path),
                        };
                    if !allowed {
                        return Err(Error::at(
                            "E_EXTENSION",
                            src,
                            format!(
                                "{}:{}: inaccessible library {}",
                                row["line"],
                                row["column"],
                                key.unwrap_or(path.to_str().unwrap())
                            ),
                        ));
                    }
                } else if self.files.contains_key(src)
                    && key.is_some_and(|k| self.aliases.get(k).is_some_and(|c| c != k))
                {
                    return Err(Error::at(
                        "E_EXTENSION",
                        src,
                        "project alias used inside extension",
                    ));
                }
            }
        }
        for field in ["bindings", "files"] {
            for row in normalized[field].as_array_mut().unwrap() {
                if let Some(name) = row["key"].as_str().and_then(|k| self.aliases.get(k)) {
                    row["key"] = name.clone().into();
                }
            }
        }
        registry.validate(&normalized).map_err(extension_error)?;
        Ok(())
    }
}

fn snapshot<'a>(texts: &'a mut BTreeMap<PathBuf, String>, path: &Path) -> Result<&'a str> {
    use std::collections::btree_map::Entry;
    Ok(match texts.entry(path.to_owned()) {
        Entry::Occupied(entry) => entry.into_mut(),
        Entry::Vacant(entry) => {
            entry.insert(fs::read_to_string(path).map_err(|e| Error::at("E_INPUT", path, e))?)
        }
    })
}

fn inventory(
    unit: &Unit,
    texts: &mut BTreeMap<PathBuf, String>,
    absent: &mut BTreeSet<String>,
    extensions: Option<&Extensions>,
    is_root: bool,
) -> Result<Option<Value>> {
    let mut exact = absolute(&unit.libraries);
    let mut sources = BTreeMap::new();
    for path in unit.sources() {
        sources.insert(
            path.to_str().unwrap().to_owned(),
            snapshot(texts, path)?.to_owned(),
        );
    }
    if let Some(ext) = extensions {
        if let Some(registry) = &ext.registry {
            registry
                .check_sources(sources.keys())
                .map_err(extension_error)?;
        }
        if is_root {
            for (key, p) in absolute(&ext.candidates) {
                if exact
                    .insert(key.clone(), p.clone())
                    .is_some_and(|prev| prev != p)
                {
                    return Err(Error::new(
                        "E_LIBRARY",
                        format!("conflicting extension library {key}"),
                    ));
                }
            }
        }
    }
    if !has_imports(&sources) {
        return Ok(None);
    }
    let roots: Vec<_> = unit
        .roots
        .iter()
        .map(|p| p.to_str().unwrap().to_owned())
        .collect();
    let names: Vec<_> = sources.keys().cloned().collect();
    let mut guard = crate::import_guard(names.iter());
    let selected = libraries::Selection::load(
        &mut sources,
        &exact,
        &roots,
        |p, _, _| libraries::probe(p).map_err(|e| Error::at("E_IO", Path::new(p), e)),
        |p, caller, at| {
            guard(p).map_err(|e| Error::new("E_LIBRARY", e))?;
            let path = Path::new(p);
            if manifest::file(path)? != path {
                return Err(Error::at(
                    "E_INPUT",
                    path,
                    format!(
                        "non-relocatable source at {caller}:{}:{}",
                        at.line, at.column
                    ),
                ));
            }
            snapshot(texts, path).map(str::to_owned)
        },
    )?;
    let fail = |e: xumi::Error| {
        Error::new(
            e.code,
            format!(
                "{}:{}:{}: {}",
                e.source.as_deref().unwrap_or(unit.source.to_str().unwrap()),
                e.at.line,
                e.at.column,
                e.message
            ),
        )
        .with("unit", unit.name.clone())
    };
    if let Some(e) = selected.error {
        return Err(fail(e));
    }
    let graph = selected.inventory(&sources, "source-graph").map_err(fail)?;
    if let Some(ext) = extensions {
        ext.check(&graph, is_root)?;
    }
    absent.extend(
        selected
            .candidates
            .into_iter()
            .filter_map(|(p, present)| (!present).then_some(p)),
    );
    Ok(Some(graph))
}

pub(super) fn discover(ws: &mut Workspace, extensions: Option<&Extensions>) -> Result<()> {
    let mut owners = BTreeMap::new();
    let id = |p: &Path| crate::file_id(p).map_err(|e| Error::at("E_INPUT", p, e));
    for unit in ws.units.values() {
        for source in unit.sources() {
            if let Some(first) = owners.insert(id(source)?, unit.name.clone()) {
                return Err(Error::at(
                    "E_DUPLICATE",
                    source,
                    format!("already declared by {first}"),
                ));
            }
        }
    }
    let mut known = BTreeMap::new();
    let mut libraries = Paths::new();
    let root = ws.root().name.clone();
    for unit in ws.units.values_mut() {
        for file in unit
            .tests
            .values()
            .chain(&unit.timing)
            .chain(unit.images.values())
        {
            snapshot(&mut ws.texts, file)?;
        }
        if let Some(mut graph) = inventory(
            unit,
            &mut ws.texts,
            &mut ws.absent,
            extensions,
            unit.name == root,
        )? {
            for row in graph["files"].as_array_mut().unwrap() {
                let path = PathBuf::from(row["path"].as_str().unwrap());
                let physical = id(&path)?;
                if let Some(owner) = owners.get(&physical) {
                    if *owner != unit.name || !row["library"].is_null() {
                        return Err(Error::at(
                            "E_VISIBILITY",
                            &path,
                            format!("{} cannot import a manifest module", unit.name),
                        )
                        .with("provider", owner.clone()));
                    }
                    continue;
                }
                let fields = row.as_object_mut().unwrap();
                fields.retain(|k, _| {
                    matches!(k.as_str(), "name" | "kind" | "public" | "key" | "library")
                });
                if let Some((prev, metadata)) = known.insert(physical, (path.clone(), row.clone()))
                {
                    if metadata["key"] != row["key"] {
                        return Err(Error::at("E_LIBRARY", &path, "conflicting library keys"));
                    }
                    if prev != path || metadata != *row {
                        return Err(Error::at(
                            "E_VISIBILITY",
                            &path,
                            "conflicting library declarations",
                        ));
                    }
                }
                unit.imports.insert(path, row.take());
            }
            let mut bindings = std::mem::take(graph["bindings"].as_array_mut().unwrap());
            // v1 locks order edges by caller spelling in the declaring unit.
            bindings.sort_by_cached_key(|row| {
                relative(unit.base(), Path::new(row["source"].as_str().unwrap()))
            });
            for row in &bindings {
                unit.libraries.insert(
                    row["key"].as_str().unwrap().to_owned(),
                    row["path"].as_str().unwrap().into(),
                );
            }
            unit.bindings = bindings;
        }
        for (key, path) in &unit.libraries {
            if let Some(other) = libraries.insert(key.clone(), path.clone()) {
                if &other != path {
                    return Err(Error::at(
                        "E_LIBRARY",
                        path,
                        format!("conflicting library {key}: {}", other.display()),
                    )
                    .with("key", key.clone()));
                }
            }
        }
    }
    for (path, text) in &ws.texts {
        let checksum = hash(text.as_bytes());
        if ws
            .hashes
            .insert(path.clone(), checksum.clone())
            .is_some_and(|old| old != checksum)
        {
            return Err(Error::at(
                "E_CHANGED",
                path,
                "package input changed during discovery",
            ));
        }
    }
    if let Some(ext) = extensions {
        for (path, expected) in &ext.files {
            if ws
                .hashes
                .insert(path.clone(), expected.clone())
                .is_some_and(|h| h != *expected)
            {
                return Err(Error::at(
                    "E_CHANGED",
                    path,
                    "extension changed during discovery",
                ));
            }
        }
    }
    Ok(())
}

//! Resolve declarative target packages. Only [files] entries named in libs
//! become Xumi sources; tools and all other inputs are data in the lock.
use super::{digest, hash, relative, valid_version, Error, Result};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};

const ROLES: [&str; 3] = ["device", "primitive", "toolchain"];

pub(super) struct Target {
    pub(super) lock: Value,
    pub(super) files: BTreeMap<PathBuf, String>,
    pub(super) libs: Vec<PathBuf>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Package {
    schema: u8,
    kind: String,
    name: String,
    version: String,
    #[serde(default)]
    config: toml::Table,
    #[serde(default)]
    files: BTreeMap<String, String>,
    #[serde(default)]
    libs: Vec<String>,
    #[serde(default)]
    requires: BTreeMap<String, Pin>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Pin {
    path: String,
    version: String,
}

fn invalid(path: &Path, message: impl std::fmt::Display) -> Error {
    Error::new("E_INPUT", format!("{}: {message}", path.display()))
}

fn input(manifest: &Path, raw: &str) -> Result<PathBuf> {
    if raw.is_empty() || Path::new(raw).is_absolute() {
        return Err(invalid(
            manifest,
            format!("expected relative package path, got {raw:?}"),
        ));
    }
    let path = manifest.with_file_name(raw);
    let file = path.canonicalize().map_err(|e| invalid(&path, e))?;
    if !file.is_file() || file.to_str().is_none() {
        return Err(invalid(&path, "not a package file"));
    }
    Ok(file)
}

// Neither TOML dates nor non-finite floats have a JSON lock representation.
fn json_compatible(item: &toml::Value) -> bool {
    match item {
        toml::Value::Datetime(_) => false,
        toml::Value::Float(n) => n.is_finite(),
        toml::Value::Array(items) => items.iter().all(json_compatible),
        toml::Value::Table(table) => table.values().all(json_compatible),
        _ => true,
    }
}

#[derive(Default)]
struct Loader {
    active: BTreeSet<PathBuf>,
    loaded: BTreeMap<PathBuf, String>,
    packages: BTreeMap<String, Value>,
    files: BTreeMap<PathBuf, String>,
    libs: Vec<PathBuf>,
}

impl Loader {
    fn load(&mut self, base: &Path, path: PathBuf) -> Result<String> {
        if let Some(name) = self.loaded.get(&path) {
            return Ok(name.clone());
        }
        if self.active.len() >= 128 {
            return Err(invalid(&path, "target dependency depth limit"));
        }
        if !self.active.insert(path.clone()) {
            return Err(invalid(&path, "target package cycle"));
        }
        let text = fs::read_to_string(&path).map_err(|e| invalid(&path, e))?;
        let mut pkg: Package = toml::from_str(&text).map_err(|e| invalid(&path, e))?;
        if pkg.schema != 1 || pkg.name.trim().is_empty() || !valid_version(&pkg.version) {
            return Err(invalid(
                &path,
                "expected schema 1, package name and numeric version x.y.z",
            ));
        }
        if !ROLES.contains(&pkg.kind.as_str()) && pkg.kind != "support" {
            return Err(invalid(
                &path,
                format!("unknown package kind {:?}", pkg.kind),
            ));
        }
        if pkg.config.contains_key("")
            || pkg.files.contains_key("")
            || pkg.requires.contains_key("")
        {
            return Err(invalid(&path, "expected nonempty package table keys"));
        }
        if !pkg.config.values().all(json_compatible) {
            return Err(invalid(&path, "config must be JSON-compatible"));
        }

        let mut requires = BTreeMap::new();
        for (name, pin) in pkg.requires {
            let dep = self.load(base, input(&path, &pin.path)?)?;
            let version = &self.packages[&dep]["version"];
            if dep != name || version != pin.version.as_str() {
                return Err(invalid(
                    &path,
                    format!("expected {name}@{}, got {dep}@{version}", pin.version),
                ));
            }
            requires.insert(name, pin.version);
        }
        if let Some(other) = self.packages.get(&pkg.name) {
            return Err(invalid(
                &path,
                format!("duplicate package {} also at {}", pkg.name, other["path"]),
            ));
        }

        let mut paths = BTreeMap::new();
        let mut files = BTreeMap::new();
        for (key, raw) in pkg.files {
            let file = input(&path, &raw)?;
            let checksum = digest(&file)?;
            files.insert(
                key.clone(),
                json!({"path": relative(base, &file), "sha256": checksum}),
            );
            self.files.insert(file.clone(), checksum);
            paths.insert(key, file);
        }
        // Lock order is by file ID even if libs is declared in a different order.
        pkg.libs.sort();
        let mut libs = Vec::new();
        for key in pkg.libs {
            let file = paths
                .remove(&key)
                .filter(|p| p.extension().is_some_and(|ext| ext == "xum"))
                .ok_or_else(|| {
                    invalid(
                        &path,
                        format!("libs must be distinct .xum keys from [files], got {key:?}"),
                    )
                })?;
            libs.push(relative(base, &file));
            self.libs.push(file);
        }

        let checksum = hash(text.as_bytes());
        let record = json!({
            "path": relative(base, &path), "sha256": checksum,
            "kind": pkg.kind, "version": pkg.version, "config": pkg.config,
            "files": files, "libs": libs, "requires": requires,
        });
        self.packages.insert(pkg.name.clone(), record);
        self.files.insert(path.clone(), checksum);
        self.active.remove(&path);
        self.loaded.insert(path, pkg.name.clone());
        Ok(pkg.name)
    }
}

pub(super) fn resolve(manifest: &Path, selection: &BTreeMap<String, String>) -> Result<Target> {
    if selection.len() != ROLES.len() || !ROLES.iter().all(|key| selection.contains_key(*key)) {
        return Err(invalid(
            manifest,
            "[target] requires exactly device, primitive, toolchain",
        ));
    }
    let mut loader = Loader::default();
    let mut selected = BTreeMap::new();
    for role in ROLES {
        let path = input(manifest, &selection[role])?;
        let name = loader.load(manifest.parent().unwrap(), path)?;
        let kind = &loader.packages[&name]["kind"];
        if kind != role {
            return Err(invalid(
                manifest,
                format!("{name}: expected {role}, got {kind}"),
            ));
        }
        selected.insert(role, name);
    }
    Ok(Target {
        lock: json!({"schema": 1, "selected": selected, "packages": loader.packages}),
        files: loader.files,
        libs: loader.libs,
    })
}

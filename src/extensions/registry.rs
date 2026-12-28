//! Read an explicit, closed set of extension inputs. Tools are data, never commands.
use super::{digest, hash, schema, Package, Registry};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Component, Path, PathBuf};
use xdl::project::valid_library_key;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    schema: u8,
    name: String,
    version: String,
    #[serde(default)]
    files: BTreeMap<String, String>,
    #[serde(default)]
    dependencies: BTreeMap<String, String>,
    #[serde(default)]
    libraries: BTreeMap<String, String>,
    #[serde(default)]
    tools: BTreeMap<String, String>,
    #[serde(default)]
    bindings: BTreeMap<String, Value>,
}

fn identifier(key: &str) -> bool {
    !key.contains('.') && valid_library_key(key)
}

fn directory(base: &Path, name: &str) -> Result<PathBuf, String> {
    if name.is_empty() || name.contains('\0') {
        return Err(format!("invalid package directory {name:?}"));
    }
    // Cancel parent components before following links, like ordinary source roots.
    let path = crate::source_key(&base.join(name));
    let root = path
        .canonicalize()
        .map_err(|e| format!("{}: {e}", path.display()))?;
    if !root.is_dir() || root.to_str().is_none() {
        return Err(format!(
            "{}: expected a UTF-8 package directory",
            path.display()
        ));
    }
    Ok(root)
}

// The lock stores no machine-specific absolute names. Both paths are canonical.
fn relative(base: &Path, path: &Path) -> Result<String, String> {
    let common = base.iter().zip(path).take_while(|(a, b)| a == b).count();
    if common == 0 {
        return Err(format!(
            "{}: no common root with {}",
            path.display(),
            base.display()
        ));
    }
    let mut result = PathBuf::new();
    for _ in base.iter().skip(common) {
        result.push("..");
    }
    result.extend(path.iter().skip(common));
    if result.as_os_str().is_empty() {
        result.push(".");
    }
    result
        .into_os_string()
        .into_string()
        .map_err(|_| "non-UTF-8 lock path".into())
}

#[cfg(unix)]
type FileId = (u64, u64);
#[cfg(not(unix))]
type FileId = PathBuf;

#[derive(Default)]
struct Loader {
    owners: BTreeMap<FileId, PathBuf>,
    active: Vec<PathBuf>,
    loaded: BTreeMap<PathBuf, String>,
    packages: BTreeMap<String, Package>,
    versions: BTreeMap<String, String>,
}

impl Loader {
    fn claim(&mut self, path: &Path) -> Result<(), String> {
        let error = |e| format!("{}: {e}", path.display());
        if !fs::symlink_metadata(path).map_err(error)?.is_file()
            || path.canonicalize().map_err(error)? != path
        {
            return Err(format!("indirect or non-regular input {}", path.display()));
        }
        let id = crate::file_id(path).map_err(error)?;
        if let Some(first) = self.owners.insert(id, path.to_owned()) {
            return Err(format!(
                "duplicate package input {} also used as {}",
                path.display(),
                first.display()
            ));
        }
        Ok(())
    }

    fn read(&mut self, root: &Path, manifest: &Path) -> Result<(Manifest, Package), String> {
        self.claim(manifest)?;
        let raw = fs::read_to_string(manifest).map_err(|e| e.to_string())?;
        let mut doc: Manifest = toml::from_str(&raw).map_err(|e| e.to_string())?;
        let mut version = doc.version.split('.');
        if doc.schema != 1
            || !valid_library_key(&doc.name)
            || version.clone().count() != 3
            || !version.all(|s| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()))
        {
            return Err("expected schema 1, name and numeric major.minor.patch".into());
        }
        if doc.files.is_empty() && doc.dependencies.is_empty() && doc.bindings.is_empty() {
            return Err("empty extension".into());
        }
        let mut files = BTreeMap::new();
        let mut hashes = BTreeMap::from([(manifest.to_owned(), hash(raw.as_bytes()))]);
        for (id, entry) in &doc.files {
            if !identifier(id)
                || entry.is_empty()
                || entry.contains('\0')
                || Path::new(entry)
                    .components()
                    .any(|p| !matches!(p, Component::Normal(_) | Component::CurDir))
            {
                return Err(format!(
                    "invalid file ID or nonlocal path files.{id}={entry:?}"
                ));
            }
            let path = crate::source_key(&root.join(entry));
            self.claim(&path)?;
            hashes.insert(path.clone(), digest(&path)?);
            files.insert(id.clone(), path);
        }
        let reference = |section: &str, name: &str, id: &str, suffix: &str| {
            files
                .get(id)
                .filter(|path| path.extension().is_some_and(|ext| ext == suffix))
                .ok_or_else(|| format!("{section}.{name} requires the ID of a .{suffix} file"))
        };
        let mut libraries = BTreeMap::new();
        for (name, id) in &doc.libraries {
            if !valid_library_key(name) {
                return Err(format!("invalid library name {name:?}"));
            }
            libraries.insert(
                name.clone(),
                reference("libraries", name, id, "xdl")?.clone(),
            );
        }
        for (name, id) in &doc.tools {
            if !identifier(name) {
                return Err(format!("invalid tool name {name:?}"));
            }
            reference("tools", name, id, "py")?;
        }
        for (name, spec) in &doc.bindings {
            if !identifier(name) {
                return Err(format!("invalid binding name {name:?}"));
            }
            schema::validate(spec, &files).map_err(|e| format!("bindings.{name}: {e}"))?;
        }
        let pkg = Package {
            directory: root.to_owned(),
            files,
            libraries,
            dependencies: doc.dependencies.keys().cloned().collect(),
            hashes,
            bindings: std::mem::take(&mut doc.bindings),
        };
        Ok((doc, pkg))
    }

    fn visit(&mut self, root: PathBuf) -> Result<String, String> {
        if let Some(name) = self.loaded.get(&root) {
            return Ok(name.clone());
        }
        if self.active.contains(&root) {
            return Err(format!(
                "extension cycle: {:?} -> {}",
                self.active,
                root.display()
            ));
        }
        if self.active.len() == 128 {
            return Err(format!(
                "{}: extension dependency depth limit",
                root.display()
            ));
        }
        let path = root.join("package.toml");
        let (doc, pkg) = self
            .read(&root, &path)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        let name = doc.name;
        if let Some(other) = self.packages.get(&name) {
            return Err(format!(
                "conflicting extension {name}: {}, {}",
                other.directory.display(),
                root.display()
            ));
        }
        self.packages.insert(name.clone(), pkg);
        self.versions.insert(name.clone(), doc.version);
        self.active.push(root.clone());
        for (dep, entry) in doc.dependencies {
            if !valid_library_key(&dep) || !Path::new(&entry).is_relative() {
                return Err(format!(
                    "{}: expected relative package directory for {dep}",
                    path.display()
                ));
            }
            let folder = directory(&root, &entry)
                .map_err(|e| format!("{}: dependencies.{dep}: {e}", path.display()))?;
            let actual = self.visit(folder)?;
            if dep != actual {
                return Err(format!(
                    "{}: expected dependency {dep}, got {actual}",
                    path.display()
                ));
            }
        }
        self.active.pop();
        self.loaded.insert(root, name.clone());
        Ok(name)
    }
}

fn resolve(base: &Path, dirs: &[String]) -> Result<Registry, String> {
    let mut loader = Loader::default();
    let mut directories = BTreeSet::new();
    for path in dirs {
        if !directories.insert(directory(base, path)?) {
            return Err(format!("duplicate extension directory {path}"));
        }
    }
    let mut roots = BTreeSet::new();
    for dir in directories {
        roots.insert(loader.visit(dir)?);
    }
    let mut keys = BTreeSet::new();
    let mut packages = BTreeMap::new();
    for (name, pkg) in &loader.packages {
        for short in pkg.libraries.keys() {
            let key = format!("{name}.{short}");
            if !keys.insert(key.clone()) {
                return Err(format!("ambiguous exported library {key}"));
            }
        }
        let mut files = BTreeMap::new();
        for (path, digest) in &pkg.hashes {
            let local = path
                .strip_prefix(&pkg.directory)
                .map_err(|e| e.to_string())?;
            let key = local
                .iter()
                .map(|part| part.to_string_lossy())
                .collect::<Vec<_>>()
                .join("/");
            files.insert(key, digest);
        }
        packages.insert(
            name,
            json!({
                "version": loader.versions[name],
                "path": relative(base, &pkg.directory)?,
                "dependencies": pkg.dependencies,
                "files": files,
            }),
        );
    }
    let lock = json!({
        "format": "xdl-extensions-v1",
        "roots": roots.iter().map(|k| (k, k)).collect::<BTreeMap<_,_>>(),
        "packages": packages,
    });
    Ok(Registry {
        roots,
        packages: loader.packages,
        lock,
    })
}

pub(super) fn load(dirs: &[String]) -> Result<Registry, String> {
    let base = fs::canonicalize(".").map_err(|e| format!("E_EXTENSION: current directory: {e}"))?;
    resolve(&base, dirs).map_err(|e| format!("E_EXTENSION: {e}"))
}

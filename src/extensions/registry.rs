//! Read an explicit, closed set of extension inputs. Tools are data, never commands.
use super::{digest, hash, schema, tasks::Task, Package, Registry};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Component, Path, PathBuf};
use xumi::project::valid_library_key;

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
    tools: Option<BTreeMap<String, String>>,
    tasks: Option<BTreeMap<String, Task>>,
    #[serde(default)]
    bindings: BTreeMap<String, Value>,
}

pub(super) fn identifier(key: &str) -> bool {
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
            || (!super::resolved_without_links(path) && path.canonicalize().map_err(error)? != path)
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
        if !matches!(doc.schema, 1 | 2)
            || !valid_library_key(&doc.name)
            || version.clone().count() != 3
            || !version.all(|s| !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()))
        {
            return Err("expected schema 1 or 2, name and numeric major.minor.patch".into());
        }
        if doc.schema == 1 && doc.tasks.is_some() || doc.schema == 2 && doc.tools.is_some() {
            return Err(
                "schema 1 accepts legacy tools only; schema 2 accepts declarative tasks only"
                    .into(),
            );
        }
        let tools = doc.tools.take().unwrap_or_default();
        let tasks = doc.tasks.take().unwrap_or_default();
        if doc.files.is_empty()
            && doc.dependencies.is_empty()
            && doc.bindings.is_empty()
            && tasks.is_empty()
        {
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
                reference("libraries", name, id, "xum")?.clone(),
            );
        }
        for (name, id) in &tools {
            if !identifier(name) {
                return Err(format!("invalid tool name {name:?}"));
            }
            reference("tools", name, id, "py")?;
        }
        for (name, task) in &tasks {
            task.validate(name, &files)
                .map_err(|e| format!("tasks.{name}: {e}"))?;
        }
        for (name, spec) in &doc.bindings {
            if !identifier(name) {
                return Err(format!("invalid binding name {name:?}"));
            }
            schema::validate(spec, &files).map_err(|e| format!("bindings.{name}: {e}"))?;
        }
        let pkg = Package {
            schema: doc.schema,
            tasks,
            legacy: tools.into_keys().collect(),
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
    // Preserve the exact legacy lock encoding even for an all-data v1 graph.
    let v2 = loader.packages.values().any(|p| p.schema == 2);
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
        let mut entry = json!({
            "version": loader.versions[name],
            "path": relative(base, &pkg.directory)?,
            "dependencies": pkg.dependencies,
            "files": files,
        });
        if v2 {
            entry["schema"] = json!(pkg.schema);
            entry["tasks"] = json!(pkg.tasks.keys().collect::<Vec<_>>());
        }
        packages.insert(name, entry);
    }
    let lock = json!({
        "format": if v2 { "xumi-extensions-v2" } else { "xumi-extensions-v1" },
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

// The Python writer escapes non-ASCII characters and DEL, including UTF-16
// surrogate pairs. All other JSON escaping is already done by serde_json.
fn python_escapes(pretty: &str) -> String {
    use std::fmt::Write;
    let mut out = String::with_capacity(pretty.len());
    for unit in pretty.encode_utf16() {
        if unit < 0x7f {
            out.push(unit as u8 as char);
        } else {
            write!(out, "\\u{unit:04x}").unwrap();
        }
    }
    out
}

/// Compare known serializations directly. Deserializing into a map would
/// silently discard duplicate keys, accepting an ambiguous lock.
pub(super) fn check_lock(lock: &Value, path: &str) -> Result<(), String> {
    let error = |e: String| format!("{path}: E_LOCK: {e}");
    let raw = fs::read_to_string(path).map_err(|e| error(e.to_string()))?;
    let raw = if raw.contains('\r') {
        raw.replace("\r\n", "\n")
    } else {
        raw
    };
    let text = raw.strip_suffix('\n').unwrap_or(&raw);
    let pretty = serde_json::to_string_pretty(lock).map_err(|e| error(e.to_string()))?;
    if text == pretty
        || text == serde_json::to_string(lock).map_err(|e| error(e.to_string()))?
        || text == python_escapes(&pretty)
    {
        Ok(())
    } else {
        Err(error(
            "extension declarations, content or lock encoding changed".into(),
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Fixture(PathBuf);
    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }
    impl Fixture {
        fn new() -> Self {
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            let dir = std::env::temp_dir().join(format!(
                "xumi registry {} {}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&dir).unwrap();
            Self(dir.canonicalize().unwrap())
        }
        fn write(&self, dir: &str, name: &str, dependencies: &str) -> PathBuf {
            let package = self.0.join(dir);
            fs::create_dir_all(package.join("src")).unwrap();
            fs::write(package.join("src/L.xum"), "library L {}\n").unwrap();
            fs::write(
                package.join("tool.py"),
                "raise Exception('must never run')\n",
            )
            .unwrap();
            let path = package.join("package.toml");
            fs::write(
                &path,
                format!(
                    r#"schema = 1
name = "{name}"
version = "1.2.3"
[files]
index = "src/L.xum"
script = "tool.py"
[libraries]
logic = "index"
[tools]
run = "script"
[dependencies]
{dependencies}
"#
                ),
            )
            .unwrap();
            path
        }
        fn load(&self, dirs: &[&str]) -> Result<Registry, String> {
            let dirs = dirs.iter().map(|s| s.to_string()).collect::<Vec<_>>();
            resolve(&self.0, &dirs)
        }
    }

    #[test]
    fn check_writer_and_session_lock_encodings() {
        let tmp = Fixture::new();
        let file = tmp.0.join("test.lock");
        let path = file.to_str().unwrap();
        let lock = json!({"roots": ["示例", "𠀀"]});
        let pretty = serde_json::to_string_pretty(&lock).unwrap();
        let escaped = python_escapes(&pretty);
        assert!(escaped.contains(r"\ud840\udc00"));
        for encoding in [pretty, escaped, lock.to_string()] {
            for suffix in ["", "\n", "\r\n"] {
                fs::write(path, format!("{encoding}{suffix}")).unwrap();
                check_lock(&lock, path).unwrap();
            }
            fs::write(path, format!(" {encoding}")).unwrap();
            assert!(check_lock(&lock, path).unwrap_err().contains("E_LOCK"));
        }
    }

    #[test]
    fn roots_and_private_diamond_have_one_relocatable_lock() {
        let tmp = Fixture::new();
        let dependency = r#""leaf.ops" = "../shared""#;
        tmp.write("shared", "leaf.ops", "");
        tmp.write("my logic", "lab.a", dependency);
        tmp.write("用户", "lab.b", dependency);
        let selected = tmp.load(&["用户", "my logic"]).unwrap();
        assert_eq!(
            selected.lock["roots"],
            json!({"lab.a":"lab.a","lab.b":"lab.b"})
        );
        assert_eq!(selected.packages.len(), 3);
        let locked = &selected.lock["packages"]["lab.a"];
        assert_eq!(locked["dependencies"], json!(["leaf.ops"]));
        assert_eq!(locked["path"], "my logic");
        assert_eq!(locked["files"]["src/L.xum"], hash("library L {}\n"));
        assert!(!selected.lock.to_string().contains(tmp.0.to_str().unwrap()));
        let moved = Fixture::new();
        for dir in ["my logic", "用户", "shared"] {
            fs::rename(tmp.0.join(dir), moved.0.join(dir)).unwrap();
        }
        let dirs = ["x/../my logic", "用户"];
        assert_eq!(moved.load(&dirs).unwrap().lock, selected.lock);
        fs::write(moved.0.join("shared/tool.py"), "updated").unwrap();
        assert_ne!(moved.load(&dirs).unwrap().lock, selected.lock);
    }

    #[test]
    fn rejects_ambiguous_identities_and_bad_dependencies() {
        let tmp = Fixture::new();
        tmp.write("a", "same", "");
        tmp.write("b", "same", "");
        assert!(tmp
            .load(&["a", "b"])
            .err()
            .unwrap()
            .contains("conflicting extension"));
        assert!(tmp
            .load(&["a", "b/../a"])
            .err()
            .unwrap()
            .contains("duplicate extension"));
        tmp.write("b", "other", "missing = '../a'");
        assert!(tmp
            .load(&["b"])
            .err()
            .unwrap()
            .contains("expected dependency missing"));
        tmp.write("b", "other", "same = '../a'");
        tmp.write("a", "same", "other = '../b'");
        assert!(tmp.load(&["b"]).err().unwrap().contains("extension cycle"));
        tmp.write("a", "same", "");
        assert!(tmp.load(&["b"]).is_ok());
    }

    #[test]
    fn refuses_invalid_types_paths_and_file_roles() {
        let tmp = Fixture::new();
        let manifest = tmp.write("a", "test", "");
        let original = fs::read_to_string(&manifest).unwrap();
        for (old, new) in [
            ("schema = 1", "schema = true"),
            ("schema = 1", "schema = 2"),
            ("test", "test."),
            ("1.2.3", "1.2.*"),
            ("[files]", "unknown = 1\n[files]"),
            ("src/L.xum", "../a/src/L.xum"),
            ("src/L.xum", "/absolute"),
            ("src/L.xum", "src"),
            ("src/L.xum", "missing"),
            ("logic = \"index\"", "logic = \"script\""),
            ("run = \"script\"", "run = \"index\""),
            ("run = \"script\"", "run = \"undeclared\""),
            ("[dependencies]", "[bindings.x]\ncell = 1"),
        ] {
            fs::write(&manifest, original.replace(old, new)).unwrap();
            assert!(tmp.load(&["a"]).is_err(), "{new}");
        }
    }

    #[cfg(unix)]
    #[test]
    fn rejects_linked_members_but_normalizes_directory_arguments_first() {
        use std::os::unix::fs::symlink;
        let tmp = Fixture::new();
        tmp.write("a", "root", "other = 'link/../../b'");
        tmp.write("b", "other", "");
        symlink(&tmp.0, tmp.0.join("a/link")).unwrap();
        let source = tmp.0.join("a/src/L.xum");
        let member = tmp.0.join("b/src/L.xum");
        let dirs = ["a/link/../..//a"];
        assert!(tmp.load(&dirs).is_ok());
        fs::remove_file(&member).unwrap();
        symlink(&source, &member).unwrap();
        assert!(tmp.load(&dirs).err().unwrap().contains("indirect"));
        fs::remove_file(&member).unwrap();
        fs::hard_link(source, member).unwrap();
        assert!(tmp
            .load(&dirs)
            .err()
            .unwrap()
            .contains("duplicate package input"));
    }
}

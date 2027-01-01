//! Read explicit dependencies once in postorder, sharing diamond leaves.
//! All subsequent compilation uses these bytes, never a second disk lookup.
use super::*;
use serde::Deserialize;
use xumi::fabric::profile::{Profile, REVISION};
use xumi::project::valid_library_key;

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Package {
    name: String,
    version: String,
}

#[derive(Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Pin {
    path: String,
    version: String,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(deny_unknown_fields)]
struct Implementation {
    opt: Profile,
}

#[derive(Clone, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
struct Config {
    name: String,
    top: Option<String>,
    source: Option<String>,
    libs: Option<Vec<String>>,
    tests: Option<BTreeMap<String, String>>,
    params: xumi::Parameters,
    implementation: Option<Implementation>,
}

#[derive(Clone, Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
struct Manifest {
    config: Vec<Config>,
    version: u8,
    top: String,
    source: String,
    package: Option<Package>,
    dependencies: BTreeMap<String, Pin>,
    libs: Vec<String>,
    timing: Vec<String>,
    tests: BTreeMap<String, String>,
    images: BTreeMap<String, String>,
    params: xumi::Parameters,
    libraries: BTreeMap<String, String>,
    library_roots: Vec<String>,
    extensions: Option<toml::Value>,
    target: Option<BTreeMap<String, String>>,
    implementation: Option<Implementation>,
}

// Freeze the root manifest once. Every requested entry starts from its
// declared defaults, never from the effects of the preceding entry.
pub(super) struct Root {
    path: PathBuf,
    doc: Manifest,
    entries: Vec<Config>,
    checksum: String,
    implementation_lock: Value,
}

impl Root {
    pub fn read(path: &Path) -> Result<Self> {
        let path = file(path)?;
        let text = fs::read_to_string(&path).map_err(|e| Error::at("E_INPUT", &path, e))?;
        let mut doc: Manifest =
            toml::from_str(&text).map_err(|e| Error::at("E_MANIFEST", &path, e))?;
        // Only the original root can write a lock. Include its default and
        // all explicit overrides so that every selection verifies the same file.
        let mut implementation_lock = Value::Null;
        if let Some(settings) = doc.implementation {
            implementation_lock["opt"] = json!(settings.opt);
        }
        let mut seen = BTreeSet::new();
        for item in &doc.config {
            if !identifier(&item.name) || !seen.insert(&item.name) {
                return Err(Error::at(
                    "E_CONFIG",
                    &path,
                    format!("expected unique config name, got {:?}", item.name),
                ));
            }
            if let Some(settings) = item.implementation {
                implementation_lock["config"][&item.name] = json!(settings.opt);
            }
        }
        if !implementation_lock.is_null() {
            implementation_lock["revision"] = REVISION.into();
        }
        Ok(Self {
            path,
            entries: std::mem::take(&mut doc.config),
            doc,
            checksum: hash(text.as_bytes()),
            implementation_lock,
        })
    }

    pub fn names(&self) -> impl Iterator<Item = &str> {
        self.entries.iter().map(|item| item.name.as_str())
    }

    fn select(&self, name: Option<&str>) -> Result<(Manifest, Option<Value>)> {
        let mut doc = self.doc.clone();
        let mut source = "project";
        if let Some(name) = name {
            let item = self
                .entries
                .iter()
                .find(|item| item.name == name)
                .ok_or_else(|| {
                    Error::at("E_CONFIG", &self.path, format!("unknown config {name}"))
                })?;
            let item = item.clone();
            doc.top = item.top.unwrap_or(doc.top);
            doc.source = item.source.unwrap_or(doc.source);
            doc.libs = item.libs.unwrap_or(doc.libs);
            doc.tests = item.tests.unwrap_or(doc.tests);
            doc.params.extend(item.params);
            if let Some(settings) = item.implementation {
                doc.implementation = Some(settings);
                source = "config";
            }
        }
        let implementation = doc
            .implementation
            .map(|settings| json!({"opt":settings.opt,"source":source,"revision":REVISION}));
        Ok((doc, implementation))
    }
}

pub(super) struct Unit {
    pub name: String,
    pub manifest: PathBuf,
    pub top: String,
    pub source: PathBuf,
    pub libs: Vec<PathBuf>,
    pub timing: Vec<PathBuf>,
    pub tests: Paths,
    pub params: xumi::Parameters,
    pub dependencies: BTreeSet<String>,
    pub images: Paths,
    pub libraries: Paths,
    pub roots: BTreeSet<PathBuf>,
    pub imports: BTreeMap<PathBuf, Value>,
    pub bindings: Vec<Value>,
    pub target: Value,
    pub extensions: Value,
    version: Option<String>,
    target_files: Vec<PathBuf>,
    pub extension_files: BTreeSet<PathBuf>,
}

impl Unit {
    pub fn base(&self) -> &Path {
        self.manifest.parent().unwrap()
    }
    pub fn sources(&self) -> impl Iterator<Item = &PathBuf> {
        std::iter::once(&self.source).chain(&self.libs)
    }

    fn files(&self, compiler_only: bool) -> impl Iterator<Item = &PathBuf> {
        std::iter::once(&self.manifest)
            .chain(self.sources())
            .chain(&self.timing)
            .chain(self.tests.values())
            .chain(self.libraries.values())
            .chain(self.imports.keys())
            .chain(&self.target_files)
            .chain(self.extension_files.iter().filter(move |_| !compiler_only))
    }

    pub fn edges(&self, base: &Path) -> Vec<Value> {
        let mut edges = self.bindings.clone();
        for edge in &mut edges {
            for k in ["path", "source"] {
                edge[k] = relative(base, Path::new(edge[k].as_str().unwrap())).into();
            }
        }
        edges
    }
}

fn identifier(name: &str) -> bool {
    !name.contains('.') && valid_library_key(name)
}

fn check_version(name: &str, version: &str, path: &Path) -> Result<()> {
    if !identifier(&name.replace('-', "_")) || name.starts_with('-') || !valid_version(version) {
        return Err(Error::at(
            "E_PACKAGE",
            path,
            format!("expected package name and exact version x.y.z, got {name}@{version}"),
        ));
    }
    Ok(())
}

pub(super) fn file(path: &Path) -> Result<PathBuf> {
    let resolved = path
        .canonicalize()
        .map_err(|e| Error::at("E_INPUT", path, e))?;
    if !resolved.is_file() || resolved.to_str().is_none() {
        return Err(Error::at(
            "E_INPUT",
            path,
            "expected a file with a UTF-8 path",
        ));
    }
    Ok(resolved)
}

fn select(base: &Path, raw: &str, ext: &str) -> Result<PathBuf> {
    let input = Path::new(raw);
    if input.is_absolute()
        || raw.chars().any(char::is_control)
        || input.extension().is_none_or(|e| e != ext)
    {
        return Err(Error::at(
            "E_INPUT",
            base,
            format!("expected relative .{ext} path, got {raw:?}"),
        ));
    }
    file(&base.join(input))
}

pub(super) fn directory(base: &Path, raw: &str) -> Result<PathBuf> {
    if raw.is_empty() || Path::new(raw).is_absolute() || raw.chars().any(char::is_control) {
        return Err(Error::at(
            "E_INPUT",
            base,
            format!("expected a relative directory, got {raw:?}"),
        ));
    }
    let path = crate::source_key(&base.join(raw));
    let dir = path
        .canonicalize()
        .map_err(|e| Error::at("E_INPUT", &path, e))?;
    if !dir.is_dir() || dir.to_str().is_none() {
        return Err(Error::at("E_INPUT", &dir, "expected a UTF-8 directory"));
    }
    Ok(dir)
}

fn image(base: &Path, key: &str, raw: &str) -> Result<PathBuf> {
    if !identifier(key)
        || raw.is_empty()
        || raw == "-"
        || raw.chars().any(char::is_control)
        || Path::new(raw).is_absolute()
    {
        return Err(Error::at(
            "E_IMAGE",
            base,
            format!("invalid image binding {key}={raw:?}"),
        ));
    }
    let mut path = base.to_owned();
    for part in Path::new(raw).components() {
        path.push(part);
        if path.is_symlink() {
            return Err(Error::at(
                "E_IMAGE",
                &path,
                format!("symbolic link in {key}={raw}"),
            ));
        }
    }
    file(&path)
}

#[derive(Default)]
pub(super) struct Workspace {
    pub units: BTreeMap<String, Unit>,
    pub hashes: BTreeMap<PathBuf, String>,
    pub texts: BTreeMap<PathBuf, String>,
    pub absent: BTreeSet<String>,
    order: Vec<String>,
    pub implementation: Option<Value>,
    implementation_lock: Value,
}

#[derive(Default)]
struct Loader {
    ws: Workspace,
    loaded: BTreeMap<PathBuf, String>,
    visiting: Vec<PathBuf>,
    owners: BTreeMap<PathBuf, String>,
    names: Paths,
    extensions: Option<imports::Extensions>,
}

impl Loader {
    fn visit(
        &mut self,
        path: PathBuf,
        extra: &[PathBuf],
        root: Option<(&Root, Option<&str>)>,
    ) -> Result<String> {
        if let Some(name) = self.loaded.get(&path) {
            return Ok(name.clone());
        }
        if self.visiting.contains(&path) {
            return Err(Error::at(
                "E_CYCLE",
                &path,
                format!("package cycle: {:?}", self.visiting),
            ));
        }
        if self.visiting.len() >= 128 {
            return Err(Error::at("E_PACKAGE", &path, "dependency depth limit"));
        }
        let base = path.parent().unwrap();
        let is_root = self.visiting.is_empty();
        let (doc, checksum) = match root {
            Some((root, name)) => {
                let (doc, implementation) = root.select(name)?;
                self.ws.implementation = implementation;
                self.ws.implementation_lock = root.implementation_lock.clone();
                (doc, root.checksum.clone())
            }
            None => {
                let root = Root::read(&path)?;
                if !root.implementation_lock.is_null() {
                    return Err(Error::at(
                        "E_MANIFEST",
                        &path,
                        "only the root project and its configurations may select an implementation profile",
                    ));
                }
                (root.doc, root.checksum)
            }
        };
        self.ws.hashes.insert(path.clone(), checksum);
        if doc.version != 1
            || !identifier(&doc.top)
            || doc.params.keys().any(|k| !identifier(k))
            || doc.tests.contains_key("")
        {
            return Err(Error::at(
                "E_MANIFEST",
                &path,
                "expected version = 1, a top module, natural or boolean parameters and named tests",
            ));
        }
        let (name, version) = match doc.package {
            Some(pkg) => {
                check_version(&pkg.name, &pkg.version, &path)?;
                (pkg.name, Some(pkg.version))
            }
            None if is_root => ("@root".into(), None),
            None => {
                return Err(Error::at(
                    "E_PACKAGE",
                    &path,
                    "expected [package] name and version",
                ))
            }
        };
        if let Some(first) = self.names.insert(name.clone(), path.clone()) {
            return Err(Error::at(
                "E_PACKAGE",
                &path,
                format!("duplicate package {name}: {}", first.display()),
            ));
        }
        let paths = |values: Vec<String>, suffix: &str| -> Result<Vec<PathBuf>> {
            let mut files = values
                .iter()
                .map(|s| select(base, s, suffix))
                .collect::<Result<Vec<_>>>()?;
            files.sort();
            Ok(files)
        };
        let source = select(base, &doc.source, "xum")?;
        let mut libs = paths(doc.libs, "xum")?;
        let timing = paths(doc.timing, "xumt")?;
        let tests = doc
            .tests
            .into_iter()
            .map(|(key, p)| Ok((key, select(base, &p, "jsonl")?)))
            .collect::<Result<Paths>>()?;
        let mut target = Value::Null;
        let mut target_files = vec![];
        if let Some(selection) = doc.target {
            if !is_root {
                return Err(Error::at(
                    "E_TARGET",
                    &path,
                    "only the root selects a target",
                ));
            }
            let resolved = targets::resolve(&path, &selection)?;
            target = resolved.lock;
            target_files.extend(resolved.files.keys().cloned());
            self.ws.hashes.extend(resolved.files);
            libs.extend(resolved.libs);
        }
        for p in std::iter::once(&source)
            .chain(&libs)
            .chain(&timing)
            .chain(tests.values())
        {
            if let Some(first) = self.owners.insert(p.clone(), name.clone()) {
                return Err(Error::at(
                    "E_DUPLICATE",
                    p,
                    format!("duplicate file in {name} and {first}"),
                ));
            }
        }

        let roots = doc
            .library_roots
            .iter()
            .map(|s| directory(base, s))
            .collect::<Result<_>>()?;
        let mut libraries = Paths::new();
        let mut extensions = Value::Null;
        let mut extension_files = BTreeSet::new();
        if doc.extensions.is_some() || !extra.is_empty() {
            if !is_root {
                return Err(Error::at(
                    "E_EXTENSION",
                    &path,
                    "only the root selects extensions",
                ));
            }
            let resolved = imports::Extensions::load(base, doc.extensions, extra)?;
            libraries = resolved.public.clone();
            extension_files.extend(resolved.files.keys().cloned());
            extensions = resolved.lock.clone();
            self.extensions = Some(resolved);
        }
        for (key, raw) in doc.libraries {
            if !valid_library_key(&key) {
                return Err(Error::at(
                    "E_LIBRARY",
                    &path,
                    format!("invalid library key {key}"),
                ));
            }
            if libraries
                .insert(key.clone(), select(base, &raw, "xum")?)
                .is_some()
            {
                return Err(Error::at(
                    "E_LIBRARY",
                    &path,
                    format!("duplicate extension library {key}"),
                ));
            }
        }
        let images = doc
            .images
            .into_iter()
            .map(|(key, p)| Ok((key.clone(), image(base, &key, &p)?)))
            .collect::<Result<_>>()?;

        self.visiting.push(path.clone());
        let mut dependencies = BTreeSet::new();
        for (dep, pin) in doc.dependencies {
            check_version(&dep, &pin.version, &path)?;
            let resolved = self.visit(select(base, &pin.path, "toml")?, &[], None)?;
            let pkg = &self.ws.units[&resolved];
            if dep != resolved || pkg.version.as_ref() != Some(&pin.version) {
                return Err(Error::at(
                    "E_PACKAGE",
                    &path,
                    format!(
                        "expected {dep}@{}, got {resolved}@{}",
                        pin.version,
                        pkg.version.as_deref().unwrap()
                    ),
                ));
            }
            dependencies.insert(dep);
        }
        self.visiting.pop();
        self.loaded.insert(path.clone(), name.clone());
        self.ws.order.push(name.clone());
        self.ws.units.insert(
            name.clone(),
            Unit {
                name: name.clone(),
                version,
                manifest: path,
                top: doc.top,
                source,
                libs,
                timing,
                tests,
                params: doc.params,
                dependencies,
                images,
                roots,
                libraries,
                target,
                target_files,
                extensions,
                extension_files,
                imports: BTreeMap::new(),
                bindings: vec![],
            },
        );
        Ok(name)
    }
}

impl Workspace {
    pub fn report_implementation(&self, report: &mut Value) {
        if let Some(settings) = &self.implementation {
            report["implementation"] = settings.clone();
        }
    }

    pub fn configured(root: &Root, extra: &[PathBuf], name: Option<&str>) -> Result<Self> {
        let mut loader = Loader::default();
        loader.visit(root.path.clone(), extra, Some((root, name)))?;
        let mut ws = loader.ws;
        imports::discover(&mut ws, loader.extensions.as_ref())?;
        let mut images = Paths::new();
        let mut other = BTreeSet::new();
        for unit in ws.units.values() {
            for (k, p) in &unit.images {
                if let Some(first) = images.insert(k.clone(), p.clone()) {
                    if &first != p {
                        return Err(Error::at(
                            "E_IMAGE",
                            p,
                            format!("{k} also selects {}", first.display()),
                        ));
                    }
                }
            }
            for p in unit.files(false) {
                other.insert(p.to_str().unwrap().to_owned());
                if !ws.hashes.contains_key(p) {
                    ws.hashes.insert(p.clone(), digest(p)?);
                }
            }
        }
        crate::images::distinct(&imports::absolute(&images), other.iter())
            .map_err(|e| Error::new("E_IMAGE", e))?;
        Ok(ws)
    }

    pub fn root(&self) -> &Unit {
        &self.units[self.order.last().unwrap()]
    }

    pub fn closure<'a>(&'a self, root: &'a Unit) -> Closure<'a> {
        let mut names = BTreeSet::from([&root.name]);
        for name in self.order.iter().rev() {
            if names.contains(name) {
                names.extend(&self.units[name].dependencies);
            }
        }
        let units = self
            .order
            .iter()
            .filter(|k| names.contains(*k))
            .map(|name| &self.units[name])
            .collect();
        Closure {
            root,
            ws: self,
            units,
        }
    }
}

pub(super) struct Closure<'a> {
    pub ws: &'a Workspace,
    pub root: &'a Unit,
    pub units: Vec<&'a Unit>,
}

impl Closure<'_> {
    pub fn libraries(&self) -> Paths {
        self.units
            .iter()
            .flat_map(|u| u.libraries.clone())
            .collect()
    }
    pub fn images(&self) -> Paths {
        self.units.iter().flat_map(|u| u.images.clone()).collect()
    }
    pub fn design(&self) -> Value {
        let root = self.root;
        let libs: Vec<_> = self
            .units
            .iter()
            .flat_map(|u| u.sources())
            .filter(|p| *p != &root.source)
            .collect();
        let manifests: Vec<_> = self.units.iter().map(|u| &u.manifest).collect();
        let scopes: Vec<_> = self
            .units
            .iter()
            .map(|unit| {
                let dependencies: Vec<_> = unit
                    .dependencies
                    .iter()
                    .map(|name| &self.ws.units[name].source)
                    .collect();
                json!({"top":unit.source,"libs":unit.libs,"library_roots":unit.roots,
                "libraries":unit.libraries,"images":unit.images,"dependencies":dependencies})
            })
            .collect();
        json!({"top":root.source,"module":root.top,"params":root.params,"libs":libs,
            "timing":root.timing,"tests":root.tests,"libraries":self.libraries(),"images":self.images(),
            "library_roots":root.roots,"local_libs":root.libs,"target_files":root.target_files,"scopes":scopes,
            "manifests":manifests,"lockfile":self.ws.root().manifest.with_extension("lock"),"dependencies":!root.dependencies.is_empty()})
    }

    pub fn records(&self, compiler_only: bool) -> Value {
        let base = self.root.base();
        let mut records = json!({});
        for unit in &self.units {
            let mut rec = json!({"version":unit.version,"top":unit.top,"path":relative(base,&unit.manifest),
                "dependencies":unit.dependencies,"sha256":{}});
            for file in unit.files(compiler_only).chain(unit.images.values()) {
                rec["sha256"][relative(base, file)] = self.ws.hashes[file].clone().into();
            }
            if !compiler_only && !unit.extensions.is_null() {
                rec["extensions"] = unit.extensions.clone();
            }
            if !unit.roots.is_empty() {
                rec["library_roots"] = json!(unit
                    .roots
                    .iter()
                    .map(|p| relative(base, p))
                    .collect::<BTreeSet<_>>());
            }
            for (key, p) in &unit.images {
                rec["images"][key] = json!({"path":relative(base,p),"sha256":self.ws.hashes[p]});
            }
            for (key, p) in &unit.libraries {
                rec["libraries"][key] = json!({"path":relative(base,p),"sha256":self.ws.hashes[p],
                    "used":unit.bindings.iter().any(|row|row["key"]==*key)});
            }
            if !unit.bindings.is_empty() {
                rec["bindings"] = unit.edges(base).into();
            }
            for (path, metadata) in &unit.imports {
                rec["imports"][relative(base, path)] = metadata.clone();
            }
            records[&unit.name] = rec;
        }
        records
    }

    /// An edit to a sibling matrix entry must not invalidate this unit.
    /// Replace only the root manifest digest by its effective compilation
    /// options. Keep the real manifest and package digests in v1 lock data.
    pub fn compiler_inputs(&self, configured: bool) -> Value {
        let mut records = self.records(true);
        if configured {
            let root = self.root;
            let base = root.base();
            let row = &mut records[&root.name];
            row["sha256"]
                .as_object_mut()
                .unwrap()
                .remove(&relative(base, &root.manifest));
            let paths =
                |items: &[PathBuf]| items.iter().map(|p| relative(base, p)).collect::<Vec<_>>();
            row["config"] = json!({"params":root.params,"source":relative(base,&root.source),
                "libs":paths(&root.libs),"timing":paths(&root.timing),"tests":rebase(base,&root.tests)});
        }
        records
    }

    pub fn lock(&self, records: &Value) -> Value {
        let mut packages = records.clone();
        let root = packages
            .as_object_mut()
            .unwrap()
            .remove(&self.root.name)
            .unwrap();
        let mut lock = json!({"format":"xumi-lock-v1","dependencies":self.root.dependencies,"packages":packages,"target":self.root.target});
        if !self.ws.implementation_lock.is_null() {
            lock["implementation"] = self.ws.implementation_lock.clone();
        }
        for key in ["images", "libraries", "library_roots", "extensions"] {
            if let Some(value) = root.get(key) {
                lock[key] = value.clone();
            }
        }
        if let Some(imports) = root["imports"].as_object() {
            for (file, metadata) in imports {
                lock["imports"][file] = metadata.clone();
                lock["imports"][file]["sha256"] = root["sha256"][file].clone();
            }
        }
        lock
    }
}

fn difference(expected: &Value, actual: &Value) -> Vec<String> {
    let mut path = Vec::new();
    if let (Some(a), Some(b)) = (expected.as_object(), actual.as_object()) {
        for k in a.keys().chain(b.keys()).collect::<BTreeSet<_>>() {
            if a.get(k) != b.get(k) {
                path.push(k.clone());
                path.extend(difference(&expected[k], &actual[k]));
                break;
            }
        }
    }
    path
}

pub(super) fn verify(path: &Path, lock: &Value) -> Result<()> {
    let actual = fs::read(path).map_err(|e| Error::at("E_LOCK", path, e))?;
    let expected = encoded(lock);
    if actual != expected.as_bytes() {
        let changed = serde_json::from_slice(&actual)
            .map(|v| difference(lock, &v))
            .unwrap_or_default();
        let what = if changed.is_empty() {
            "invalid lock encoding".into()
        } else {
            changed.join(" / ")
        };
        return Err(Error::at(
            "E_LOCK",
            path,
            format!("stale or invalid dependency lock ({what})"),
        )
        .with("changed", json!(changed))
        .with("expected", hash(expected.as_bytes()))
        .with("actual", hash(&actual)));
    }
    Ok(())
}

pub(super) fn editor_design(path: &Path, config: Option<&str>) -> Result<Value> {
    let root = Root::read(path)?;
    let mut loader = Loader::default();
    loader.visit(root.path.clone(), &[], Some((&root, config)))?;
    let ws = loader.ws;
    Ok(ws.closure(ws.root()).design())
}

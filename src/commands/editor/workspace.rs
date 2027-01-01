//! Resolve each live caller in its own scope before linking checked inputs.
use super::text::{absolute, Document};
use crate::session::{
    images,
    libraries::{self, Paths, Selection},
};
use serde::Deserialize;
use std::{
    collections::{BTreeMap, BTreeSet},
    fs, io,
    path::Path,
};
use xumi::{
    project::{Build, Project},
    syntax::{self, Header},
    Error, Span,
};

pub(super) type Documents = BTreeMap<String, Document>;
pub(super) type Files = BTreeSet<String>;
pub(super) type Groups = BTreeMap<String, Group>;
pub(super) type Disk = BTreeMap<String, Option<Vec<u8>>>;

#[derive(Default, Deserialize)]
struct Scope {
    top: String,
    libs: Vec<String>,
    libraries: Paths,
    library_roots: Vec<String>,
    images: Paths,
    dependencies: Vec<String>,
}

#[derive(Deserialize)]
struct Design {
    top: String,
    module: String,
    scopes: Vec<Scope>,
    libraries: Paths,
    params: xumi::Parameters,
    timing: Vec<String>,
    images: Paths,
    manifests: Vec<String>,
    lockfile: String,
    dependencies: bool,
    local_libs: Vec<String>,
    target_files: Vec<String>,
}

pub(super) struct Workspace {
    manifest: Option<String>,
    config: Option<String>,
    design: Option<Design>,
    libraries: Paths,
    manifests: Paths,
}

pub(super) fn disk(paths: impl IntoIterator<Item = String>) -> Result<Disk, String> {
    paths
        .into_iter()
        .map(|path| {
            let data = match fs::read(&path) {
                Ok(bytes) => Some(bytes),
                Err(e) if e.kind() == io::ErrorKind::NotFound => None,
                Err(e) => return Err(format!("{path}: {e}")),
            };
            Ok((path, data))
        })
        .collect()
}

fn read(path: &str, docs: &Documents) -> io::Result<String> {
    if let Some(doc) = docs.get(path) {
        Ok(doc.text.clone())
    } else {
        fs::read_to_string(path)
    }
}

const START: Span = Span {
    line: 1,
    column: 1,
    end_column: 1,
};

fn error(path: &str, at: Span, code: &'static str, message: impl Into<String>) -> Error {
    let mut e = Error::new(at, code, message);
    e.source = Some(path.into());
    e
}

#[derive(Default, Clone)]
pub(super) struct Group {
    pub root: String,
    pub config: Option<String>,
    pub members: Files,
    pub sources: Paths,
    pub bindings: Paths,
    pub params: xumi::Parameters,
    candidates: Files,
    timing: Paths,
    images: Paths,
    image_names: Paths,
    load_error: Option<Error>,
    expected: Option<String>,
}

impl Group {
    fn load(&mut self, docs: &Documents, scope: &Scope, extra: &Paths) -> xumi::Result<()> {
        // A sibling's library must never satisfy a missing import. The linker
        // receives exact paths selected in each scope, not pooled roots.
        let mut bindings = scope.libraries.clone();
        bindings.extend(extra.clone());
        let mut local = Paths::new();
        let explicit = || std::iter::once(&scope.top).chain(&scope.libs);
        self.members.extend(explicit().cloned());
        for path in explicit() {
            let text = read(path, docs).map_err(|e| error(path, START, "E_IO", e.to_string()))?;
            local.insert(path.clone(), text);
        }
        let mut check = crate::import_guard(explicit());
        let selection = Selection::load(
            &mut local,
            &bindings,
            &scope.library_roots,
            |path, caller, at| {
                if docs.contains_key(path) {
                    return Ok(true);
                }
                libraries::probe(path)
                    .map_err(|e| error(caller, at, "E_IO", format!("{path}: {e}")))
            },
            |path, caller, at| {
                self.members.insert(path.into());
                check(path).map_err(|e| error(caller, at, "E_LIBRARY", e))?;
                read(path, docs).map_err(|e| {
                    let mut failure = error(caller, at, "E_IO", format!("{path}: {e}"));
                    failure.context_mut().secondary = Some((path.into(), START));
                    failure
                })
            },
        );
        // Retain source text for ranges even when the group cannot link.
        let missing = selection.as_ref().ok().and_then(|sel| {
            local.iter().find_map(|(path, text)| {
                let Header::Module { imports, .. } = syntax::header(text).ok()? else {
                    return None;
                };
                let import = imports
                    .iter()
                    .find(|i| i.logical && !sel.bindings.contains_key(&i.path.text))?;
                Some(error(
                    path,
                    import.path.at,
                    "E_IMPORT",
                    format!("unbound library {}", import.path.text),
                ))
            })
        });
        self.sources.extend(local);
        let selection = selection?;
        self.candidates.extend(selection.candidates.into_keys());
        if let Some(e) = selection.error.or(missing) {
            return Err(e);
        }
        for (key, file) in selection.bindings.iter() {
            if let Some(previous) = self.bindings.insert(key.clone(), file.clone()) {
                if previous != *file {
                    return Err(error(
                        &scope.top,
                        START,
                        "E_LIBRARY",
                        format!("conflicting library {key}: {previous} and {file}"),
                    ));
                }
            }
        }
        Ok(())
    }

    fn project(&mut self, docs: &Documents, design: &Design, extra: &Paths) -> xumi::Result<()> {
        self.expected = Some(design.module.clone());
        self.members
            .extend(design.timing.iter().chain(design.images.values()).cloned());
        self.params = design.params.clone();
        self.image_names = design.images.clone();
        let empty = Paths::new();
        let mut first = None;
        for scope in &design.scopes {
            if let Err(e) = self.load(
                docs,
                scope,
                if scope.top == design.top {
                    extra
                } else {
                    &empty
                },
            ) {
                first.get_or_insert(e);
            }
        }
        if let Some(e) = first {
            return Err(e);
        }
        images::distinct(&design.images, self.sources.keys().chain(&design.timing))
            .map_err(|message| error(&self.root, START, "E_IMAGE", message))?;
        for path in &design.timing {
            let text =
                read(path, docs).map_err(|e| error(path, START, "E_TIMING_FILE", e.to_string()))?;
            self.timing.insert(path.clone(), text);
        }
        for path in design.images.values() {
            let text = read(path, docs).map_err(|e| error(path, START, "E_IO", e.to_string()))?;
            self.images.insert(path.clone(), text);
        }
        Ok(())
    }

    pub fn check(&self, project: &mut Project) -> xumi::Result<Option<Build>> {
        if let Some(e) = &self.load_error {
            return Err(e.clone());
        }
        crate::check_source_aliases(&self.sources)
            .map_err(|e| error(&self.root, START, "E_LIBRARY", e))?;
        if self.expected.is_none()
            && matches!(
                syntax::header(&self.sources[&self.root]),
                Ok(Header::Library { .. })
            )
        {
            xumi::project::source_manifest_with_libraries(&self.sources, &self.bindings)?;
            return Ok(None);
        }
        let timing: Vec<_> = self
            .timing
            .iter()
            .map(|(path, text)| (path.as_str(), text.as_str()))
            .collect();
        let data = self
            .image_names
            .iter()
            .map(|(name, path)| (name.clone(), self.images[path].clone()))
            .collect();
        let build = project
            .build_configured(
                &self.sources,
                &self.root,
                &self.params,
                &timing,
                &data,
                &self.bindings,
            )
            .map_err(|mut e| {
                e.source = Some(images::source(&self.image_names, &self.root, &e).to_owned());
                e
            })?;
        if let Some(expected) = &self.expected {
            if *expected != build.top {
                return Err(error(
                    &self.root,
                    build.root().design.at,
                    "E_MODULE",
                    format!("expected top {expected}, got {}", build.top),
                ));
            }
        }
        Ok(Some(build))
    }

    pub fn text(&self, path: &str) -> &str {
        self.sources
            .get(path)
            .or_else(|| self.timing.get(path))
            .or_else(|| self.images.get(path))
            .map_or("", String::as_str)
    }
}

impl Workspace {
    pub fn new(
        manifest: Option<&str>,
        config: Option<String>,
        libraries: Paths,
    ) -> Result<Self, String> {
        let mut manifests = Paths::new();
        let design = if let Some(path) = manifest {
            let selected =
                crate::commands::project::editor_design(Path::new(path), config.as_deref())?;
            let design: Design = serde_json::from_value(selected)
                .map_err(|e| format!("invalid project inputs: {e}"))?;
            // Manifest-only loading leaves the linked input checks to us.
            // Distinct packages may reuse one binding, never redefine it.
            for scope in &design.scopes {
                for (name, path) in &scope.images {
                    if design.images.get(name) != Some(path) {
                        return Err(format!("E_IMAGE: conflicting binding for {name}: {path}"));
                    }
                }
            }
            for path in &design.manifests {
                manifests.insert(path.clone(), crate::read_source(path)?);
            }
            if let Some(key) = libraries.keys().find(|k| design.libraries.contains_key(*k)) {
                return Err(format!("E_LIBRARY: duplicate --library {key} in project"));
            }
            Some(design)
        } else {
            None
        };
        Ok(Self {
            manifest: manifest.map(str::to_owned),
            config,
            design,
            libraries,
            manifests,
        })
    }

    pub fn project_group(&self) -> Result<Group, String> {
        let design = self.design.as_ref().ok_or("edit requires --project")?;
        let mut group = Group {
            root: design.top.clone(),
            config: self.config.clone(),
            ..Group::default()
        };
        group
            .project(&Documents::new(), design, &self.libraries)
            .map_err(super::edit::diagnostic)?;
        Ok(group)
    }

    // Only root-owned modules can participate in a source transaction.
    // A logical import is read-only even when the package has no lock yet.
    pub fn edit_allowed(
        &self,
        group: &Group,
        docs: &Documents,
        paths: &[String],
    ) -> Result<(), String> {
        self.rename_allowed(docs, paths, &group.members)?;
        for path in paths {
            let local = self.design.as_ref().map_or(path == &group.root, |d| {
                group.root == d.top && (path == &d.top || d.local_libs.contains(path))
            });
            if !local || !group.sources.contains_key(path) {
                return Err(format!("E_VISIBILITY: not a local project source: {path}"));
            }
        }
        Ok(())
    }

    pub fn unchanged(&self) -> bool {
        self.manifests
            .iter()
            .all(|(path, text)| fs::read_to_string(path).is_ok_and(|t| t == *text))
    }

    pub fn tracked(&self, group: &Group) -> Files {
        let mut paths = group
            .members
            .union(&group.candidates)
            .cloned()
            .collect::<Files>();
        if let Some(d) = &self.design {
            if d.top == group.root {
                paths.extend(d.manifests.iter().cloned());
                paths.insert(d.lockfile.clone());
            }
        }
        paths
    }

    pub fn rename_allowed(
        &self,
        docs: &Documents,
        files: &[String],
        members: &Files,
    ) -> Result<(), String> {
        for path in files {
            if let Ok(info) = fs::symlink_metadata(path) {
                #[cfg(unix)]
                let linked = std::os::unix::fs::MetadataExt::nlink(&info) != 1;
                #[cfg(not(unix))]
                let linked = false;
                if linked || !info.is_file() {
                    return Err(format!("rename needs regular unlinked files: {path}"));
                }
            }
        }
        let Some(d) = &self.design else { return Ok(()) };
        if files.iter().any(|p| d.target_files.contains(p)) {
            return Err("cannot rename target package inputs".into());
        }
        if d.dependencies || Path::new(&d.lockfile).exists() {
            crate::commands::project::plan(
                Path::new(self.manifest.as_ref().unwrap()),
                self.config.as_deref(),
                &[],
                true,
            )?;
            let local = |p: &String| *p == d.top || d.local_libs.contains(p);
            if files.iter().any(|p| !local(p)) {
                return Err("E_LOCK: cannot rename a pinned source".into());
            }
            for (path, doc) in docs {
                if members.contains(path) && !local(path) && crate::read_source(path)? != doc.text {
                    return Err(format!("E_LOCK: conflicting overlay for {path}"));
                }
            }
        }
        Ok(())
    }

    pub fn image(&self, path: &str) -> bool {
        self.design
            .as_ref()
            .is_some_and(|d| d.images.values().any(|p| p == path))
    }

    pub fn accepts(&self, path: &str) -> bool {
        path.ends_with(".xum")
            || self.image(path)
            || self
                .design
                .as_ref()
                .is_some_and(|d| d.timing.iter().any(|p| p == path))
    }

    pub fn groups(&self, docs: &Documents) -> Groups {
        let mut groups = Groups::new();
        let mut remaining = docs.keys().cloned().collect::<Files>();
        if let Some(d) = &self.design {
            let mut group = Group {
                root: d.top.clone(),
                config: self.config.clone(),
                ..Group::default()
            };
            group.load_error = group.project(docs, d, &self.libraries).err();
            if !remaining.is_disjoint(&group.members) {
                remaining.retain(|p| !group.members.contains(p));
                groups.insert(d.top.clone(), group);
            }
        }
        let mut standalone = Groups::new();
        while let Some(path) = remaining.pop_first() {
            let scope = Scope {
                top: path.clone(),
                libraries: self.libraries.clone(),
                ..Scope::default()
            };
            let mut group = Group {
                root: path.clone(),
                ..Group::default()
            };
            group.load_error = group.load(docs, &scope, &Paths::new()).err();
            for member in &group.members {
                remaining.remove(member);
                standalone.remove(member);
            }
            standalone.insert(path, group);
        }
        groups.extend(standalone);
        groups
    }

    pub fn validate(&self, path: &Path, text: &str) -> Result<(), String> {
        let path = absolute(path)?;
        if self.image(&path) {
            return Err(format!(
                "{path}: refusing to format an initialization image"
            ));
        }
        if path.ends_with(".xumt") && self.design.is_none() {
            return Err("writing timing constraints requires --project".into());
        }
        let docs = Documents::from([(
            path.clone(),
            Document {
                uri: super::uri(&path),
                version: 1,
                text: text.into(),
            },
        )]);
        let root = self.design.as_ref().map_or(&path, |d| &d.top);
        let groups = self.groups(&docs);
        let group = groups
            .get(root)
            .filter(|group| group.members.contains(&path))
            .ok_or_else(|| format!("{path}: not a member of the selected project"))?;
        let build = self.check(group, &mut Project::default()).map_err(|e| {
            format!(
                "{}:{}:{}: {}: {}",
                e.source.as_ref().unwrap_or(root),
                e.at.line,
                e.at.column,
                e.code,
                e.message
            )
        })?;
        if path.ends_with(".xum")
            && !matches!(syntax::header(text), Ok(Header::Library { .. }))
            && !build.is_some_and(|b| b.definitions.values().any(|d| d.design.source == path))
        {
            return Err(format!("{path}: module body not checked by this top"));
        }
        Ok(())
    }

    pub fn check(&self, group: &Group, project: &mut Project) -> xumi::Result<Option<Build>> {
        let result = group.check(project)?;
        if let (Some(build), Some(design)) = (&result, &self.design) {
            if design.dependencies && group.root == design.top {
                design.validate_edges(build)?;
            }
        }
        Ok(result)
    }
}

impl Design {
    // Walk the live graph: the disk project may describe a different set of
    // imports. An imported module inherits its caller's memory-image scope.
    fn validate_edges(&self, build: &Build) -> xumi::Result<()> {
        let mut owners = BTreeMap::new();
        for scope in &self.scopes {
            for path in std::iter::once(&scope.top).chain(&scope.libs) {
                owners.insert(path, scope);
            }
        }
        let mut pending = vec![(&build.top, owners[&self.top])];
        let mut visited = BTreeSet::new();
        while let Some((key, owner)) = pending.pop() {
            if !visited.insert((key, &owner.top)) {
                continue;
            }
            let unit = &build.definitions[key].design;
            for bank in &unit.memories {
                if let Some(image) = &bank.image {
                    if !owner.images.contains_key(image) {
                        return Err(error(
                            &unit.source,
                            bank.init_at.unwrap_or(bank.at),
                            "E_IMAGE",
                            format!("undeclared image {image} in {key}"),
                        ));
                    }
                }
            }
            for instance in &unit.instances {
                let path = &build.definitions[&instance.definition].design.source;
                let child = owners.get(path).copied().unwrap_or(owner);
                if child.top != owner.top
                    && (child.top != *path || !owner.dependencies.contains(path))
                {
                    return Err(error(
                        &unit.source,
                        instance.at,
                        "E_VISIBILITY",
                        format!(
                            "{key}.{} cannot access {}",
                            instance.name, instance.definition
                        ),
                    ));
                }
                pending.push((&instance.definition, child));
            }
        }
        Ok(())
    }
}

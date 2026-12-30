//! Resolve the campaign once. Each mutation edits the original source snapshot,
//! not the preceding candidate or a temporary copy in another import directory.
use super::observe::{Input, Test};
use super::{digest, DesignArgs, Files};
use crate::{images, read_source};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use xdl::project::{Build, Project};

type Texts = BTreeMap<String, String>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Spec {
    tests: Vec<Check>,
    #[serde(default)]
    probes: Vec<Check>,
    #[serde(default)]
    limits: BTreeMap<String, u64>,
    wiring: Option<String>,
    mutants: Vec<Mutation>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Check {
    name: String,
    sim: Option<String>,
    events: Option<String>,
    bench: Option<String>,
    calendar: Option<String>,
    #[serde(default)]
    params: BTreeMap<String, Value>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Mutation {
    pub name: String,
    pub file: String,
    changes: Vec<(String, String)>,
}

impl Mutation {
    fn apply(&self, source: &str) -> Result<String, String> {
        let mut text = source.to_owned();
        for (old, new) in &self.changes {
            if old.is_empty() || !text.contains(old) || text.find(old) != text.rfind(old) {
                return Err(format!(
                    "{}: expected exactly one match for {old:?}",
                    self.file
                ));
            }
            text = text.replacen(old, new, 1);
        }
        if text == source {
            return Err(format!("{}: no source change", self.file));
        }
        Ok(text)
    }
}

pub(super) struct Plan {
    pub files: Files,
    pub mutants: Vec<Mutation>,
    pub tests: Vec<Test>,
    pub wiring: Option<(String, Value)>,
    pub limits: BTreeMap<String, u64>,
    pub identity: Value,
    sources: Texts,
    libraries: Texts,
    images: Texts,
    configs: Vec<DesignArgs>,
}

fn canonical(path: &Path) -> Result<PathBuf, String> {
    path.canonicalize()
        .map_err(|e| format!("{}: {e}", path.display()))
}

fn load(dir: &Path, name: &str) -> Result<(String, String), String> {
    let path = dir.join(name).display().to_string();
    let text = read_source(&path)?;
    Ok((path, text))
}

fn identities(inputs: &Texts) -> Value {
    inputs
        .iter()
        .map(|(k, v)| (k.clone(), json!(digest(v))))
        .collect()
}

impl Plan {
    pub fn load(top: String, mut args: DesignArgs, path: &str) -> Result<Self, String> {
        let dir = crate::containing_dir(Path::new(path));
        let raw = read_source(path)?;
        let plan: Spec =
            serde_json::from_value(xdl::strict_json(&raw).map_err(|e| format!("{path}: {e}"))?)
                .map_err(|e| format!("{path}: {e}"))?;
        if plan.mutants.is_empty() || plan.tests.is_empty() {
            return Err(format!("{path}: expected nonempty tests and mutants lists"));
        }
        args.libs.sort();
        let files = Files {
            top,
            libs: args.libs,
            libraries: args.libraries,
            library_roots: args.library_roots,
            images: args.images,
            timing: Default::default(),
            extensions: None,
            output: None,
        };
        let (sources, selection, _) = files.load()?;
        let libraries = selection.bindings.into_owned();
        images::distinct(&files.images, sources.keys()).map_err(|e| format!("E_IMAGE: {e}"))?;
        let images = files
            .images
            .iter()
            .map(|(k, p)| Ok((k.clone(), read_source(p)?)))
            .collect::<Result<Texts, String>>()?;
        let mut paths = BTreeMap::new();
        for name in sources.keys() {
            if paths.insert(canonical(Path::new(name))?, name).is_some() {
                return Err(format!("ambiguous source {name}"));
            }
        }
        let mut names = BTreeSet::new();
        let mut mutants = plan.mutants;
        for candidate in &mut mutants {
            if candidate.name.trim().is_empty() || !names.insert(candidate.name.clone()) {
                return Err("expected unique nonempty mutant names".into());
            }
            let file = canonical(&dir.join(&candidate.file))?;
            candidate.file = paths
                .get(&file)
                .ok_or_else(|| format!("{}: not a project source", candidate.file))?
                .to_string();
        }
        let mut identity = json!({"top":files.top, "plan":digest(&raw), "libraries":libraries,
            "params":crate::commands::verify::formal::values(&args.params),
            "sources":identities(&sources), "images":identities(&images), "inputs":{}});
        let wiring = if let Some(name) = plan.wiring {
            let (path, text) = load(dir, &name)?;
            identity["wiring"] = json!(digest(&text));
            let data = xdl::strict_json(&text).map_err(|e| format!("{path}: {e}"))?;
            Some((path, data))
        } else {
            None
        };
        let mut configs = vec![DesignArgs {
            params: args.params,
            ..Default::default()
        }];
        let mut tests = Vec::new();
        names.clear();
        let public = plan.tests.len();
        for (i, case) in plan.tests.into_iter().chain(plan.probes).enumerate() {
            let name = case.name;
            if name.trim().is_empty() || name.starts_with('@') || !names.insert(name.clone()) {
                return Err(format!("invalid or repeated test/probe name {name:?}"));
            }
            let (file, mode) = match (case.sim, case.events, case.bench, case.calendar) {
                (Some(file), None, None, None) => (file, "sim"),
                (None, Some(file), None, None) => (file, "events"),
                (None, None, Some(file), None) => (file, "bench"),
                (None, None, None, Some(file)) => (file, "calendar"),
                _ => {
                    return Err(format!(
                        "{name}: choose one of sim, events, bench or calendar"
                    ))
                }
            };
            let (path, text) = load(dir, &file)?;
            identity["inputs"][&name] = json!(digest(&text));
            let input = match mode {
                "bench" => Input::Bench(text),
                "calendar" => {
                    Input::Calendar(xdl::strict_json(&text).map_err(|e| format!("{path}: {e}"))?)
                }
                _ => Input::vectors(text, mode == "events").map_err(|e| format!("{path}: {e}"))?,
            };
            let mut args = configs[0].clone();
            for (param, value) in case.params {
                if param.contains('=') {
                    return Err(format!("{name}: invalid parameter {param:?}"));
                }
                args.params.remove(&param);
                args.option("-P", || Ok(format!("{param}={value}")))?;
            }
            let config = configs
                .iter()
                .position(|c| c.params == args.params)
                .unwrap_or_else(|| {
                    configs.push(args);
                    configs.len() - 1
                });
            tests.push(Test {
                name,
                config,
                path,
                input,
                probe: i >= public,
            });
        }
        Ok(Self {
            files,
            mutants,
            tests,
            wiring,
            limits: plan.limits,
            identity,
            sources,
            libraries,
            images,
            configs,
        })
    }

    pub fn compile(&self, mutant: Option<&Mutation>) -> Result<Models, String> {
        let mut sources = self.sources.clone();
        if let Some(edit) = mutant {
            sources.insert(edit.file.clone(), edit.apply(&sources[&edit.file])?);
        }
        let compile = |project: &mut Project, cfg: &DesignArgs| {
            project
                .build_with_libraries(
                    &sources,
                    &self.files.top,
                    &cfg.params,
                    &[],
                    &self.images,
                    &self.libraries,
                )
                .map_err(|e| self.files.diagnostic(e))
        };
        let mut project = Project::default();
        let builds = self
            .configs
            .iter()
            .map(|cfg| compile(&mut project, cfg))
            .collect::<Result<Vec<_>, _>>()?;
        // Match the pre-fusion wiring semantics of assist --review.
        let wiring = if self.wiring.is_some() && builds[0].has_array_views() {
            Some(compile(&mut Project::for_wiring(), &self.configs[0])?)
        } else {
            None
        };
        Ok(Models { builds, wiring })
    }
}

pub(super) struct Models {
    pub builds: Vec<Build>,
    pub wiring: Option<Build>,
}

impl Models {
    pub fn check_interface(&self, reference: &Self) -> Result<(), String> {
        for (original, changed) in reference.builds.iter().zip(&self.builds) {
            let old = original.signature();
            let new = changed.signature();
            for side in ["inputs", "outputs"] {
                let ports = old[side].as_object().unwrap();
                if !ports.keys().eq(new[side].as_object().unwrap().keys()) {
                    return Err(format!("changed top {side}"));
                }
                for (name, port) in ports {
                    for key in ["type", "width", "domain", "layout"] {
                        if port[key] != new[side][name][key] {
                            return Err(format!("changed top {side}.{name}.{key}"));
                        }
                    }
                }
            }
            if original.top != changed.top {
                return Err("changed top module".into());
            }
        }
        Ok(())
    }
}

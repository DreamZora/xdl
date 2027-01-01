//! Select one configuration, then share its checked, in-memory closure between
//! consumers. Full project reports keep their existing five-artifact contract.
use super::*;
use crate::Files;
use serde::Deserialize;
use xumi::project::{Build, Project};

impl Options {
    pub(super) fn delivery(&self) -> bool {
        self.plan
            || self.summary
            || self.map
            || self.output.is_some()
            || !self.verify.is_empty()
            || matches!(self.emit.as_deref(), Some("map" | "netmap"))
    }

    pub(super) fn validate_delivery(&self) -> Result<()> {
        let invalid = |msg| Error::new("E_REQUEST", msg);
        if self.inputs
            || self.matrix
            || self.write_lock
            || self.cache.is_some()
            || self.unit.is_some()
        {
            return Err(invalid("project delivery requires one root without --inputs, --matrix, --write-lock, --unit or --cache"));
        }
        if self.plan
            && (self.summary
                || self.events
                || self.emit.is_some()
                || self.map
                || !self.verify.is_empty())
        {
            return Err(invalid(
                "--plan only accepts --config, --locked and --extension",
            ));
        }
        if !self.verify.is_empty()
            && (!self.verify.contains_key("map") || self.emit.is_some() || self.map || self.summary)
        {
            return Err(invalid(
                "verification requires --verify-map without --emit, --summary or --map",
            ));
        }
        if self.map {
            if !matches!(self.emit.as_deref(), None | Some("v" | "sv"))
                || matches!(self.output.as_deref(), None | Some("-" | ""))
            {
                return Err(invalid(
                    "--map requires sv or v and a new named file (-o FILE)",
                ));
            }
        } else if self.output.is_some() || self.summary && self.emit.is_some() {
            return Err(invalid("use --map -o FILE to combine a summary with RTL"));
        }
        Ok(())
    }
}

struct Selection {
    ws: Workspace,
    inputs: Value,
    lock: Value,
    identity: String,
}

impl Selection {
    fn read(opts: &Options) -> Result<Self> {
        let manifest = manifest::Root::read(&opts.manifest)?;
        let ws = Workspace::configured(&manifest, &opts.extensions, opts.config.as_deref())?;
        let (inputs, lock) = check_lock(&ws, opts)?;
        let all = ws.closure(ws.root());
        // The CLI, editor and build system must agree even across checkouts.
        // Verify the complete lock but identify only this selection. A
        // sibling's physical preference cannot change this plan's identity.
        let mut selected_lock: BTreeMap<_, _> = lock
            .as_object()
            .unwrap()
            .iter()
            .map(|(k, v)| (k.as_str(), v))
            .collect();
        if let Some(settings) = &ws.implementation {
            selected_lock.insert("implementation", settings);
        } else {
            selected_lock.remove("implementation");
        }
        let identity = hash(
            &serde_json::to_vec(&(
                "xumi-project-plan-v1",
                &opts.config,
                all.compiler_inputs(true),
                selected_lock,
            ))
            .expect("project identity"),
        );
        Ok(Self {
            ws,
            inputs,
            lock,
            identity,
        })
    }

    fn into_plan(self, config: Option<&str>) -> Value {
        let root = self.ws.root();
        let mut report = json!({
            "format":"xumi-project-plan-v1", "status":"not_run",
            "config": config, "identity":self.identity, "design":self.ws.closure(root).design(),
            "artifacts":EMITS.into_iter().chain(["rtlil","gates","map","netmap"]).collect::<Vec<_>>(),
            "absent":self.ws.absent,
        });
        report["inputs"] = self.inputs;
        report["lock"] = self.lock;
        self.ws.report_implementation(&mut report);
        report
    }

    // The files are for diagnostics and explicit invocation of downstream
    // programs. The Build always comes from the bytes already in Workspace.
    fn files(&self) -> Files {
        let root = self.ws.root();
        let all = self.ws.closure(root);
        Files {
            top: root.source.to_str().unwrap().to_owned(),
            libs: all
                .units
                .iter()
                .flat_map(|u| u.sources())
                .filter(|p| *p != &root.source)
                .map(|p| p.to_str().unwrap().to_owned())
                .collect(),
            timing: root
                .timing
                .iter()
                .map(|p| p.to_str().unwrap().to_owned())
                .collect(),
            libraries: imports::absolute(&all.libraries()),
            library_roots: vec![],
            images: imports::absolute(&all.images()),
            extensions: None,
            output: None,
        }
    }

    fn prepare<'a>(
        &self,
        project: &'a mut Project,
        tests: Option<bool>,
    ) -> Result<(&'a Build, Summary)> {
        let root = self.ws.root();
        let all = self.ws.closure(root);
        let mut summary = Summary::default();
        // Check each dependency in its own visibility and image scope. It
        // cannot acquire undeclared inputs from a sibling in the merged graph.
        for unit in &all.units {
            if unit.name != root.name {
                let inputs = self.ws.closure(unit);
                let mut independent = Project::default();
                let (design, _) = build::elaborate(&inputs, &mut independent)?;
                summary.check(&inputs, design, tests)?;
            }
        }
        let (design, _) = build::elaborate(&all, project)?;
        summary.check(&all, design, tests)?;
        Ok((design, summary))
    }

    fn publish(&self, design: &Build, target: &str, output: &str) -> Result<Value> {
        let map = format!("{output}.map.json");
        let lockfile = self.ws.root().manifest.with_extension("lock");
        for dest in [output, map.as_str()] {
            // Exclusive creation handles existing inputs. Protect absent
            // candidates too: creating one can change the next elaboration.
            for path in self
                .ws
                .absent
                .iter()
                .map(String::as_str)
                .chain(lockfile.to_str().filter(|_| !lockfile.exists()))
            {
                crate::protect_candidate(path, dest).map_err(|e| Error::new("E_OUTPUT", e))?;
            }
        }
        let (text, sidecar) = design
            .rtl_with_map(target, true, false)
            .map_err(|e| build::diagnostic(self.ws.root(), None, e))?;
        let data = crate::pretty_json(&sidecar).map_err(|e| Error::new("E_OUTPUT", e))?;
        crate::publish_new([(output, text.as_str()), (map.as_str(), data.as_str())])
            .map_err(|e| Error::new("E_IO", e))?;
        Ok(json!({(target):output,"map":map}))
    }

    fn verify(&self, design: &Build, paths: &BTreeMap<String, String>) -> Result<Vec<String>> {
        let path = Path::new(&paths["map"]);
        let raw = fs::read_to_string(path).map_err(|e| Error::at("E_IO", path, e))?;
        let saved = xumi::SavedMap::parse(&raw).map_err(|e| Error::at("E_STALE_MAP", path, e))?;
        let targets: Vec<_> = paths
            .keys()
            .map(String::as_str)
            .filter(|&t| t != "map")
            .collect();
        let texts = saved
            .verify_with_outputs(design, true, false, &targets)
            .map_err(|e| build::diagnostic(self.ws.root(), None, e))?;
        let mut verified = vec!["map".to_owned()];
        for (target, expected) in texts {
            let file = &paths[&target];
            let actual = fs::read(file).map_err(|e| Error::at("E_IO", Path::new(file), e))?;
            crate::compare_rtl(&target, file, &actual, expected.as_bytes())
                .map_err(|e| Error::new("E_STALE_RTL", e))?;
            verified.push(target);
        }
        Ok(verified)
    }
}

#[derive(Default)]
struct Summary {
    tests: usize,
    checked: usize,
    after_values: usize,
    notices: BTreeSet<String>,
}

impl Summary {
    fn check(&mut self, inputs: &Closure<'_>, design: &Build, tests: Option<bool>) -> Result<()> {
        let unit = inputs.root;
        boundaries::check_build(inputs, design)?;
        for notice in design.notices() {
            self.notices.insert(notice.to_string());
        }
        let Some(events) = tests else { return Ok(()) };
        for (name, path) in &unit.tests {
            let text = &inputs.ws.texts[path];
            let counts = design
                .simulation_plan()
                .and_then(|plan| crate::vectors::checked(plan, events, text))
                .map_err(|e| build::diagnostic(unit, Some((name, text)), e))?;
            build::complete(unit, name, &counts)?;
            self.tests += 1;
            self.checked += counts.checked;
            self.after_values += counts.checked * counts.ports;
        }
        Ok(())
    }

    fn report(&self, selection: &Selection, opts: &Options) -> Value {
        let mut report = json!({
            "format":"xumi-project-summary-v1", "identity":selection.identity,
            "top":selection.ws.root().top,"config":opts.config,
            "status":if selection.ws.root().tests.is_empty() {"not_run"} else {"passed"},
            "engine":"interpreter","tests":self.tests,"checked":self.checked,
            "after_values":self.after_values
        });
        report[if opts.events { "events" } else { "samples" }] = self.checked.into();
        selection.ws.report_implementation(&mut report);
        report
    }
}

pub(super) fn execute(opts: &Options, project: &mut Project) -> Result<Value> {
    let selection = Selection::read(opts)?;
    if opts.plan {
        return Ok(selection.into_plan(opts.config.as_deref()));
    }
    let root = selection.ws.root();
    if opts.summary && root.tests.is_empty() {
        return Err(Error::new("E_TRACE", "--summary requires a root test"));
    }
    let (design, summary) = selection.prepare(project, Some(opts.events))?;
    let mut report = summary.report(&selection, opts);
    if let Some(output) = &opts.output {
        report["artifacts"] =
            selection.publish(design, opts.emit.as_deref().unwrap_or("sv"), output)?;
    } else if !opts.verify.is_empty() {
        report["verified"] = json!(selection.verify(design, &opts.verify)?);
        report["ok"] = true.into();
    } else if let Some(target) = opts.emit.as_deref() {
        report = if target == "netmap" {
            Value::String(
                design
                    .netmap_text(true)
                    .map_err(|e| build::diagnostic(root, None, e))?,
            )
        } else {
            design
                .rtl_map(true, false)
                .map_err(|e| build::diagnostic(root, None, e))?
        };
    }
    if opts.print_notices {
        for notice in summary.notices {
            eprintln!("{notice}");
        }
    } else if !summary.notices.is_empty() {
        report["notices"] = json!(summary.notices);
    }
    Ok(report)
}

fn options(manifest: &Path, config: Option<&str>, extensions: &[PathBuf], locked: bool) -> Options {
    Options {
        manifest: manifest.into(),
        config: config.map(str::to_owned),
        extensions: extensions.to_vec(),
        locked,
        ..Options::default()
    }
}

pub(crate) fn plan(
    manifest: &Path,
    config: Option<&str>,
    extensions: &[PathBuf],
    locked: bool,
) -> std::result::Result<Value, String> {
    let opts = options(manifest, config, extensions, locked);
    Selection::read(&opts)
        .map(|selected| selected.into_plan(config))
        .map_err(|e| e.0.to_string())
}

/// Publishing a directory also creates any missing parents. The first
/// created component must not change resolution of this project's inputs.
pub(crate) fn protect_output(plan: &Value, dest: &str) -> std::result::Result<(), String> {
    for candidate in plan["absent"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .chain(
            plan["design"]["lockfile"]
                .as_str()
                .filter(|path| !Path::new(path).exists()),
        )
    {
        crate::protect_candidate(candidate, dest)?;
    }
    Ok(())
}

/// Pass None for compile-only consumers and Some(events) when the selected
/// unit hierarchy must also pass every declared test before export.
pub(crate) fn snapshot(
    manifest: &Path,
    config: Option<&str>,
    extensions: &[PathBuf],
    locked: bool,
    tests: Option<bool>,
) -> std::result::Result<(Files, Build, Value), String> {
    snapshot_in(
        manifest,
        config,
        extensions,
        locked,
        tests,
        &mut Project::default(),
    )
}

pub(crate) fn snapshot_in(
    manifest: &Path,
    config: Option<&str>,
    extensions: &[PathBuf],
    locked: bool,
    tests: Option<bool>,
    project: &mut Project,
) -> std::result::Result<(Files, Build, Value), String> {
    let opts = options(manifest, config, extensions, locked);
    let selected = Selection::read(&opts).map_err(|e| e.0.to_string())?;
    let (build, summary) = selected
        .prepare(project, tests)
        .map_err(|e| e.0.to_string())?;
    let files = selected.files();
    let mut result = selected.into_plan(config);
    if let Some(events) = tests {
        result["verification"] =
            json!({"tests":summary.tests,"checked":summary.checked,"events":events});
    }
    Ok((files, build.clone(), result))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Request {
    config: Option<String>,
    #[serde(default)]
    plan: bool,
    #[serde(default)]
    summary: bool,
    #[serde(default)]
    events: bool,
    #[serde(default)]
    locked: bool,
}

impl Request {
    pub(crate) fn execute(
        self,
        top: &str,
        extensions: &[String],
        project: &mut Project,
    ) -> std::result::Result<Value, Value> {
        let opts = Options {
            manifest: top.into(),
            config: self.config,
            plan: self.plan,
            summary: self.summary,
            events: self.events,
            locked: self.locked,
            extensions: extensions.iter().map(PathBuf::from).collect(),
            ..Default::default()
        };
        if self.plan == self.summary {
            return Err(Error::new("E_REQUEST", "project requires either plan or summary").0);
        }
        opts.validate_delivery()
            .and_then(|()| execute(&opts, project))
            .map_err(|e| e.0)
    }
}

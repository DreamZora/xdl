//! Each unit has a relocatable cache key, an independent compiler snapshot,
//! and fresh initial state for each test. No result is published on test failure.
use super::*;
use std::io::Write;
use xdl::project::{Build, Project};

fn diagnostic(unit: &Unit, test: Option<(&str, &str)>, error: xdl::Error) -> Error {
    let mut location = json!(error.at);
    let source = error
        .source
        .unwrap_or_else(|| relative(unit.base(), &unit.source));
    location["file"] = json!(unit
        .images
        .get(&source)
        .map_or(source, |p| relative(unit.base(), p)));
    let context = error.context.unwrap_or_default();
    let mut second = Value::Null;
    if let Some((file, span)) = context.secondary {
        second = json!(span);
        second["file"] = file.into();
    } else if let (Some((name, text)), Some(line)) = (
        test,
        context.event.as_ref().and_then(|v| v["index"].as_u64()),
    ) {
        let width = text
            .lines()
            .nth(line as usize - 1)
            .unwrap_or_default()
            .chars()
            .count();
        second = json!({"file":relative(unit.base(),&unit.tests[name]),"line":line,"column":1,"end_column":width+1});
    }
    let mut params = json!(unit.params);
    if let Some(bindings) = context.parameters {
        for (name, n) in bindings {
            params[name] = serde_json::from_str(&n.to_string()).expect("decimal number");
        }
    }
    let data = json!({"code":error.code,"message":error.message,"primary":location,
        "secondary":second,"event":context.event,"instance":context.instance,"params":params});
    Error::new(error.code, error.message)
        .with("diagnostic", data)
        .with("unit", unit.name.clone())
        .with("test", json!(test.map(|(name, _)| name)))
}

fn replay(
    build: &xdl::project::Build,
    unit: &Unit,
    name: &str,
    text: &str,
    events: bool,
) -> Result<Value> {
    let mut output = Vec::new();
    build
        .simulation_plan()
        .and_then(|plan| crate::vectors::planned_to(plan, events, text, &mut output))
        .map_err(|e| diagnostic(unit, Some((name, text)), e))?;
    let rows: Vec<Value> = serde_json::Deserializer::from_slice(&output)
        .into_iter()
        .collect::<std::result::Result<_, _>>()
        .map_err(|e| Error::new("E_TRACE", e.to_string()))?;
    let count = text.lines().count();
    let mut end = json!({"status":"ok","checked":count,"engine":"interpreter"});
    end[if events { "events" } else { "samples" }] = count.into();
    if rows.len() != count + 1 || rows.last() != Some(&end) {
        return Err(Error::at(
            "E_TRACE",
            &unit.tests[name],
            format!("expected {count} checked rows with complete expectations"),
        )
        .with("unit", unit.name.clone())
        .with("test", name));
    }
    end["sha256"] = hash(encoded(&Value::Array(rows)).as_bytes()).into();
    Ok(end)
}

fn elaborate<'a>(inputs: &Closure<'_>, project: &'a mut Project) -> Result<(&'a Build, bool)> {
    let unit = inputs.root;
    let base = unit.base();
    let texts = &inputs.ws.texts;
    let mut sources = BTreeMap::new();
    for pkg in &inputs.units {
        for p in pkg.sources().chain(pkg.imports.keys()) {
            sources
                .entry(relative(base, p))
                .or_insert_with(|| texts[p].clone());
        }
    }
    let params = unit
        .params
        .iter()
        .map(|(name, n)| (name.clone(), (*n).into()))
        .collect();
    let images = inputs
        .images()
        .into_iter()
        .map(|(key, p)| (key, texts[&p].clone()))
        .collect();
    let timing: BTreeMap<_, _> = unit
        .timing
        .iter()
        .map(|p| (relative(base, p), texts[p].as_str()))
        .collect();
    let timing: Vec<_> = timing.iter().map(|(p, s)| (p.as_str(), *s)).collect();
    let fail = |e| diagnostic(unit, None, e);
    let build = project
        .build_with_libraries_ref(
            &sources,
            &relative(base, &unit.source),
            &params,
            &timing,
            &images,
            &rebase(base, &inputs.libraries()),
        )
        .map_err(fail)?;
    if unit.top != build.top {
        return Err(Error::at(
            "E_TOP",
            &unit.manifest,
            format!("expected {}, got {}", unit.top, build.top),
        ));
    }
    Ok((build, sources.len() == 1))
}

fn compile(inputs: &Closure<'_>, events: bool, build: &Build, single: bool) -> Result<Value> {
    let unit = inputs.root;
    let texts = &inputs.ws.texts;
    let fail = |e| diagnostic(unit, None, e);
    let mut artifacts = json!({});
    for kind in EMITS {
        artifacts[kind] = crate::Files::artifact(single, build, kind, true, false).map_err(fail)?;
    }
    boundaries::check(inputs, &artifacts["ir"])?;
    let mut traces = json!({});
    for (name, path) in &unit.tests {
        traces[name] = replay(build, unit, name, &texts[path], events)?;
    }
    Ok(json!({"artifacts":artifacts,"traces":traces,"notices":build.notices()}))
}

fn checksum(key: &str, value: &Value) -> String {
    hash(encoded(&json!([key, value])).as_bytes())
}

fn cached(path: &Path, key: &str, unit: &Closure<'_>) -> Result<Option<Value>> {
    let raw = match fs::read(path) {
        Ok(raw) => raw,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(Error::at("E_CACHE", path, e)),
    };
    let mut entry: Value =
        serde_json::from_slice(&raw).map_err(|e| Error::at("E_CACHE", path, e))?;
    let value = entry
        .get_mut("result")
        .ok_or_else(|| Error::at("E_CACHE", path, "missing cached unit result"))?
        .take();
    if entry["sha256"] != checksum(key, &value)
        || !value["notices"].is_array()
        || !value["traces"].is_object()
        || EMITS.iter().any(|k| value["artifacts"].get(*k).is_none())
    {
        return Err(Error::at(
            "E_CACHE",
            path,
            "invalid unit checksum or artifacts",
        ));
    }
    boundaries::check(unit, &value["artifacts"]["ir"])?;
    Ok(Some(value))
}

// Write beside the destination, so replacement is a single filesystem rename.
fn publish(path: &Path, bytes: &[u8], code: &'static str) -> Result<()> {
    let fail = |e| Error::at(code, path, e);
    let parent = crate::containing_dir(path);
    fs::create_dir_all(parent).map_err(fail)?;
    let tmp = parent.join(format!(".xdl-project-{}.tmp", std::process::id()));
    let mut file = fs::File::create_new(&tmp).map_err(fail)?;
    let written = file.write_all(bytes);
    drop(file);
    if let Err(e) = written.and_then(|_| fs::rename(&tmp, path)) {
        let _ = fs::remove_file(tmp);
        return Err(fail(e));
    }
    Ok(())
}

fn unit_report(
    unit: &Closure<'_>,
    key: &str,
    state: &str,
    value: &Value,
    notices: &mut BTreeSet<String>,
) -> Value {
    let root = unit.root;
    let artifacts = &value["artifacts"];
    let mut row = json!({"top":root.top,"state":state,"key":key,"traces":value["traces"],"signature":artifacts["signature"]});
    for kind in EMITS {
        let data = &artifacts[kind];
        let content = match data.as_str() {
            Some(text) => hash(text.as_bytes()),
            None => hash(encoded(data).as_bytes()),
        };
        row["sha256"][kind] = content.into();
    }
    let mut items = vec![];
    for mut item in value["notices"].as_array().unwrap().iter().cloned() {
        let path = crate::source_key(&root.base().join(item["source"].as_str().unwrap()));
        item["source"] = relative(unit.ws.root().base(), &path).into();
        notices.insert(format!(
            "{}:{}:{}: NOTICE {}: {}",
            path.display(),
            item["at"]["line"],
            item["at"]["column"],
            item["code"].as_str().unwrap(),
            item["message"].as_str().unwrap()
        ));
        items.push(item);
    }
    if !items.is_empty() {
        row["notices"] = items.into();
    }
    let images = unit.images();
    if !images.is_empty() {
        row["images"] = json!(rebase(root.base(), &images));
    }
    if !unit.libraries().is_empty() {
        row["libraries"] = json!(rebase(root.base(), &root.libraries));
        row["bindings"] = root.edges(root.base()).into();
        let ir = &artifacts["ir"];
        let active: BTreeSet<_> = match ir["definitions"].as_object() {
            Some(defs) => defs.values().filter_map(|v| v["source"].as_str()).collect(),
            None => BTreeSet::from([ir["source"].as_str().unwrap()]),
        };
        let unused: BTreeSet<_> = unit
            .units
            .iter()
            .flat_map(|u| &u.imports)
            .filter(|(_, meta)| meta["kind"] == "module")
            .map(|(p, _)| relative(root.base(), p))
            .filter(|p| !active.contains(p.as_str()))
            .collect();
        row["instantiated"] = json!(active);
        row["unused_members"] = json!(unused);
    }
    row
}

/// Commit cache entries only after every selected configuration has passed.
pub(super) struct Session {
    pub identity: String,
    pending: Vec<(PathBuf, String)>,
    notices: BTreeSet<String>,
    dependencies: BTreeMap<String, Value>,
    project: Project,
    baseline: Option<Build>,
}

impl Session {
    pub fn new() -> Result<Self> {
        // An isolated executable may run without /proc. In that case the caller
        // must name the executable explicitly; never guess by searching PATH.
        let executable = std::env::current_exe()
            .or_else(|e| {
                std::env::args_os()
                    .next()
                    .map(PathBuf::from)
                    .filter(|p| p.is_absolute() || p.components().count() > 1)
                    .ok_or(e)
            })
            .map_err(|e| Error::new("E_TOOL", format!("cannot identify compiler: {e}")))?;
        Ok(Self {
            identity: digest(&executable)?,
            pending: Vec::new(),
            notices: BTreeSet::new(),
            dependencies: BTreeMap::new(),
            project: Project::default(),
            baseline: None,
        })
    }

    pub fn build(&mut self, selected: &Closure<'_>, opts: &Options) -> Result<Value> {
        let ws = selected.ws;
        let identity = &self.identity;
        let mut report = json!({
            "format":"xdl-build-v1","unit":selected.root.name,
            "compiler_sha256":identity,"status":"passed","units":{}
        });
        let mut output = None;
        for unit in &selected.units {
            let inputs = ws.closure(unit);
            let root = unit.name == selected.root.name;
            let key = hash(
                encoded(&json!([
                    "xdl-unit-v1",
                    identity,
                    opts.events,
                    unit.name,
                    inputs.compiler_inputs(root && (opts.matrix || opts.config.is_some())),
                    unit.target
                ]))
                .as_bytes(),
            );
            if let Some(row) = self.dependencies.get(&key) {
                report["units"][&unit.name] = row.clone();
                report["units"][&unit.name]["state"] = "reused".into();
                continue;
            }
            let entry = opts.cache.as_ref().map(|p| p.join(format!("{key}.json")));
            let previous = match &entry {
                Some(path) => cached(path, &key, &inputs)?,
                None => None,
            };
            // Matrix diffs compare checked structures even when test results
            // and rendered artifacts came from the disk cache.
            let netlist = root && matches!(opts.emit.as_deref(), Some("rtlil" | "gates"));
            let mut independent = Project::default();
            let project = if root {
                &mut self.project
            } else {
                &mut independent
            };
            let prepared = if previous.is_none() || (root && opts.matrix) || netlist {
                Some(elaborate(&inputs, project)?)
            } else {
                None
            };
            let (mut value, state) = match previous {
                Some(value) => (value, "reused"),
                None => {
                    let (build, single) = prepared.expect("uncached unit was elaborated");
                    let value = compile(&inputs, opts.events, build, single)?;
                    if let Some(path) = entry {
                        self.pending.push((
                            path,
                            encoded(&json!({"result":value,"sha256":checksum(&key,&value)})),
                        ));
                    }
                    (value, "rebuilt")
                }
            };
            let row = unit_report(&inputs, &key, state, &value, &mut self.notices);
            if opts.matrix && !root {
                self.dependencies.insert(key, row.clone());
            }
            report["units"][&unit.name] = row;
            if root {
                if let Some(kind) = &opts.emit {
                    output = Some(if netlist {
                        let (build, single) = prepared.expect("netlist needs an active build");
                        crate::Files::artifact(single, build, kind, true, false)
                            .map_err(|e| diagnostic(unit, None, e))?
                    } else {
                        value["artifacts"][kind].take()
                    });
                }
                if opts.matrix {
                    let (build, _) = prepared.unwrap();
                    let first = self.baseline.get_or_insert_with(|| build.clone());
                    let diff =
                        crate::diff::compare(first, build).map_err(|e| Error::new("E_DIFF", e))?;
                    report["comparison"] = diff;
                    report["elaboration"] = json!({"rebuilt":build.rebuilt,"reused":build.reused});
                }
            }
        }
        if !selected.root.extensions.is_null() {
            report["extensions"] = selected.root.extensions.clone();
        }
        let libraries = selected.libraries();
        if !libraries.is_empty() {
            let base = selected.root.base();
            report["libraries"] = json!(rebase(base, &libraries));
            let mut edges = BTreeMap::new();
            for row in selected.units.iter().flat_map(|unit| unit.edges(base)) {
                edges.insert(
                    (
                        row["source"].as_str().unwrap().to_owned(),
                        row["key"].as_str().unwrap().to_owned(),
                    ),
                    row,
                );
            }
            report["bindings"] = edges.into_values().collect::<Vec<_>>().into();
        }
        Ok(output.unwrap_or(report))
    }

    pub fn finish(
        self,
        opts: &Options,
        publication: Option<(&Path, &Value, &'static str)>,
    ) -> Result<()> {
        for (path, content) in self.pending {
            publish(&path, content.as_bytes(), "E_CACHE")?;
        }
        if let Some((path, value, code)) = publication {
            publish(path, encoded(value).as_bytes(), code)?;
        }
        if opts.print_notices {
            for line in self.notices {
                eprintln!("{line}");
            }
        }
        Ok(())
    }
}

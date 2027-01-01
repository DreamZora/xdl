//! External tools provide independent evidence only. The native implementation
//! path neither discovers nor executes recipes through this module.
use super::*;
use crate::commands::{coverage, physical::profile::Profile, project};
use crate::extensions::hash;

#[derive(Default)]
struct Request {
    dirs: Vec<String>,
    locked: Option<String>,
    part: Option<String>,
    package: Option<String>,
    require: BTreeSet<String>,
    project: Option<PathBuf>,
    config: Option<String>,
    invocation: Invocation,
}

pub(super) struct Audit {
    pub profile: Profile,
    pub plan: Value,
    project: Option<PathBuf>,
    config: Option<String>,
}

impl Request {
    fn parse(mut args: impl Iterator<Item = String>, execute: bool) -> Result<Self, String> {
        let mut options = Self::default();
        let task = &mut options.invocation;
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| format!("E_REQUEST: missing value for {arg}"))
            };
            match arg.as_str() {
                "--extension" => options.dirs.push(take()?),
                "--locked" if options.locked.is_none() => options.locked = Some(take()?),
                "--part" if options.part.is_none() => options.part = Some(take()?),
                "--package" if options.package.is_none() => options.package = Some(take()?),
                "--project" if options.project.is_none() => options.project = Some(take()?.into()),
                "--config" if options.config.is_none() => options.config = Some(take()?),
                "--require" => {
                    let role = take()?;
                    if role.is_empty() || !options.require.insert(role) {
                        return Err("E_REQUEST: empty or duplicate --require".into());
                    }
                }
                "--image" => {
                    task.design.option(&arg, take)?;
                }
                _ => task.option(&arg, take)?,
            }
        }
        if !execute && (task.trust || task.check || task.out.is_some()) {
            return Err("E_REQUEST: plan never accepts --trust, --check or --out".into());
        }
        if execute {
            if !task.trust {
                return Err("E_TRUST: review the task, then specify --trust to run it".into());
            }
            if options.locked.is_none() {
                return Err("E_LOCK: crosscheck requires --locked FILE".into());
            }
            if task.out.is_none() {
                return Err("E_REQUEST: crosscheck requires --out DIR".into());
            }
        }
        if options.project.is_none() && options.config.is_some() {
            return Err("E_PROJECT: --config requires --project".into());
        }
        Ok(options)
    }

    fn bind_project(
        &mut self,
        selected: &Selection<'_>,
        profile: &Profile,
    ) -> Result<Value, String> {
        let Some(path) = &self.project else {
            return Ok(Value::Null);
        };
        let task = &mut self.invocation;
        let design = &mut task.design;
        if task.inputs.contains_key("source")
            || !design.libs.is_empty()
            || !design.params.is_empty()
            || !design.images.is_empty()
        {
            return Err(
                "E_PROJECT: --project supplies source, libraries, images and parameters".into(),
            );
        }
        let mut applied = false;
        for step in &selected.task.steps {
            if step.tool == "xumi" && step.args.iter().any(|a| a == "${input.source}") {
                if !step.libraries
                    || !step.parameters
                    || step.args.iter().any(|s| {
                        matches!(
                            s.as_str(),
                            "-P" | "--lib"
                                | "--library"
                                | "--library-root"
                                | "--image"
                                | "--timing"
                        )
                    })
                {
                    return Err("E_PROJECT: source steps must forward the whole project, not override its inputs".into());
                }
                applied = true;
            }
        }
        if !applied {
            return Err("E_PROJECT: no Xumi step consumes the selected project".into());
        }
        // Physical task roots grant no implicit imports to the source project.
        // Require the project's own lock according to its native policy.
        let (files, build, plan) =
            project::snapshot(path, self.config.as_deref(), &[], false, None)?;
        profile.check_clocks(&build.timing)?;
        task.inputs.insert("source".into(), files.top);
        design.libs = files.libs;
        design.libraries = files.libraries;
        design.images = files.images;
        design.timing = files.timing;
        design.params = serde_json::from_value(plan["design"]["params"].clone())
            .map_err(|e| format!("E_PROJECT: invalid parameters: {e}"))?;
        Ok(plan)
    }

    fn preflight(
        &self,
        selected: &Selection<'_>,
        profile: &Profile,
        project: Value,
    ) -> Result<Value, String> {
        let recipe = selected.task;
        let task = &self.invocation;
        let references = recipe.references()?;
        let mut missing = BTreeSet::new();
        for (role, requested, actual) in [
            ("part", self.part.as_ref(), &profile.part),
            ("package", self.package.as_ref(), &profile.package),
        ] {
            if let Some(name) = requested.filter(|name| *name != actual) {
                missing.insert(format!("{role}:{name}"));
            }
        }
        for role in &self.require {
            if !(profile.artifacts.contains_key(role)
                || role == "coverage" && profile.coverage.is_some())
            {
                missing.insert(format!("artifact:{role}"));
            }
        }
        // Detect invalid explicit bindings even on an otherwise blocked plan.
        for (name, path) in &task.tools {
            if name == "xumi" {
                return Err("E_TOOL: xumi cannot be overridden".into());
            }
            native_tool(path)?;
        }
        for reference in &references {
            let (role, id) = reference.split_once('.').unwrap();
            let has = match role {
                "tool" => id == "xumi" || task.tools.contains_key(id),
                "input" => task.inputs.contains_key(id) || recipe.optional_inputs.contains_key(id),
                "param" => {
                    task.params.contains_key(id)
                        || recipe.defaults.contains_key(id)
                        || recipe.identifiers.contains_key(id)
                }
                _ => unreachable!("validated reference"),
            };
            if !has {
                missing.insert(format!("{role}:{id}"));
            }
        }
        let steps = recipe.steps.iter().map(|s| json!({
            "tool":s.tool,"args":s.args,"env":s.env,"expected":s.expect,"contains":s.contains,
            "outputs":s.products().collect::<Vec<_>>(),
            "libraries":s.libraries,"parameters":s.parameters
        })).collect::<Vec<_>>();
        Ok(json!({
            "format":"xumi-physical-plan-v1","execution":"not_run","purpose":"external_crosscheck",
            "status":if missing.is_empty() {"ready"} else {"blocked"},
            "requires":{"part":self.part,"package":self.package,"artifacts":self.require,
                        "references":references},
            "provides":profile.artifacts,"selected":profile.selection(&selected.name),
            "lock_status":if self.locked.is_some() {"checked"} else {"unchecked"},
            "project":project,"missing":missing,"steps":steps,"board":"not_run","signoff":false
        }))
    }
}

pub(in crate::commands) fn physical(
    mode: &str,
    mut args: impl Iterator<Item = String>,
) -> Result<ExitCode, String> {
    let task = args.next().ok_or("E_REQUEST: expected PACKAGE:TASK")?;
    let execute = mode == "crosscheck";
    let mut request = Request::parse(args, execute)?;
    let registry =
        load(&request.dirs, &mut Names::new())?.ok_or("E_EXTENSION: expected --extension DIR")?;
    if let Some(lock) = &request.locked {
        registry.check_lock(lock)?;
    }
    let selected = registry.task(&task)?;
    let profile = Profile::load(&selected).map_err(|e| format!("E_PHYSICAL_PROFILE: {e}"))?;
    let project = request.bind_project(&selected, &profile)?;
    let mut report = request.preflight(&selected, &profile, project)?;
    if report["status"] == "blocked" {
        if execute {
            return Err(format!("E_PHYSICAL_MISSING: {}", report["missing"]));
        }
        return crate::deliver(report, None, std::iter::empty());
    }
    let out = request.invocation.out.take();
    let prepared = request.invocation.prepare(&selected)?;
    if !execute {
        for (step, call) in report["steps"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .zip(&prepared.calls)
        {
            step["program"] = json!(call.program);
            step["args"] = json!(call.args);
            step["env"] = json!(call.env);
            step["expected"] = json!(call.expect);
        }
        report["tools"] = json!(prepared.tools);
        report["params"] = json!(prepared.params);
        return crate::deliver(report, None, std::iter::empty());
    }
    let audit = Audit {
        profile,
        plan: report,
        project: request.project,
        config: request.config,
    };
    let result = prepared.execute(
        &registry,
        &selected,
        &request.dirs,
        request.locked.as_deref(),
        out.as_deref().expect("checked output"),
        Some(&audit),
    )?;
    print!("{result}");
    Ok(ExitCode::SUCCESS)
}

impl Plan {
    pub(super) fn coverage(&self, dir: &Path, contract: &Path) -> Result<Value, String> {
        let paths = BTreeMap::from([
            ("contract".to_string(), contract.to_owned()),
            ("receipt".to_string(), dir.join("task.json")),
            (
                "model-root".to_string(),
                crate::containing_dir(&self.inputs["model"].path).to_owned(),
            ),
            ("iverilog".to_string(), self.tools["iverilog"].clone()),
            ("yosys".to_string(), self.tools["yosys"].clone()),
        ]);
        let report = coverage::inspect(&paths, true).map_err(|e| format!("E_COVERAGE: {e}"))?;
        if report["selected_checks_passed"] != true {
            return Err(format!(
                "E_COVERAGE: {}: {}",
                report["model"]["status"], report["timing"]
            ));
        }
        Ok(report)
    }
}

impl Audit {
    pub fn recheck_project(&self) -> Result<(), String> {
        if let Some(path) = &self.project {
            let current = project::plan(path, self.config.as_deref(), &[], false)
                .map_err(|e| format!("E_CHANGED: {e}"))?;
            if current != self.plan["project"] {
                return Err("E_CHANGED: project changed during crosscheck".into());
            }
        }
        Ok(())
    }

    pub fn finish(
        &self,
        out: &Path,
        dir: &Path,
        task: &Value,
        observed: Value,
        checking: bool,
    ) -> Result<String, String> {
        // Bind the complete receipt including transient products from the
        // original run; --check uses fresh non-transient products as witnesses.
        let task_id = hash(format!("{task:#}\n"));
        let mut result = json!({
            "format":"xumi-physical-crosscheck-v1","execution":"external_only","status":"checked",
            "selected":self.plan["selected"],"requires":self.plan["requires"],
            "provides": self.plan["provides"],"project":self.plan["project"],
            "task_sha256":task_id,"params":task["params"],"tools":task["tools"],
            "observed":observed,"missing":[],"board":"not_run","signoff":false,
            "hold":"not_checked","external_io":"not_checked"
        });
        if checking {
            let original = out
                .canonicalize()
                .map_err(|e| format!("E_STALE_TASK: {e}"))?;
            let check = || -> Result<(), String> {
                if check_output(&original, "task.json")? != task_id {
                    return Err("task receipt changed".into());
                }
                check_output(&original, "physical.json")?;
                let raw = fs::read_to_string(original.join("physical.json"))
                    .map_err(|e| e.to_string())?;
                if xumi::strict_json(&raw).map_err(|e| e.to_string())? != result {
                    return Err("physical receipt changed".into());
                }
                if self.profile.coverage.is_some()
                    && result["observed"]["coverage"]["sha256"]
                        != check_output(&original, "coverage.json")?
                {
                    return Err("coverage evidence changed".into());
                }
                Ok(())
            };
            check().map_err(|e| format!("E_STALE_TASK: {e}"))?;
            result["verified"] = true.into();
        }
        let text = format!("{result:#}\n");
        if !checking {
            new_file(&dir.join("physical.json"), text.as_bytes())?;
        }
        Ok(text)
    }
}

//! Inspect and lock explicit package roots or run one trusted public task.
mod crosscheck;
use super::process;
use crate::extensions::output::Staging;
use crate::extensions::tasks::{expand, local_name, simple_identifier, Selection, Step};
use crate::extensions::{digest, load, native_tool, Registry};
pub(super) use crosscheck::physical;
use serde::Serialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, ExitCode};
use std::time::Duration;

const HELP: &str =
    "Usage: xumi extensions --extension DIR ... [--write-lock NEW_FILE | --locked FILE]
       xumi extensions --extension DIR ... [--locked FILE] --run PACKAGE:TASK --trust --out DIR [--check]
                      [--tool ID=PROGRAM] ... [--input ID=FILE] ... [--data FILE] ...
                      [--param ID=VALUE] ... [-P NAME=NUMBER] ... [--lib FILE] ... [--timeout SECONDS]
Only schema 2 tasks on explicit roots can run. Review the recipe and trust all
tools and inputs first: external tools are supervised, not sandboxed.
Use --check to rebuild and compare an existing delivery without replacing it.
No tool is resolved on PATH. A step naming xumi uses this executable.";

type Names = BTreeMap<String, String>;

#[derive(Default)]
struct Invocation {
    tools: Names,
    inputs: Names,
    data: Vec<String>,
    params: Names,
    design: crate::DesignArgs,
    out: Option<PathBuf>,
    trust: bool,
    check: bool,
    timeout: Option<Duration>,
}

fn assignment(map: &mut Names, option: &str, item: String) -> Result<(), String> {
    let (key, value) = item
        .split_once('=')
        .ok_or_else(|| format!("E_TASK: expected {option} ID=VALUE"))?;
    if key.is_empty() || value.is_empty() || map.insert(key.into(), value.into()).is_some() {
        return Err(format!("E_TASK: invalid or duplicate {option} {item}"));
    }
    Ok(())
}

fn new_file(path: &Path, bytes: &[u8]) -> Result<(), String> {
    File::create_new(path)
        .and_then(|mut f| f.write_all(bytes))
        .map_err(|e| format!("E_OUTPUT: {}: {e}", path.display()))
}

impl Invocation {
    fn option(
        &mut self,
        arg: &str,
        mut take: impl FnMut() -> Result<String, String>,
    ) -> Result<(), String> {
        match arg {
            "--trust" if !self.trust => self.trust = true,
            "--check" if !self.check => self.check = true,
            "--out" if self.out.is_none() => self.out = Some(take()?.into()),
            "--tool" => assignment(&mut self.tools, arg, take()?)?,
            "--input" => assignment(&mut self.inputs, arg, take()?)?,
            "--param" => assignment(&mut self.params, arg, take()?)?,
            "--data" => self.data.push(take()?),
            "-P" | "--lib" => {
                self.design.option(arg, take)?;
            }
            "--timeout" if self.timeout.is_none() => {
                let seconds = take()?
                    .parse::<u64>()
                    .ok()
                    .filter(|n| *n > 0)
                    .ok_or("E_TASK: expected a positive timeout in seconds")?;
                self.timeout = Some(Duration::from_secs(seconds));
            }
            _ => return Err(format!("E_EXTENSION: unexpected argument {arg}\n{HELP}")),
        }
        Ok(())
    }
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut dirs = vec![];
    let (mut locked, mut write, mut request) = (None, None, None);
    let mut task = Invocation::default();
    let mut task_options = false;
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("E_EXTENSION: expected a value after {arg}"))
        };
        match arg.as_str() {
            "--help" | "-h" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--extension" => dirs.push(take()?),
            "--locked" if locked.is_none() => locked = Some(take()?),
            "--write-lock" if write.is_none() => write = Some(take()?),
            "--run" if request.is_none() => request = Some(take()?),
            _ => {
                task_options = true;
                task.option(&arg, take)?;
            }
        }
    }
    if write.is_some() && (locked.is_some() || request.is_some())
        || request.is_none() && task_options
    {
        return Err(format!(
            "E_EXTENSION: separate lock creation, inspection and task execution\n{HELP}"
        ));
    }
    let registry =
        load(&dirs, &mut Names::new())?.ok_or("E_EXTENSION: expected --extension DIR")?;
    if let Some(path) = &locked {
        registry.check_lock(path)?;
    }
    if let Some(name) = request {
        let selected = registry.task(&name)?;
        if selected.task.physical.is_some() {
            return Err("E_TASK: use physical crosscheck with --locked for a physical task".into());
        }
        if !task.trust {
            return Err(format!(
                "E_TRUST: review {name}, then specify --trust to run it"
            ));
        }
        let out = task.out.take().ok_or("E_TASK: --run requires --out DIR")?;
        let plan = task.prepare(&selected)?;
        let report = plan.execute(&registry, &selected, &dirs, locked.as_deref(), &out, None)?;
        print!("{report}");
    } else {
        let text = format!("{:#}\n", registry.lock);
        if let Some(file) = write {
            new_file(Path::new(&file), text.as_bytes())?;
        }
        print!("{text}");
    }
    Ok(ExitCode::SUCCESS)
}

#[derive(Serialize)]
struct Input {
    path: PathBuf,
    sha256: String,
}

impl Input {
    fn open(path: &str) -> Result<Self, String> {
        let path = std::path::absolute(path).map_err(|e| format!("E_INPUT: {path}: {e}"))?;
        if !path.is_file() {
            return Err(format!("E_INPUT: expected a file: {}", path.display()));
        }
        let sha256 = digest(&path).map_err(|e| format!("E_INPUT: {e}"))?;
        Ok(Self { path, sha256 })
    }
}

struct Call {
    program: PathBuf,
    args: Vec<String>,
    env: Names,
    expect: Option<String>,
}

#[derive(Default)]
struct Plan {
    inputs: BTreeMap<String, Input>,
    libraries: Vec<Input>,
    images: BTreeMap<String, Input>,
    exact: BTreeMap<String, Input>,
    timing: Vec<Input>,
    data: BTreeMap<String, Input>,
    tools: BTreeMap<String, PathBuf>,
    params: BTreeMap<String, Value>,
    check: bool,
    parameters: Names,
    calls: Vec<Call>,
    timeout: Duration,
}

impl Invocation {
    fn prepare(self, selected: &Selection<'_>) -> Result<Plan, String> {
        let recipe = selected.task;
        let mut plan = Plan {
            timeout: self.timeout.unwrap_or(Duration::from_secs(120)),
            params: recipe
                .defaults
                .iter()
                .map(|(k, v)| (k.clone(), json!(v)))
                .chain(
                    recipe
                        .identifiers
                        .iter()
                        .map(|(k, v)| (k.clone(), json!(v))),
                )
                .collect(),
            check: self.check,
            ..Plan::default()
        };
        if !self.data.is_empty() && !recipe.data {
            return Err("E_TASK: --data not declared by this task".into());
        }
        for path in self.data {
            let name = Path::new(&path)
                .file_name()
                .and_then(|n| n.to_str())
                .unwrap_or_default();
            if !local_name(name)
                || name == "task.json"
                || recipe
                    .steps
                    .iter()
                    .flat_map(Step::products)
                    .any(|p| p == name)
                || plan.data.contains_key(name)
            {
                return Err(format!(
                    "E_INPUT: invalid or conflicting data name {name:?}"
                ));
            }
            plan.data.insert(name.into(), Input::open(&path)?);
        }
        let mut inputs = self.inputs;
        for (id, file) in &recipe.optional_inputs {
            inputs
                .entry(id.clone())
                .or_insert_with(|| selected.files[file].display().to_string());
        }
        for (id, path) in inputs {
            let input = Input::open(&path)?;
            if recipe.sha256.get(&id).is_some_and(|d| d != &input.sha256) {
                return Err(format!("E_INPUT: wrong digest for {id}: {path}"));
            }
            plan.inputs.insert(id, input);
        }
        for (id, path) in self.tools {
            if id == "xumi" {
                return Err("E_TOOL: xumi cannot be overridden".into());
            }
            plan.tools.insert(id, native_tool(&path)?);
        }
        for (id, value) in self.params {
            let parameter = if recipe.identifiers.contains_key(&id) {
                if !simple_identifier(&value) {
                    return Err(format!("E_PARAM: expected a simple identifier for {id}"));
                }
                Value::String(value)
            } else {
                json!(value
                    .parse::<u64>()
                    .map_err(|_| format!("E_PARAM: expected a nonnegative integer for {id}"))?)
            };
            plan.params.insert(id, parameter);
        }
        for (id, value) in self.design.params {
            plan.parameters.insert(id, value.to_string());
        }
        if !plan.parameters.is_empty() && !recipe.steps.iter().any(|step| step.parameters) {
            return Err("E_PARAM: task does not accept -P".into());
        }
        if !self.design.libs.is_empty() && !recipe.steps.iter().any(|step| step.libraries) {
            return Err("E_TASK: task does not accept --lib".into());
        }
        for path in self.design.libs {
            plan.libraries.push(Input::open(&path)?);
        }
        if !self.design.images.is_empty() && !recipe.steps.iter().any(|s| s.libraries) {
            return Err("E_TASK: task does not forward image bindings".into());
        }
        for (key, path) in self.design.images {
            plan.images.insert(key, Input::open(&path)?);
        }
        for (key, path) in self.design.libraries {
            plan.exact.insert(key, Input::open(&path)?);
        }
        for path in self.design.timing {
            plan.timing.push(Input::open(&path)?);
        }
        let mut used = BTreeSet::new();
        for step in &recipe.steps {
            let mut resolve = |role: &str, id: &str| -> Result<String, String> {
                used.insert(format!("{role}.{id}"));
                let path = match role {
                    "file" => &selected.files[id],
                    "tool" => {
                        if id == "xumi" && !plan.tools.contains_key(id) {
                            plan.tools.insert(
                                id.into(),
                                std::env::current_exe()
                                    .map_err(|e| format!("E_TOOL: xumi: {e}"))?,
                            );
                        }
                        plan.tools
                            .get(id)
                            .ok_or_else(|| format!("E_TOOL: missing --tool {id}=PROGRAM"))?
                    }
                    "input" => {
                        &plan
                            .inputs
                            .get(id)
                            .ok_or_else(|| format!("E_INPUT: missing --input {id}=FILE"))?
                            .path
                    }
                    "param" => {
                        return plan
                            .params
                            .get(id)
                            .map(|p| p.as_str().map_or_else(|| p.to_string(), str::to_owned))
                            .ok_or_else(|| format!("E_PARAM: missing --param {id}=NUMBER"))
                    }
                    _ => unreachable!("validated reference"),
                };
                path.to_str()
                    .map(str::to_owned)
                    .ok_or_else(|| format!("E_TASK: non-UTF-8 path for {id}"))
            };
            let program = resolve("tool", &step.tool)?.into();
            let mut args = step
                .args
                .iter()
                .map(|s| expand(s, &mut resolve))
                .collect::<Result<Vec<_>, _>>()?;
            if step.parameters {
                for (key, value) in &plan.parameters {
                    args.extend(["-P".into(), format!("{key}={value}")]);
                }
            }
            if step.libraries {
                for input in &plan.libraries {
                    args.extend(["--lib".into(), input.path.display().to_string()]);
                }
                for (key, input) in &plan.images {
                    args.extend(["--image".into(), format!("{key}={}", input.path.display())]);
                }
                for (key, input) in &plan.exact {
                    args.extend([
                        "--library".into(),
                        format!("{key}={}", input.path.display()),
                    ]);
                }
                for input in &plan.timing {
                    args.extend(["--timing".into(), input.path.display().to_string()]);
                }
            }
            let mut env = Names::new();
            for (key, value) in &step.env {
                env.insert(key.clone(), expand(value, &mut resolve)?);
            }
            let expect = step
                .expect
                .as_ref()
                .map(|s| expand(s, &mut resolve))
                .transpose()?;
            plan.calls.push(Call {
                program,
                args,
                env,
                expect,
            });
        }
        for key in plan
            .inputs
            .keys()
            .map(|k| format!("input.{k}"))
            .chain(plan.tools.keys().map(|k| format!("tool.{k}")))
            .chain(plan.params.keys().map(|k| format!("param.{k}")))
        {
            if !used.contains(&key) {
                return Err(format!("E_TASK: unused argument {key}"));
            }
        }
        Ok(plan)
    }
}

fn compare(path: &str, stdout: &[u8]) -> Result<(), String> {
    let expected = fs::read(path).map_err(|e| format!("E_INPUT: {path}: {e}"))?;
    if expected.trim_ascii().is_empty() {
        return Err(format!("E_EXPECT: empty expectation {path}"));
    }
    if stdout != expected {
        let offset = expected
            .iter()
            .zip(stdout)
            .take_while(|(a, b)| a == b)
            .count();
        let line = expected[..offset].iter().filter(|c| **c == b'\n').count() + 1;
        let value = |s: &[u8]| {
            s.get(offset)
                .map_or_else(|| "EOF".into(), |b| format!("0x{b:02x}"))
        };
        return Err(format!(
            "E_EXPECT: {path}: line {line}, byte {offset}: expected {}, got {}",
            value(&expected),
            value(stdout)
        ));
    }
    Ok(())
}

fn check_output(dir: &Path, name: &str) -> Result<String, String> {
    let path = dir.join(name);
    let metadata = path
        .metadata()
        .map_err(|e| format!("E_OUTPUT: {name}: {e}"))?;
    if !metadata.is_file()
        || metadata.len() == 0
        || path.canonicalize().as_ref().ok() != Some(&path)
    {
        return Err(format!("E_OUTPUT: expected a nonempty local file: {name}"));
    }
    digest(&path).map_err(|e| format!("E_OUTPUT: {e}"))
}

impl Call {
    fn execute(&self, dir: &Path, step: &Step, timeout: Duration) -> Result<Value, String> {
        for name in step.products() {
            if dir.join(name).symlink_metadata().is_ok() {
                return Err(format!("E_OUTPUT: stale output {name}"));
            }
        }
        let mut command = Command::new(&self.program);
        command.args(&self.args).envs(&self.env).current_dir(dir);
        let result = process::checked(&mut command, timeout)?;
        if let Some(path) = &self.expect {
            compare(path, &result.stdout)?;
        }
        if let Some(name) = &step.stdout {
            let path = dir.join(name);
            if path.parent().and_then(|p| p.canonicalize().ok()).as_deref() != path.parent() {
                return Err(format!("E_OUTPUT: invalid directory for {name}"));
            }
            new_file(&path, &result.stdout)?;
        }
        let mut outputs = Names::new();
        for name in step.products() {
            outputs.insert(name.clone(), check_output(dir, name)?);
            if let Some(terms) = step.contains.get(name) {
                let text = fs::read_to_string(dir.join(name))
                    .map_err(|e| format!("E_OUTPUT: {name}: {e}"))?;
                for term in terms {
                    if !text.contains(term) {
                        return Err(format!("E_EXPECT: {name}: missing {term:?}"));
                    }
                }
            }
        }
        Ok(self.record(
            step,
            outputs,
            &json!(String::from_utf8_lossy(&result.stderr)),
        ))
    }

    fn record(&self, step: &Step, outputs: Names, stderr: &Value) -> Value {
        json!({"tool":step.tool,"program":self.program,"args": self.args,"env":self.env,
            "outputs":outputs,"expect":self.expect,"stderr":stderr})
    }
}

impl Plan {
    fn tool_ids(&self) -> Result<Names, String> {
        self.tools
            .iter()
            .map(|(id, file)| Ok((id.clone(), digest(file)?)))
            .collect()
    }

    // Only the reviewed recipe supplies file names or arguments. Never run
    // commands read back from a delivery being checked.
    fn saved_steps(
        &self,
        out: &Path,
        selected: &Selection<'_>,
        request: &Value,
    ) -> Result<Vec<Value>, String> {
        let dir = out.canonicalize().map_err(|e| format!("E_OUTPUT: {e}"))?;
        let receipt = dir.join("task.json");
        if !receipt.symlink_metadata().is_ok_and(|m| m.is_file()) {
            return Err("E_STALE_TASK: expected a regular task.json".into());
        }
        let text = fs::read_to_string(receipt).map_err(|e| format!("E_STALE_TASK: {e}"))?;
        let mut saved =
            xumi::strict_json(&text).map_err(|e| format!("E_STALE_TASK: task.json: {e}"))?;
        let saved = saved
            .as_object_mut()
            .ok_or("E_STALE_TASK: expected an object")?;
        let Some(Value::Array(steps)) = saved.remove("steps") else {
            return Err("E_STALE_TASK: missing steps".into());
        };
        if steps.len() != self.calls.len() || request.as_object() != Some(saved) {
            return Err("E_STALE_TASK: task, lock, tools, inputs or parameters changed".into());
        }
        for (name, input) in &self.data {
            let path = dir.join(name);
            if !path.symlink_metadata().is_ok_and(|m| m.is_file()) || digest(&path)? != input.sha256
            {
                return Err(format!("E_STALE_TASK: changed data: {name}"));
            }
        }
        let mut stable = false;
        for ((step, call), record) in selected.task.steps.iter().zip(&self.calls).zip(&steps) {
            let mut outputs = Names::new();
            for name in step.products() {
                let sha = check_output(&dir, name).map_err(|e| format!("E_STALE_TASK: {e}"))?;
                if record["outputs"][name] != sha {
                    return Err(format!("E_STALE_TASK: changed output: {name}"));
                }
                stable |= !selected.task.transient.contains(name);
                outputs.insert(name.clone(), sha);
            }
            if !record["stderr"].is_string()
                || *record != call.record(step, outputs, &record["stderr"])
            {
                return Err("E_STALE_TASK: step differs from task declaration".into());
            }
        }
        if !stable {
            return Err("E_TASK: --check requires a reproducible output".into());
        }
        Ok(steps)
    }

    fn recheck(
        &self,
        dir: &Path,
        registry: &Registry,
        dirs: &[String],
        locked: Option<&str>,
    ) -> Result<(), String> {
        registry.recheck(dirs, locked)?;
        for (name, input) in &self.data {
            if digest(&dir.join(name)).map_err(|e| format!("E_CHANGED: {e}"))? != input.sha256 {
                return Err(format!(
                    "E_CHANGED: staged data changed during task: {name}"
                ));
            }
        }
        for input in self
            .inputs
            .values()
            .chain(self.data.values())
            .chain(&self.libraries)
            .chain(self.images.values())
            .chain(self.exact.values())
            .chain(&self.timing)
        {
            if digest(&input.path).map_err(|e| format!("E_CHANGED: {e}"))? != input.sha256 {
                return Err(format!(
                    "E_CHANGED: input changed during task: {}",
                    input.path.display()
                ));
            }
        }
        Ok(())
    }

    fn execute(
        &self,
        registry: &Registry,
        selected: &Selection<'_>,
        dirs: &[String],
        locked: Option<&str>,
        out: &Path,
        physical: Option<&crosscheck::Audit>,
    ) -> Result<String, String> {
        let stage = if self.check {
            Staging::rebuild(out)?
        } else {
            Staging::new(out)?
        };
        let executables = self.tool_ids()?;
        let mut report = json!({"format":"xumi-task-v1","task":selected.name,"lock":registry.lock,
                "inputs":self.inputs,"libraries":self.libraries,"data":self.data,"tools":self.tools,"params":self.params,
                "parameters":self.parameters, "executables":executables});
        if let Some(audit) = physical {
            report["project"] = audit.plan["project"].clone();
            report["images"] = json!(self.images);
            report["timing"] = json!(self.timing);
            report["libraries_by_key"] = json!(self.exact);
        }
        let saved = if self.check {
            Some(self.saved_steps(out, selected, &report)?)
        } else {
            None
        };
        let dir = &stage.products;
        for (name, input) in &self.data {
            fs::copy(&input.path, dir.join(name)).map_err(|e| format!("E_INPUT: {name}: {e}"))?;
        }
        let mut steps = vec![];
        for (i, (call, step)) in self.calls.iter().zip(&selected.task.steps).enumerate() {
            let result = call.execute(dir, step, self.timeout);
            self.recheck(dir, registry, dirs, locked)?;
            steps.push(result.map_err(|e| {
                format!(
                    "E_TASK: {} step {} ({}): {e}",
                    selected.name,
                    i + 1,
                    step.tool
                )
            })?);
        }
        for step in &steps {
            for (name, sha) in step["outputs"].as_object().unwrap() {
                if *sha != check_output(dir, name)? {
                    return Err(format!("E_CHANGED: a later step changed {name}"));
                }
            }
        }
        if self.tool_ids()? != executables {
            return Err("E_CHANGED: tool changed during task".into());
        }
        if let Some(previous) = &saved {
            for (i, step) in steps.iter().enumerate() {
                for (name, sha) in step["outputs"].as_object().unwrap() {
                    if !selected.task.transient.contains(name)
                        && previous[i]["outputs"][name] != *sha
                    {
                        return Err(format!("E_STALE_TASK: rebuilt output differs: {name}"));
                    }
                }
            }
        }
        if let Some(audit) = physical {
            let mut observed = audit.profile.observe(dir, &steps)?;
            // The coverage checker reads the freshly produced task, never the
            // caller's old commands or paths. Only declared stable outputs are
            // compared to the prior build, as in ordinary --check.
            report["steps"] = Value::Array(steps);
            new_file(&dir.join("task.json"), format!("{report:#}\n").as_bytes())?;
            if let Some(id) = &audit.profile.coverage {
                let coverage = self.coverage(dir, &selected.files[id])?;
                new_file(
                    &dir.join("coverage.json"),
                    format!("{coverage:#}\n").as_bytes(),
                )?;
                observed["coverage"] = json!({"status":"checked","file":"coverage.json","sha256":check_output(dir,"coverage.json")?});
                self.recheck(dir, registry, dirs, locked)?;
                if self.tool_ids()? != executables {
                    return Err("E_CHANGED: tool changed during coverage".into());
                }
            } else {
                observed["coverage"] = json!({"status":"not_run"});
            }
            audit.recheck_project()?;
            if let Some(previous) = saved {
                report["steps"] = Value::Array(previous);
            }
            let output = audit.finish(out, dir, &report, observed, self.check)?;
            if !self.check {
                stage.publish()?;
            }
            return Ok(output);
        }
        if let Some(previous) = saved {
            report["verified"] = json!(true);
            report["steps"] = Value::Array(previous);
            return Ok(format!("{report:#}\n"));
        }
        report["steps"] = Value::Array(steps);
        let text = format!("{report:#}\n");
        new_file(&dir.join("task.json"), text.as_bytes())?;
        stage.publish()?;
        Ok(text)
    }
}

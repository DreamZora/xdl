//! A paired-port candidate needs both the target package's pin-level test
//! and a new replay of the caller's access pattern on that same mapping.
mod model;

use super::Plan;
use crate::commands::mapping::tools::{command, read, Scratch};
use crate::commands::process;
use crate::extensions::{digest, hash, native_tool, tasks::simple_identifier};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    extension: String,
    locked: String,
    task: String,
    top: String,
    cell: String,
    width: usize,
    depth: usize,
    mask_grain: usize,
    models: Vec<String>,
    inputs: BTreeMap<String, String>,
    tools: BTreeMap<String, String>,
}

impl Profile {
    fn check(&self, plan: &Plan) -> Result<(), String> {
        if !simple_identifier(&self.top) || !simple_identifier(&self.cell) {
            return Err("expected simple macro top and cell names".into());
        }
        if self.depth != plan.depth
            || self.width != plan.write_width
            || self.mask_grain != plan.mask_grain
        {
            return Err(format!(
                "macro requires depth {}, width {}, mask grain {}",
                self.depth, self.width, self.mask_grain
            ));
        }
        let mut seen = BTreeSet::new();
        if self.models.is_empty()
            || self
                .models
                .iter()
                .any(|name| !seen.insert(name) || !self.inputs.contains_key(name))
        {
            return Err("expected a nonempty list of distinct model input IDs".into());
        }
        for id in ["yosys", "iverilog", "vvp"] {
            if !self.tools.contains_key(id) {
                return Err(format!("missing explicit tool: {id}"));
            }
        }
        Ok(())
    }

    // Use only the reviewed profile to construct argv. The new task receipt
    // supplies identities and checked outputs, never executable arguments.
    fn run_task(&self, base: &Path, work: &Path) -> Result<Value, String> {
        let mut cmd = Command::new(env::current_exe().map_err(|e| e.to_string())?);
        cmd.current_dir(base)
            .args([
                "extensions",
                "--extension",
                &self.extension,
                "--locked",
                &self.locked,
                "--run",
                &self.task,
                "--trust",
                "--out",
            ])
            .arg(work);
        for (flag, fields) in [("--input", &self.inputs), ("--tool", &self.tools)] {
            for (id, path) in fields {
                if !simple_identifier(id) {
                    return Err(format!("invalid task argument {id:?}"));
                }
                cmd.arg(flag).arg(format!("{id}={path}"));
            }
        }
        let result = process::checked(&mut cmd, Duration::from_secs(300))?;
        serde_json::from_slice(&result.stdout).map_err(|e| format!("task report: {e}"))
    }
}

fn product(work: &Path, receipt: &Value, name: &str) -> Result<Vec<u8>, String> {
    let bytes = read(&work.join(name))?;
    let id = hash(&bytes);
    let steps = receipt["steps"].as_array().ok_or("missing task steps")?;
    if !steps.iter().any(|step| step["outputs"][name] == id) {
        return Err(format!("not a checked task output: {name}"));
    }
    Ok(bytes)
}

pub(super) fn qualify(
    profile: &str,
    plan: &Plan,
    events: &[Value],
) -> Result<(Value, String), String> {
    let text = crate::read_source(profile)?;
    let config: Profile = toml::from_str(&text).map_err(|e| format!("{profile}: {e}"))?;
    config.check(plan)?;
    let base = crate::containing_dir(Path::new(profile))
        .canonicalize()
        .map_err(|e| format!("{profile}: {e}"))?;
    let work = Scratch::new(&env::temp_dir().canonicalize().map_err(|e| e.to_string())?)?;
    let task = work.0.join("task");
    let receipt = config.run_task(&base, &task)?;
    let physical = product(&task, &receipt, "physical.txt")?;
    let mapped = product(&task, &receipt, "mapped.v")?;
    let netlist = product(&task, &receipt, "mapped.json")?;

    // Use exactly the same models as the extension task. Explicitly snapshot
    // them so the preprocessor, elaborator and simulator all see one version.
    let mut sources = Vec::new();
    for (i, id) in config.models.iter().enumerate() {
        let bytes = read(&base.join(&config.inputs[id]))?;
        if hash(&bytes) != receipt["inputs"][id]["sha256"] {
            return Err(format!("model input changed: {id}"));
        }
        if String::from_utf8_lossy(&bytes).contains("`include") {
            return Err(format!("model {id} must be self-contained"));
        }
        let name = format!("model{i}.v");
        fs::write(work.0.join(&name), bytes).map_err(|e| e.to_string())?;
        sources.push(name);
    }
    let tool = |name: &str| -> Result<PathBuf, String> {
        let path = base.join(&config.tools[name]);
        let exe = native_tool(path.to_str().ok_or("invalid tool path")?)?;
        if digest(&exe)? != receipt["executables"][name] {
            return Err(format!("task tool changed: {name}"));
        }
        Ok(exe)
    };
    let iverilog = tool("iverilog")?;
    let mut args = vec!["-g2012", "-E", "-o", "models.v"];
    args.extend(sources.iter().map(String::as_str));
    command(&work.0, &iverilog, &args)?;
    fs::write(work.0.join("mapped.v"), &mapped).map_err(|e| e.to_string())?;
    let script = format!("read_verilog -sv -defer models.v mapped.v; hierarchy -check -top {}; proc; write_json expanded.json", config.top);
    command(&work.0, &tool("yosys")?, &["-qp", &script])?;
    let inventory = model::inspect(&config, &netlist, &read(&work.0.join("expanded.json"))?)?;
    let checked = model::replay(&config, &work.0, events, &iverilog, &tool("vvp")?)?;
    let report = json!({
        "top":config.top,"cell":config.cell,"inventory":inventory,"task":config.task,
        "events":events.len(), "checked":checked,
        "physical":std::str::from_utf8(&physical).map_err(|e|e.to_string())?.trim_end(),
        "profile_sha256": hash(text), "mapped_sha256":hash(&mapped),
        "inputs":receipt["inputs"],"executables":receipt["executables"],"lock":receipt["lock"]
    });
    Ok((
        report,
        String::from_utf8(mapped).map_err(|e| e.to_string())?,
    ))
}

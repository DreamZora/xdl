//! Inspect only the parameter specializations reached from this mapped top.
use super::{contract::Contract, decode, digest, paths::Port, read, Fields};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Deserialize)]
pub(super) struct Netlist {
    modules: Fields<Module>,
}

#[derive(Deserialize)]
struct Module {
    cells: Fields<Gate>,
    ports: Fields<Port>,
    attributes: Option<Fields<String>>,
}

#[derive(Deserialize)]
struct Gate {
    r#type: String,
}

impl Netlist {
    pub fn check(&self, plan: &Contract, expanded: bool) -> Result<&Fields<Port>, String> {
        let top = self
            .modules
            .get(&plan.top)
            .ok_or_else(|| format!("missing mapped top {}", plan.top))?;
        let mut counts = Fields::new();
        for gate in top.cells.values() {
            let mut name = &gate.r#type;
            if expanded {
                let module = self
                    .modules
                    .get(name)
                    .ok_or_else(|| format!("missing elaborated module {name}"))?;
                name = module
                    .attributes
                    .as_ref()
                    .and_then(|attrs| attrs.get("hdlname"))
                    .unwrap_or(name);
            }
            *counts.entry(name.clone()).or_insert(0usize) += 1;
        }
        if plan.cells != counts {
            return Err(format!(
                "{} cell inventory mismatch: expected {:?}, got {counts:?}",
                if expanded { "elaborated" } else { "mapped" },
                plan.cells
            ));
        }
        Ok(&top.ports)
    }

    fn blackboxes<'a>(&'a self, plan: &'a Contract) -> Result<BTreeSet<&'a str>, String> {
        self.check(plan, true)?;
        let mut pending = vec![plan.top.as_str()];
        let mut visited = BTreeSet::new();
        let mut boxes = BTreeSet::new();
        while let Some(name) = pending.pop() {
            if !visited.insert(name) {
                continue;
            }
            let body = &self.modules[name];
            let attributes = body
                .attributes
                .as_ref()
                .ok_or_else(|| format!("missing model attributes for {name}"))?;
            for key in ["blackbox", "whitebox"] {
                if let Some(bits) = attributes.get(key) {
                    if u64::from_str_radix(bits, 2).map_err(|_| format!("invalid {name}.{key}"))?
                        != 0
                    {
                        boxes.insert(attributes.get("hdlname").map_or(name, String::as_str));
                    }
                }
            }
            pending.extend(
                body.cells
                    .values()
                    .map(|c| c.r#type.as_str())
                    .filter(|kind| self.modules.contains_key(*kind)),
            );
        }
        Ok(boxes)
    }
}

struct Work(PathBuf);

impl Drop for Work {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn snapshot(files: Fields<Vec<u8>>, netlist: &[u8]) -> Result<Work, String> {
    let dir = std::env::temp_dir().join(format!("xumi-coverage-{}", std::process::id()));
    let mut builder = fs::DirBuilder::new();
    #[cfg(unix)]
    {
        use std::os::unix::fs::DirBuilderExt;
        builder.mode(0o700);
    }
    builder
        .create(&dir)
        .map_err(|e| format!("{}: {e}", dir.display()))?;
    let work = Work(dir);
    let pinned = work.0.join("pinned");
    fs::create_dir(&pinned).map_err(|e| e.to_string())?;
    for (name, bytes) in &files {
        for line in String::from_utf8_lossy(bytes)
            .lines()
            .filter(|l| l.contains("`include"))
        {
            let include = line
                .trim()
                .strip_prefix("`include")
                .and_then(|s| s.trim_start().strip_prefix('"'))
                .and_then(|s| s.strip_suffix('"'));
            if !include.is_some_and(|s| files.contains_key(s)) {
                return Err(format!("unbound model include in {name}: {line}"));
            }
        }
        fs::write(pinned.join(name), bytes).map_err(|e| format!("{name}: {e}"))?;
    }
    fs::write(work.0.join("mapped.json"), netlist).map_err(|e| e.to_string())?;
    Ok(work)
}

fn elaborate(
    plan: &Contract,
    tools: &Fields<PathBuf>,
    work: &Path,
) -> Result<Option<Value>, String> {
    let mut prepare = vec![
        "-g2012".to_string(),
        "-E".into(),
        "-o".into(),
        "models.v".into(),
    ];
    prepare.extend(plan.model.defines.iter().map(|name| format!("-D{name}")));
    prepare.extend(["-I".into(), "pinned".into()]);
    prepare.extend(
        plan.model
            .sources
            .iter()
            .map(|name| format!("pinned/{name}")),
    );
    // Only the validated ASCII top identifier is inserted into a Yosys command.
    let script = format!(
        "read_verilog -defer models.v dut.v; hierarchy -check -top {}; proc; write_json expanded.json",
        plan.top
    );
    for (tool, args) in [
        ("iverilog", prepare.iter().map(String::as_str).collect()),
        (
            "yosys",
            vec!["-qp", "read_json mapped.json; write_verilog -noattr dut.v"],
        ),
        (
            "iverilog",
            vec![
                "-g2012",
                "-s",
                &plan.top,
                "-o",
                "elaborated",
                "models.v",
                "dut.v",
            ],
        ),
        ("yosys", vec!["-qp", &script]),
    ] {
        let mut cmd = Command::new(&tools[tool]);
        cmd.current_dir(work).args(args);
        if let Err(error) =
            crate::commands::process::checked(&mut cmd, std::time::Duration::from_secs(60))
        {
            let status = if error.contains("E_PROCESS: launch_error,")
                || error.contains("E_PROCESS: timeout,")
            {
                "tool_unavailable"
            } else {
                "elaboration_failed"
            };
            return Ok(Some(json!({"status":status,"tool":tool,"error":error})));
        }
    }
    Ok(None)
}

pub(super) fn inspect(
    plan: &Contract,
    root: &Path,
    netlist: &[u8],
    tools: Option<&Fields<PathBuf>>,
) -> Result<Value, String> {
    let mut files = Fields::new();
    let mut hashes = Fields::new();
    let mut missing = Vec::new();
    for name in plan.model.files.keys() {
        match fs::read(root.join(name)) {
            Ok(data) => {
                hashes.insert(name.clone(), digest(&data));
                files.insert(name.clone(), data);
            }
            Err(_) => missing.push(name),
        }
    }
    if !missing.is_empty() {
        return Ok(json!({"status":"missing_model","files":hashes,"missing":missing}));
    }
    if hashes != plan.model.files {
        return Ok(json!({"status":"model_mismatch","files":hashes}));
    }
    let Some(tools) = tools else {
        return Ok(json!({"status":"files_checked","files":hashes}));
    };
    let work = snapshot(files, netlist)?;
    if let Some(mut failure) = elaborate(plan, tools, &work.0)? {
        failure["files"] = json!(hashes);
        return Ok(failure);
    }
    let design: Netlist = decode("expanded.json", &read(&work.0.join("expanded.json"))?)?;
    let boxes = design.blackboxes(plan)?;
    Ok(json!({
        "status": if boxes.is_empty() { "elaborated" } else { "blackbox" },
        "files": hashes,
        "blackboxes": boxes
    }))
}

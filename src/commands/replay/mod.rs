//! Replay a flattened Yosys mapping against independent, complete event vectors.
mod contract;
mod events;
pub(crate) mod netlist;
mod writes;

use super::mapping::tools::{command, digest, file_digest, read, version, Scratch};
use contract::{Model, Plan};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const HELP: &str = "Usage: xumi replay CONTRACT --netlist NET.json --vectors EVENTS.jsonl
                  --yosys FILE --iverilog FILE --vvp FILE [--model-root DIR] [--receipt FILE]
       xumi replay writes WRITES.json
Use only trusted HDL models and tools. Events and write edges are numbered from 1.
Exit: 0 matched, 1 mismatched or merged writes, 2 invalid input or unavailable evidence.";

pub(super) struct Replay<'a> {
    pub(super) contract: &'a Path,
    pub(super) netlist: &'a Path,
    pub(super) vectors: &'a Path,
    pub(super) model_root: Option<&'a Path>,
    pub(super) receipt: Option<&'a Path>,
    pub(super) yosys: &'a Path,
    pub(super) iverilog: &'a Path,
    pub(super) vvp: &'a Path,
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let first = args.next();
    if matches!(first.as_deref(), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    match first
        .ok_or_else(|| HELP.to_owned())
        .and_then(|first| request(first, args))
    {
        Ok(report) => {
            println!("{report:#}");
            let passed = matches!(report["status"].as_str(), Some("passed" | "matched"));
            Ok(ExitCode::from(u8::from(!passed)))
        }
        Err(message) => {
            eprintln!("E_REPLAY: {message}");
            Ok(ExitCode::from(2))
        }
    }
}

fn request(first: String, mut args: impl Iterator<Item = String>) -> Result<Value, String> {
    if first == "writes" {
        let file = args.next().ok_or("missing writes file")?;
        if args.next().is_some() {
            return Err("expected a single writes file".into());
        }
        return writes::compare(&read(Path::new(&file))?);
    }
    let mut contract = None;
    let mut options = BTreeMap::new();
    let mut args = std::iter::once(first).chain(args);
    while let Some(flag) = args.next() {
        if !flag.starts_with('-') && contract.is_none() {
            contract = Some(PathBuf::from(flag));
            continue;
        }
        if !matches!(
            flag.as_str(),
            "--netlist"
                | "--vectors"
                | "--model-root"
                | "--receipt"
                | "--yosys"
                | "--iverilog"
                | "--vvp"
        ) {
            return Err(format!("unknown argument {flag}"));
        }
        let path = args
            .next()
            .ok_or_else(|| format!("missing value for {flag}"))?;
        if path.is_empty() || options.insert(flag.clone(), PathBuf::from(path)).is_some() {
            return Err(format!("invalid or duplicate option {flag}"));
        }
    }
    let get = |name| options.get(name).map(PathBuf::as_path);
    let required = |name| get(name).ok_or_else(|| format!("missing {name}"));
    replay(Replay {
        contract: contract.as_deref().ok_or("missing replay contract")?,
        netlist: required("--netlist")?,
        vectors: required("--vectors")?,
        model_root: get("--model-root"),
        receipt: get("--receipt"),
        yosys: required("--yosys")?,
        iverilog: required("--iverilog")?,
        vvp: required("--vvp")?,
    })
}

fn store(work: &Path, name: &str, bytes: impl AsRef<[u8]>) -> Result<(), String> {
    fs::write(work.join(name), bytes).map_err(|e| format!("{name}: {e}"))
}

fn execute(work: &Path, tool: &Path, args: &[&str]) -> Result<Vec<u8>, String> {
    let out = command(work, tool, args)?;
    let warnings = String::from_utf8_lossy(&out.stderr);
    for line in warnings.lines() {
        if ["Resizing cell port", "dangling input port", "coerced to"]
            .iter()
            .any(|word| line.contains(word))
            || line.contains("expects ") && line.contains(" bit")
            || line.contains("runing ") && line.contains(" high bits")
            || line.contains("parameter ") && line.contains(" not found")
        {
            return Err(format!("port mismatch: {line}"));
        }
    }
    Ok(out.stdout)
}

// Snapshot every declared file, including headers. Only literal, pinned includes
// may refer to another file during Icarus preprocessing.
fn snapshot(work: &Path, model: &Model, root: &Path) -> Result<(), String> {
    let pinned = work.join("pinned");
    fs::create_dir(&pinned).map_err(|e| e.to_string())?;
    for (name, expected) in &model.files {
        let bytes = read(&root.join(name))?;
        if digest(&bytes) != *expected {
            return Err(format!("model mismatch: {name}"));
        }
        for line in bytes.split(|b| *b == b'\n') {
            let line = String::from_utf8_lossy(line);
            if line.contains("`include") {
                let included = line
                    .trim()
                    .strip_prefix("`include")
                    .filter(|s| s.starts_with(char::is_whitespace))
                    .and_then(|s| s.trim().strip_prefix('"'))
                    .and_then(|s| s.strip_suffix('"'));
                if !included.is_some_and(|key| model.files.contains_key(key)) {
                    return Err(format!("unbound model include in {name}: {line}"));
                }
            }
        }
        store(&pinned, name, bytes)?;
    }
    Ok(())
}

fn preprocess(work: &Path, model: &Model, iverilog: &Path) -> Result<(), String> {
    let mut args = vec!["-g2005", "-E", "-o", "models.v", "-I", "pinned"];
    let options: Vec<_> = model
        .defines
        .iter()
        .map(|s| format!("-D{s}"))
        .chain(model.sources.iter().map(|s| format!("pinned/{s}")))
        .collect();
    args.extend(options.iter().map(String::as_str));
    execute(work, iverilog, &args)?;
    Ok(())
}

fn simulate(
    req: &Replay,
    work: &Path,
    plan: &Plan,
    net: &netlist::Netlist,
) -> Result<Vec<u8>, String> {
    let mut sources = vec![];
    if let Some(model) = &plan.model {
        preprocess(work, model, req.iverilog)?;
        sources.push("models.v");
    }
    let top = &plan.top;
    // An optimization before check can silently turn an undriven net into a constant.
    let convert = format!("read_json net.json; check -assert {top}; write_verilog -noattr dut.v");
    execute(work, req.yosys, &["-qp", &convert])?;
    sources.push("dut.v");
    let elaborate = format!(
        "read_verilog -defer {}; hierarchy -simcheck -top {top}; proc; check -assert; write_json expanded.json",
        sources.join(" ")
    );
    execute(work, req.yosys, &["-qp", &elaborate])?;
    net.check_models(top, &read(&work.join("expanded.json"))?)?;
    store(work, "bench.v", events::bench(plan))?;
    let mut args = vec!["-g2005", "-s", "xumi_replay_bench", "-o", "sim"];
    args.extend(sources);
    args.push("bench.v");
    execute(work, req.iverilog, &args)?;
    execute(work, req.vvp, &["sim"])
}

pub(super) fn replay(req: Replay<'_>) -> Result<Value, String> {
    let raw = read(req.contract)?;
    let plan = Plan::parse(&raw)?;
    let net_bytes = read(req.netlist)?;
    let net = netlist::Netlist::parse(&net_bytes)?;
    let pins = net.inspect(&plan)?;
    let scratch = Scratch::new(&std::env::temp_dir())?;
    let work = &scratch.0;
    let (vectors, clocks) = events::prepare(&plan, req.vectors, work)?;
    let hashes = BTreeMap::from([
        ("contract", digest(raw)),
        ("netlist", digest(&net_bytes)),
        ("vectors", vectors),
    ]);
    if let Some(path) = req.receipt {
        contract::check_receipt(&read(path)?, &hashes)?;
    }
    match (&plan.model, req.model_root) {
        (Some(model), Some(root)) => snapshot(work, model, root)?,
        (None, None) => {}
        _ => return Err("specify --model-root exactly for model contracts".into()),
    }
    let tools = [
        ("yosys", req.yosys),
        ("iverilog", req.iverilog),
        ("vvp", req.vvp),
    ];
    let mut executables = BTreeMap::new();
    let mut versions = BTreeMap::new();
    for (name, path) in tools {
        executables.insert(name, file_digest(path)?);
    }
    for (name, path) in tools {
        versions.insert(name, version(path, &["-V"])?);
    }
    store(work, "net.json", net_bytes)?;
    let trace = simulate(&req, work, &plan, &net)?;
    let (mismatches, first) = events::compare(&plan, work, &trace)?;

    for (name, path) in tools {
        if file_digest(path)? != executables[name] {
            return Err(format!("tool changed during replay: {name}"));
        }
    }
    for (name, path) in [
        ("contract", req.contract),
        ("netlist", req.netlist),
        ("vectors", req.vectors),
    ] {
        if file_digest(path)? != hashes[name] {
            return Err(format!("input changed during replay: {name}"));
        }
    }
    if let Some(path) = req.receipt {
        contract::check_receipt(&read(path)?, &hashes)?;
    }
    if let (Some(model), Some(root)) = (&plan.model, req.model_root) {
        for (name, expected) in &model.files {
            if file_digest(&root.join(name))? != *expected {
                return Err(format!("model changed during replay: {name}"));
            }
        }
    }

    let passed = mismatches == 0 && pins["status"] != "failed";
    Ok(json!({
        "format":"xumi-replay-v1", "top":plan.top, "status":if passed {"passed"} else {"failed"},
        "inputs":hashes, "binding":if req.receipt.is_some() {"checked"} else {"unchecked"},
        "model":plan.model, "cells":plan.cells, "pins":pins, "timing":"not_run",
        "clocks":clocks, "warmup":plan.warmup, "outputs":plan.outputs.iter().cloned().collect::<BTreeMap<_,_>>(),
        "tools":executables, "versions":versions, "events":plan.events, "checked":plan.events-plan.warmup,
        "first":first, "mismatches":mismatches, "functional_replay":if mismatches == 0 {"passed"} else {"failed"}
    }))
}

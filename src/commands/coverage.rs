//! Audit one mapped inventory and the selected synchronous pins of a routed design.
mod contract;
mod delivery;
mod models;
mod paths;

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

type Fields<T> = BTreeMap<String, T>;

const USAGE: &str =
    "Usage: xumi coverage CONTRACT --netlist MAPPED.json --routed ROUTED.json --report REPORT.json
       [--model-root DIR] [--receipt RECEIPT.json] [--elaborate --iverilog PATH --yosys PATH]
       xumi coverage CONTRACT_V2 --receipt TASK.json [--model-root DIR]
       [--elaborate --iverilog PATH --yosys PATH]
Check models, routed pins and timing evidence. V2 reads outputs next to the
trusted extension task receipt; the package declares all artifact names.
Only --elaborate runs Icarus and Yosys on trusted files; it does not simulate.
Success requires a matching receipt, executable models and all selected timings met.";

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let args: Vec<_> = args.collect();
    if args
        .iter()
        .any(|arg| matches!(arg.as_str(), "-h" | "--help"))
    {
        println!("{USAGE}");
        return Ok(ExitCode::SUCCESS);
    }
    match assess(args.into_iter()) {
        Ok(report) => {
            println!("{report:#}");
            Ok(if report["selected_checks_passed"] == true {
                ExitCode::SUCCESS
            } else {
                ExitCode::FAILURE
            })
        }
        Err(error) => {
            eprintln!("E_COVERAGE: {error}");
            Ok(ExitCode::from(2))
        }
    }
}

fn assess(mut args: impl Iterator<Item = String>) -> Result<Value, String> {
    let mut files = BTreeMap::new();
    let mut elaborate = false;
    while let Some(flag) = args.next() {
        let (key, path) = match flag.as_str() {
            "--elaborate" if !elaborate => {
                elaborate = true;
                continue;
            }
            "--netlist" | "--routed" | "--report" | "--model-root" | "--receipt" | "--iverilog"
            | "--yosys" => (
                &flag[2..],
                args.next()
                    .ok_or_else(|| format!("missing path for {flag}"))?,
            ),
            s if !s.starts_with('-') => ("contract", flag.clone()),
            _ => return Err(format!("unknown or repeated option {flag}")),
        };
        if files.insert(key.to_string(), PathBuf::from(path)).is_some() {
            return Err(format!("duplicate {key}"));
        }
    }
    if !files.contains_key("contract") {
        return Err(format!("missing contract\n{USAGE}"));
    }
    if elaborate && (!files.contains_key("iverilog") || !files.contains_key("yosys")) {
        return Err("--elaborate requires explicit --iverilog PATH and --yosys PATH".into());
    }
    if !elaborate && (files.contains_key("iverilog") || files.contains_key("yosys")) {
        return Err("tool selection requires --elaborate".into());
    }
    inspect(&files, elaborate)
}

fn read(path: &Path) -> Result<Vec<u8>, String> {
    std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))
}

fn digest(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut text = String::with_capacity(64);
    for byte in Sha256::digest(bytes) {
        write!(text, "{byte:02x}").unwrap();
    }
    text
}

fn decode<T: serde::de::DeserializeOwned>(label: &str, bytes: &[u8]) -> Result<T, String> {
    // Check all object keys before deserializing any map. In particular, a
    // second driver or clock with the same key must not silently win.
    let text = std::str::from_utf8(bytes).map_err(|e| format!("{label}: {e}"))?;
    xumi::SavedMap::parse(text).map_err(|e| format!("{label}: {e}"))?;
    serde_json::from_str(text).map_err(|e| format!("{label}: {e}"))
}

pub(super) fn inspect(files: &Fields<PathBuf>, elaborate: bool) -> Result<Value, String> {
    let contract = read(&files["contract"])?;
    let plan = contract::Contract::parse(&contract)?;
    let mut inputs = Fields::from([("contract".to_string(), digest(&contract))]);
    let receipt = files.get("receipt");
    let mut raw = BTreeMap::new();
    if let Some(spec) = &plan.joint {
        let path = receipt.ok_or("v2 requires --receipt TASK.json")?;
        if ["netlist", "routed", "report"]
            .iter()
            .any(|k| files.contains_key(*k))
        {
            return Err("v2 requires the complete task; do not override its outputs".into());
        }
        raw = delivery::artifacts(path, spec, &mut inputs)?;
    } else {
        for key in ["netlist", "routed", "report"] {
            let path = files
                .get(key)
                .ok_or_else(|| format!("missing {key}\n{USAGE}"))?;
            let data = read(path)?;
            inputs.insert(key.to_string(), digest(&data));
            raw.insert(key, data);
        }
        if let Some(path) = receipt {
            let recorded: Fields<String> = decode("receipt", &read(path)?)?;
            if recorded != inputs {
                return Err("receipt does not match artifacts".into());
            }
        }
    }
    let mapped: models::Netlist = decode("netlist", &raw["netlist"])?;
    let ports = mapped.check(&plan, false)?;
    let routed = decode("routed", &raw["routed"])?;
    let report = decode("report", &raw["report"])?;
    let mut timing = paths::timing(&plan.timing, ports, &routed, &report)?;
    if let Some(spec) = &plan.joint {
        let result = paths::assess(&plan, spec, ports, &routed, &report, &raw)?;
        if timing["status"] == "met" {
            timing["status"] = if result["missing"] == json!([]) {
                result["secondary"]["status"].clone()
            } else {
                json!("incomplete")
            };
        }
        timing["joint"] = result;
    }
    let root = files.get("model-root").map_or_else(
        || files["contract"].parent().unwrap_or(Path::new(".")),
        PathBuf::as_path,
    );
    let model = models::inspect(&plan, root, &raw["netlist"], elaborate.then_some(files))?;
    let passed = receipt.is_some() && timing["status"] == "met" && model["status"] == "elaborated";
    Ok(json!({
        "format": plan.format,
        "inputs": inputs,
        "binding": if receipt.is_some() { "checked" } else { "unchecked" },
        "top": plan.top,
        "cells": plan.cells,
        "model": model,
        "timing": timing,
        "functional_replay": "not_run",
        "selected_checks_passed": passed
    }))
}

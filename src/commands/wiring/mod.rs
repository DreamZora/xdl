//! Check independent endpoint intent against one elaboration, not saved RTL.
mod chain;
mod check;
mod layout;
mod stream;
use crate::{DesignArgs, Files};
pub(crate) use check::verify;
pub(crate) use layout::{generate, identifier, layout, Field};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::process::ExitCode;
use xumi::project::{Build, Project};

const HELP: &str = "Usage: xumi wiring check CONTRACT.json TOP.xum [OPTIONS]
       xumi wiring layout CONTRACT.json NAME
       xumi wiring plan CONTRACT.json [--library-root DIR]
       xumi wiring emit CONTRACT.json CHOICE [--library-root DIR]
check reports drivers and links; stream adds clock, capacity and latency probes.
plan compares stream adapters or checks an explicit chain and its state budgets.
Use choice chain to emit the specified sequence, including each input branch.
For named chain payloads specify payload.source and payload.port instead of width.
emit checks an explicit choice and writes its ordinary Xumi source to stdout.
layout writes an ordinary combinational Xumi module to stdout.
OPTIONS: [--lib FILE]... [--library KEY=FILE]... [--library-root DIR]...
         [-P NAME=VALUE]... [--image NAME=FILE]...";

pub(crate) fn location(unit: &Value, at: &Value) -> String {
    format!(
        "{}:{}:{}-{}",
        unit["source"].as_str().unwrap(),
        at["line"],
        at["column"],
        at["end_column"]
    )
}

// Keep paths in generated comments on one line, including non-ASCII file
// names and control characters. Use the original generator's JSON escapes.
pub(crate) fn quote(text: &str) -> String {
    let mut out = String::new();
    for c in Value::from(text).to_string().encode_utf16() {
        if c < 127 {
            out.push(c as u8 as char);
        } else {
            write!(out, "\\u{c:04x}").unwrap();
        }
    }
    out
}

type Layouts = BTreeMap<String, Vec<Field>>;

fn object<'a>(spec: &'a Value, key: &str) -> Result<&'a Map<String, Value>, String> {
    static EMPTY: std::sync::LazyLock<Map<String, Value>> = std::sync::LazyLock::new(Map::new);
    match spec.get(key) {
        None => Ok(&EMPTY),
        Some(v) => v
            .as_object()
            .ok_or_else(|| format!("expected {key} object")),
    }
}

fn layouts(spec: &Value, path: &str) -> Result<Layouts, String> {
    let keys = [
        "top",
        "instances",
        "checks",
        "complete",
        "layouts",
        "links",
        "payloads",
    ];
    if !spec
        .as_object()
        .is_some_and(|obj| obj.keys().all(|k| keys.contains(&k.as_str())))
    {
        return Err(format!("allowed keys {keys:?}"));
    }
    let mut groups = Layouts::new();
    for (name, group) in object(spec, "layouts")? {
        if !identifier(name) {
            return Err(format!("invalid layout name {name:?}"));
        }
        groups.insert(
            name.clone(),
            layout(group, &format!("{path}#/layouts/{name}"))?,
        );
    }
    Ok(groups)
}

pub(crate) fn exports(
    top: &str,
    overlay: Option<&str>,
    design: DesignArgs,
) -> Result<(Value, Value, Vec<String>), String> {
    let snapshot = snapshot(top, overlay, design)?;
    Ok((snapshot.ir, snapshot.mapping, snapshot.notices))
}

struct Snapshot {
    build: Build,
    ir: Value,
    mapping: Value,
    notices: Vec<String>,
}

fn snapshot(top: &str, overlay: Option<&str>, mut design: DesignArgs) -> Result<Snapshot, String> {
    design.libs.sort();
    let files = Files {
        top: top.into(),
        libs: design.libs,
        libraries: design.libraries,
        library_roots: design.library_roots,
        images: design.images,
        timing: design.timing,
        extensions: None,
        output: None,
    };
    let (build, _) = files.build_with_overlay(
        &mut Project::for_wiring(),
        &design.params,
        std::iter::empty(),
        overlay,
        None,
    )?;
    let emit = |target| {
        Files::artifact(files.libs.is_empty(), &build, target, true, false)
            .map_err(|e| files.diagnostic(e))
    };
    let ir = emit("ir")?;
    let mapping = emit("map")?;
    // IR and RTL map share a snapshot. Compare the texts, including imported
    // library indices, before reporting their compiler-provided identities.
    for (path, text) in build.source_files() {
        if overlay.is_some() && path == top {
            continue;
        }
        if crate::read_source(path)? != text {
            return Err(format!("sources: {path} changed while compiling"));
        }
    }
    Ok(Snapshot {
        notices: build.notices().iter().map(ToString::to_string).collect(),
        ir,
        mapping,
        build,
    })
}

impl Snapshot {
    fn check(&mut self, mut spec: Value, path: &str) -> Result<Value, String> {
        if spec.get("chain").is_some() {
            return chain::check(spec, path, self);
        }
        match spec.as_object_mut().and_then(|s| s.remove("stream")) {
            Some(value) => stream::check(&spec, value, path, self),
            None => verify(&spec, path, &self.ir, &self.mapping),
        }
    }
}

// A review must check the draft's actual bindings and stream behavior,
// not the files still on disk. Return canonical input IDs for the diff.
pub(super) fn review(
    build: Build,
    spec: Value,
    path: &str,
) -> Result<(Value, std::collections::BTreeSet<String>), String> {
    if spec["chain"].get("payload").is_some() {
        return Err(
            "review requires the frozen candidates[0].contract from wiring plan for named payloads"
                .into(),
        );
    }
    let mut snapshot = Snapshot {
        mapping: build.rtl_map(true, false).map_err(|e| e.message)?,
        ir: build.dump(),
        notices: Vec::new(),
        build,
    };
    let report = snapshot.check(spec, path)?;
    let pins = check::checked_inputs(&report, &snapshot.ir, &snapshot.mapping)?;
    let mut summary =
        json!({"status":"matched", "checked":report["checked"].as_object().map_or(0, Map::len)});
    if let Some(stream) = report.get("stream") {
        summary["stream"] = stream["sampled"].clone();
    }
    Ok((summary, pins))
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let action = args.next().ok_or(HELP)?;
    let mut design = DesignArgs::default();
    let mut positional = Vec::new();
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--help" | "-h" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--lib" | "--library" | "--library-root" | "--image" | "-P"
                if action == "check"
                    || (matches!(action.as_str(), "emit" | "plan")
                        && matches!(arg.as_str(), "--library" | "--library-root")) =>
            {
                design.option(&arg, || {
                    args.next()
                        .ok_or_else(|| format!("missing argument after {arg}"))
                })?;
            }
            _ if arg.starts_with('-') => return Err(format!("unexpected argument {arg}\n{HELP}")),
            _ => positional.push(arg),
        }
    }
    if matches!(action.as_str(), "--help" | "-h") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let (contract, name) = match (action.as_str(), positional.as_slice()) {
        ("plan", [contract]) => (contract, None),
        ("emit" | "layout" | "check", [contract, name]) => (contract, Some(name.as_str())),
        _ => return Err(HELP.into()),
    };
    let produce = || -> Result<ExitCode, String> {
        let text = std::fs::read_to_string(contract).map_err(|e| e.to_string())?;
        let spec = xumi::strict_json(&text).map_err(|e| e.to_string())?;
        let mut notices = Vec::new();
        let result = match (action.as_str(), name) {
            ("layout", Some(name)) => {
                let groups = layouts(&spec, contract)?;
                let fields = groups
                    .get(name)
                    .ok_or_else(|| format!("layouts: unknown layout {name}"))?;
                Value::String(generate(name, fields, None)?)
            }
            ("check", Some(name)) => {
                let mut snapshot = snapshot(name, None, design)?;
                let mut report = snapshot.check(spec, contract)?;
                notices = snapshot.notices;
                report["contract"] = Value::from(contract.clone());
                report
            }
            ("plan" | "emit", choice) => {
                let (out, advisories) = if spec.get("chain").is_some() {
                    chain::plan(spec, contract, choice, design)?
                } else {
                    stream::plan(spec, choice, design)?
                };
                notices = advisories;
                out
            }
            _ => return Err(HELP.into()),
        };
        let code = crate::deliver(result, None, std::iter::empty())?;
        for notice in notices {
            eprintln!("{notice}");
        }
        Ok(code)
    };
    produce().map_err(|e| format!("E_WIRING: {contract}: {e}"))
}

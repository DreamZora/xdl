//! Check independent endpoint intent against one elaboration, not saved RTL.
mod check;
mod layout;
use crate::{DesignArgs, Files};
pub(crate) use check::verify;
pub(crate) use layout::{generate, identifier, layout, Field};
use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::process::ExitCode;
use xdl::project::Project;

const HELP: &str = "Usage: xdl wiring check CONTRACT.json TOP.xdl [OPTIONS]
       xdl wiring layout CONTRACT.json NAME
check reports declared drivers, interface links and their source locations as JSON.
layout writes an ordinary combinational XDL module to stdout.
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
    let keys = ["top", "instances", "checks", "complete", "layouts", "links"];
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
    mut design: DesignArgs,
) -> Result<(Value, Value, Vec<String>), String> {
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
        &mut Project::default(),
        &design.params,
        std::iter::empty(),
        overlay,
    )?;
    let build = build.with_array_views();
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
    Ok((
        ir,
        mapping,
        build.notices().iter().map(ToString::to_string).collect(),
    ))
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
            "--lib" | "--library" | "--library-root" | "--image" | "-P" if action == "check" => {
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
    let [contract, name] = positional.as_slice() else {
        return Err(HELP.into());
    };
    let produce = || -> Result<ExitCode, String> {
        let text = std::fs::read_to_string(contract).map_err(|e| e.to_string())?;
        let spec = xdl::strict_json(&text).map_err(|e| e.to_string())?;
        let mut notices = Vec::new();
        let result = match action.as_str() {
            "layout" => {
                let groups = layouts(&spec, contract)?;
                let fields = groups
                    .get(name)
                    .ok_or_else(|| format!("layouts: unknown layout {name}"))?;
                Value::String(generate(name, fields, None)?)
            }
            "check" => {
                let (ir, mapping, advisories) = exports(name, None, design)?;
                notices = advisories;
                let mut report = verify(&spec, contract, &ir, &mapping)?;
                report["contract"] = Value::from(contract.clone());
                report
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

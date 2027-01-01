//! One immutable elaboration provides the RTL, the interface and the line map.
//! Consumers never need to load the source tree or run the Xumi compiler.
mod checks;
#[cfg(all(feature = "named-data", feature = "static-generate"))]
mod parametric;

use super::digest;
use crate::extensions::output::{output_error, Staging};
use crate::DesignArgs;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const HELP: &str = "Usage: xumi export TOP.xum --out DIR --format v|sv [OPTIONS]
  --parametric             preserve SV value parameters across a fixed hierarchy; no -P
  --example TB.v|TB.sv     include a self-contained consumer testbench, without running it
  --require NAME           require an exportable top-level verify assertion (repeatable)
  --check                  compare the whole directory with a fresh export; never write
  -P NAME=VALUE  --lib FILE  --library KEY=FILE  --library-root DIR  --image KEY=FILE  --timing FILE
       xumi export MANIFEST.toml --out DIR --format v|sv [--events] [--config NAME]
                   [--extension DIR]... [--locked] [--check] [--require NAME]... [--example FILE]
A manifest selects one fixed configuration; declared tests run before publication.
Creates a new directory with independent RTL, map, manifest and integrity list.
Eligible port assertions live in checks.v (checks.sv for --parametric).";

type Products = BTreeMap<String, Vec<u8>>;

#[derive(Default)]
struct Options {
    design: DesignArgs,
    config: Option<String>,
    events: bool,
    locked: bool,
    extensions: Vec<PathBuf>,
    required: BTreeSet<String>,
    example: Option<String>,
    check: bool,
    parametric: bool,
}

fn pretty(value: &Value) -> Vec<u8> {
    let mut bytes = serde_json::to_vec_pretty(value).expect("JSON value");
    bytes.push(b'\n');
    bytes
}

fn package(
    top: String,
    language: &str,
    out: &Path,
    options: Options,
) -> Result<(Products, Value), String> {
    if options.parametric && (language != "sv" || !options.design.params.is_empty()) {
        return Err("E_PARAMETRIC: --parametric requires --format sv without -P".into());
    }
    let mut project = None;
    let (sources, build) = if top.ends_with(".toml") {
        if options.parametric
            || !options.design.params.is_empty()
            || !options.design.libs.is_empty()
            || !options.design.libraries.is_empty()
            || !options.design.library_roots.is_empty()
            || !options.design.timing.is_empty()
            || !options.design.images.is_empty()
        {
            return Err("E_EXPORT: a project export requires one fixed manifest configuration; declare design inputs in the manifest".into());
        }
        let (files, build, selection) = super::project::snapshot(
            Path::new(&top),
            options.config.as_deref(),
            &options.extensions,
            options.locked,
            Some(options.events),
        )?;
        if !options.check {
            // Staging creates missing parent directories. Protect the first
            // missing component too, before touching any project input path.
            let dest = out
                .ancestors()
                .take_while(|p| !p.as_os_str().is_empty() && !p.exists())
                .last()
                .unwrap_or(out);
            let lock = &selection["design"]["lockfile"];
            for path in
                selection["absent"].as_array().unwrap().iter().chain(
                    std::iter::once(lock).filter(|p| !Path::new(p.as_str().unwrap()).exists()),
                )
            {
                crate::protect_candidate(path.as_str().unwrap(), dest.to_str().unwrap())
                    .map_err(|e| format!("E_OUTPUT: {e}"))?;
            }
        }
        project = Some(json!({
            "identity":selection["identity"],"config":options.config,
            "verification":selection["verification"]
        }));
        (files, build)
    } else {
        if options.parametric && !options.design.timing.is_empty() {
            return Err("E_PARAMETRIC: external timing requires a fixed export".into());
        }
        if options.config.is_some()
            || options.events
            || options.locked
            || !options.extensions.is_empty()
        {
            return Err(
                "E_EXPORT: --config, --events, --locked and --extension require a project manifest"
                    .into(),
            );
        }
        options.design.snapshot(top)?
    };
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    let design = format!("design.{language}");
    let mut files = Products::new();
    let (rtl, map, verification, observers, definitions) = if options.parametric {
        #[cfg(not(all(feature = "named-data", feature = "static-generate")))]
        return Err("E_PARAMETRIC: this build lacks named-data and static-generate support".into());
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        {
            let bundle = parametric::generate(&build, &options.required)?;
            files.insert("params.json".into(), pretty(&bundle.contract));
            let names = bundle
                .contract
                .get("definitions")
                .cloned()
                .unwrap_or_else(|| json!(build.order));
            (
                bundle.rtl,
                bundle.map,
                bundle.verification,
                bundle.observers,
                names,
            )
        }
    } else {
        let (rtl, map) = build
            .rtl_with_dual_map(language, true, false)
            .map_err(|e| sources.diagnostic(e))?;
        let (verification, observers) = checks::render(&build, &options.required)?;
        (rtl, map, verification, observers, json!(build.order))
    };
    files.insert(design.clone(), rtl.into_bytes());
    files.insert("map.json".into(), pretty(&map));
    if !observers.is_empty() {
        let file = verification["file"]
            .as_str()
            .expect("generated checker file");
        files.insert(file.into(), observers.into_bytes());
    }
    let example = if let Some(path) = options.example {
        let suffix = match Path::new(&path).extension().and_then(|ext| ext.to_str()) {
            Some(ext @ ("v" | "sv")) => ext,
            _ => return Err(format!("{path}: E_EXPORT: expected a .v or .sv testbench")),
        };
        let source = crate::read_source(&path)?;
        if source.trim().is_empty() {
            return Err(format!("{path}: E_EXPORT: empty example"));
        }
        let name = format!("example.{suffix}");
        files.insert(name.clone(), source.into_bytes());
        Some(name)
    } else {
        None
    };
    let mut manifest = json!({
        "format":"xumi-rtl-export-v1", "compiler":env!("CARGO_PKG_VERSION"),
        "top":build.top, "language":language,
        "mode":if options.parametric {"parametric"} else {"fixed"},
        "compile_order":[design], "definitions":definitions,
        "signature":build.signature(), "signature_scope":if options.parametric {"default"} else {"fixed"},
        "map":"map.json", "parameters_file":options.parametric.then_some("params.json"),
        "verification":verification, "example":example
    });
    if let Some(project) = project {
        manifest["project"] = project;
    }
    files.insert("manifest.json".into(), pretty(&manifest));
    // A consumer without Xumi must be able to reject mixed or damaged files,
    // including a line map copied from an earlier revision of the same design.
    let sums: String = files
        .iter()
        .map(|(name, data)| format!("{}  {name}\n", digest(data)))
        .collect();
    files.insert("SHA256SUMS".into(), sums.into_bytes());
    Ok((files, manifest))
}

fn compare(out: &Path, files: &Products) -> Result<(), String> {
    let stale = |path: &Path| format!("{}: E_STALE: does not match this export", path.display());
    if !out.symlink_metadata().is_ok_and(|m| m.is_dir()) {
        return Err(stale(out));
    }
    for (name, expected) in files {
        let path = out.join(name);
        if !path
            .symlink_metadata()
            .is_ok_and(|m| m.is_file() && m.len() == expected.len() as u64)
            || !fs::read(&path).is_ok_and(|actual| actual == *expected)
        {
            return Err(stale(&path));
        }
    }
    for entry in fs::read_dir(out).map_err(output_error)? {
        let entry = entry.map_err(output_error)?;
        if !entry
            .file_name()
            .to_str()
            .is_some_and(|name| files.contains_key(name))
        {
            return Err(stale(&entry.path()));
        }
    }
    Ok(())
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut top = None;
    let mut out = None;
    let mut language = None;
    let mut options = Options::default();
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("E_EXPORT: missing value for {arg}"))
        };
        match arg.as_str() {
            "-h" | "--help" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--out" if out.is_none() => out = Some(take()?),
            "--format" if language.is_none() => language = Some(take()?),
            "--example" if options.example.is_none() => options.example = Some(take()?),
            "--require" => {
                let name = take()?;
                if name.is_empty() || !options.required.insert(name.clone()) {
                    return Err(format!(
                        "E_EXPORT_RULE: expected a unique assertion name, got {name:?}"
                    ));
                }
            }
            "--parametric" if !options.parametric => options.parametric = true,
            "--check" if !options.check => options.check = true,
            "--config" if options.config.is_none() => options.config = Some(take()?),
            "--locked" if !options.locked => options.locked = true,
            "--events" if !options.events => options.events = true,
            "--extension" => options.extensions.push(take()?.into()),
            "-P" | "--lib" | "--library" | "--library-root" | "--image" | "--timing" => {
                options.design.option(&arg, take)?;
            }
            _ if !arg.starts_with('-') && top.is_none() => top = Some(arg),
            _ => return Err(format!("E_EXPORT: unexpected {arg}\n{HELP}")),
        }
    }
    let (Some(top), Some(out), Some(language @ ("sv" | "v"))) = (top, out, language.as_deref())
    else {
        return Err(format!(
            "E_EXPORT: expected TOP.xum, --out DIR and --format v|sv\n{HELP}"
        ));
    };
    let dir: PathBuf = Path::new(&out).components().collect();
    if dir.file_name().is_none() {
        return Err(format!(
            "E_OUTPUT: expected a named export directory, got {out:?}"
        ));
    }
    let check = options.check;
    let (files, manifest) = package(top, language, &dir, options)?;
    if check {
        compare(&dir, &files)?;
    } else {
        let stage = Staging::new(&dir)?;
        for (name, bytes) in &files {
            fs::write(stage.products.join(name), bytes).map_err(output_error)?;
        }
        stage.publish()?;
    }
    crate::deliver(manifest, None, std::iter::empty())
}

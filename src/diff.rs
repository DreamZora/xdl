//! Compare two independently elaborated logical projects. Metrics are structural,
//! not synthesis results, equivalence claims or physical timing estimates.
mod objects;
mod paths;

use crate::{extensions, DesignArgs, Files};
use serde_json::{json, Value};
use std::fmt::Write as _;
use std::process::ExitCode;
use xdl::project::{Build, Project};

const HELP: &str = "Usage: xdl diff OLD NEW [--json] [options] [--old options] [--new options]
Compare logical hardware, not source text or placed cells. Both sides accept
-P NAME=VALUE, --lib FILE, --library KEY=FILE, --library-root DIR, --image NAME=FILE,
--timing FILE, --extension DIR and --extension-lock FILE. Options before the
first --old or --new apply to both designs. Exit 0 on any successful comparison.";

fn elaborate(top: String, mut args: DesignArgs) -> Result<(Build, Value), String> {
    let extensions = extensions::load(&args.package_dirs, &mut args.libraries)?;
    if let Some(registry) = &extensions {
        registry.check_sources(std::iter::once(&top).chain(&args.libs))?;
        if let Some(lock) = &args.lock_file {
            registry.check_lock(lock)?;
        }
    } else if args.lock_file.is_some() {
        return Err("E_EXTENSION: expected --extension DIR".into());
    }
    args.libs.sort();
    let files = Files {
        top,
        libs: args.libs,
        libraries: args.libraries,
        library_roots: args.library_roots,
        timing: args.timing,
        images: args.images,
        extensions,
        output: None,
    };
    let (build, _) = files.build(&mut Project::default(), &args.params, std::iter::empty())?;
    let summary = paths::analyze(&build).map_err(|e| files.diagnostic(e))?;
    Ok((build, summary))
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let old = args.next().ok_or(HELP)?;
    if matches!(old.as_str(), "--help" | "-h") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let new = args.next().filter(|s| !s.starts_with('-')).ok_or(HELP)?;
    let mut common = DesignArgs::default();
    let mut sections = [None, None];
    let mut side = None;
    let mut machine = false;
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--json" if !machine => machine = true,
            "--old" | "--new" => {
                let idx = usize::from(arg == "--new");
                if sections[idx].replace(common.clone()).is_some() {
                    return Err(format!("duplicate {arg}"));
                }
                side = Some(idx);
            }
            _ => {
                let take = || {
                    args.next()
                        .ok_or_else(|| format!("missing argument after {arg}"))
                };
                let inputs = if let Some(i) = side {
                    sections[i].as_mut().unwrap()
                } else {
                    &mut common
                };
                if !inputs.option(&arg, take)? {
                    return Err(format!("unexpected argument {arg}\n{HELP}"));
                }
            }
        }
    }
    let [before, after] = sections;
    let (a, left) = elaborate(old, before.unwrap_or_else(|| common.clone()))
        .map_err(|e| format!("old: {e}"))?;
    let (b, right) = elaborate(new, after.unwrap_or(common)).map_err(|e| format!("new: {e}"))?;
    let changes = objects::compare(&a, &b, &left, &right);
    let mut warnings = vec![];
    // No naming heuristics: call attention to any non-uniform shift among
    // outputs whose register distance was known in both snapshots.
    let mut shifts = std::collections::BTreeMap::new();
    for (pin, info) in left["outputs"].as_object().unwrap() {
        if let (Some(x), Some(y)) = (
            info["latency"].as_i64(),
            right["outputs"][pin]["latency"].as_i64(),
        ) {
            shifts.entry(y - x).or_insert(pin);
        }
    }
    if shifts.len() > 1 {
        let examples: Vec<_> = shifts
            .iter()
            .map(|(n, name)| format!("{name} {n:+}"))
            .collect();
        warnings.push(json!({
            "kind":"latency", "path":b.top,
            "message": format!("Output register distances changed differently ({}); check alignment", examples.join(", "))
        }));
    }
    let changed = !changes.is_empty() || left["metrics"] != right["metrics"];
    let report = json!({"format":"xdl-diff-v1","changed":changed,
                        "old":left,"new":right,"changes":changes,"warnings":warnings});
    for (name, build) in [("old", a), ("new", b)] {
        for notice in build.notices() {
            eprintln!("{name}: {notice}");
        }
    }
    let result = if machine {
        report
    } else {
        Value::String(render(&report))
    };
    crate::deliver(result, None, std::iter::empty())
}

fn render(report: &Value) -> String {
    let old = &report["old"];
    let new = &report["new"];
    let mut out = format!(
        "Hardware diff: {} -> {} (logical IR, not mapped cells)\n",
        old["top"].as_str().unwrap(),
        new["top"].as_str().unwrap()
    );
    if report["changed"] == false {
        out.push_str("No structural changes.\n");
        return out;
    }
    for (key, a) in old["metrics"].as_object().unwrap() {
        let b = &new["metrics"][key];
        if a != b {
            write!(out, "  {key}: {a} -> {b}").unwrap();
            if let (Some(v), Some(w)) = (a.as_i64(), b.as_i64()) {
                write!(out, " ({:+})", w - v).unwrap();
            }
            out.push('\n');
        }
    }
    for item in report["changes"].as_array().unwrap() {
        writeln!(
            out,
            "{} {}",
            item["kind"].as_str().unwrap(),
            item["path"].as_str().unwrap()
        )
        .unwrap();
        for (label, side) in [('-', "old"), ('+', "new")] {
            if let Some(values) = item[side].as_object() {
                write!(
                    out,
                    "  {label} {}:{}:{}",
                    values["source"].as_str().unwrap(),
                    values["line"],
                    values["column"]
                )
                .unwrap();
                for (key, v) in values {
                    if !matches!(key.as_str(), "source" | "line" | "column") {
                        write!(out, " {key}={v}").unwrap();
                    }
                }
                out.push('\n');
            }
        }
    }
    for w in report["warnings"].as_array().unwrap() {
        writeln!(out, "warning: {}", w["message"].as_str().unwrap()).unwrap();
    }
    out
}

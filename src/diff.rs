//! Compare elaborated designs, adding behavioral, synthesis or proof evidence
//! only for the checks the caller requested. Keep structural changes independent.
mod behavior;
mod objects;
mod paths;

use crate::commands::{physical, resources, verify};
use crate::{extensions, DesignArgs, Files};
use serde_json::{json, Value};
use std::fmt::Write as _;
use std::process::ExitCode;
use xdl::project::{Build, Project};

const HELP: &str = "Usage: xdl diff OLD NEW [--json] [options] [--old options] [--new options]
Compare logical hardware by default. Both sides accept
-P NAME=VALUE, --lib FILE, --library KEY=FILE, --library-root DIR, --image NAME=FILE,
--timing FILE, --extension DIR and --extension-lock FILE. Options before the
first --old or --new apply to both designs. Successful comparisons including
differences return 0. For a synthesis budget, exits 2/3/4/5 mean exceeded,
tool failure, incomparable inputs and uncovered rules respectively.
  --synth sv|v|rtlil|gates|all --yosys PATH    compare synthesized hardware
  --budget FILE                              enforce resource limits
  --equiv --equiv-yosys PATH                 check equivalence
    [--equiv-target sv|v|rtlil|gates] [--equiv-depth N] [--equiv-timeout SEC]
  --target FILE --toolchain FILE --physical-out NEW_DIR
    Compare physical results. Physical budget failure returns 1 unless a
    synthesis budget has already set a more specific exit code.
Replay common inputs: --sim FILE or --events FILE (use - for stdin).
  --observe PIN                    restrict raw comparison to selected outputs
  --state PATH                     also sample a signal relative to the top
  --delay PIN=N                    compare after edges with new shifted by N
  --transaction VALID[&READY]:DATA[,TAG]  compare accepted payloads in order
  --clock CLK                      choose a clock for delay/transaction checks
  --capture FILE                   save a difference or simulation error (new file)
  --replay-bundle FILE             rerun saved inputs with OLD fixed and NEW edited
  xdl diff --replay-bundle FILE [--json]  reproduce offline without project files
Observation, state, delay and transaction options may repeat. A matching trace
does not prove equivalence. The changed flag always refers to structure.";

pub(crate) fn elaborate(top: String, mut args: DesignArgs) -> Result<(Build, Value), String> {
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
    if old == "--replay-bundle" {
        let file = args.next().ok_or(HELP)?;
        let machine = match args.next().as_deref() {
            None => false,
            Some("--json") if args.next().is_none() => true,
            _ => return Err(HELP.into()),
        };
        return deliver(behavior::replay(&file)?, machine);
    }
    let new = args.next().filter(|s| !s.starts_with('-')).ok_or(HELP)?;
    let mut common = DesignArgs::default();
    let mut sections = [None, None];
    let mut side = None;
    let mut machine = false;
    let mut behavior = behavior::DiffOptions::default();
    let mut synthesis = resources::DiffOptions::default();
    let mut physical = physical::DiffOptions::default();
    let mut equivalence = verify::DiffOptions::default();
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
                let mut take = || {
                    args.next()
                        .ok_or_else(|| format!("missing argument after {arg}"))
                };
                let inputs = if let Some(i) = side {
                    sections[i].as_mut().unwrap()
                } else {
                    &mut common
                };
                if !behavior.option(&arg, &mut take)?
                    && !synthesis.option(&arg, &mut take)?
                    && !physical.option(&arg, &mut take)?
                    && !equivalence.option(&arg, &mut take)?
                    && !inputs.option(&arg, take)?
                {
                    return Err(format!("unexpected argument {arg}\n{HELP}"));
                }
            }
        }
    }
    let [before, after] = sections;
    let before = before.unwrap_or_else(|| common.clone());
    let after = after.unwrap_or(common);
    behavior.bind([&before, &after])?;
    synthesis.bind([&before, &after]);
    let (a, left) = elaborate(old, before).map_err(|e| format!("old: {e}"))?;
    let (b, right) = elaborate(new, after).map_err(|e| format!("new: {e}"))?;
    let mut report = structural(&a, &b, left, right);
    behavior.compare(&a, &b, &mut report)?;
    synthesis.compare(&a, &b, &mut report)?;
    equivalence.compare(&a, &b, &mut report)?;
    physical.compare(&a, &b, &mut report)?;
    for (name, build) in [("old", a), ("new", b)] {
        for notice in build.notices() {
            eprintln!("{name}: {notice}");
        }
    }
    deliver(report, machine)
}

/// Compare immutable in-memory builds (editor buffers or an offline bundle).
pub(crate) fn compare(a: &Build, b: &Build) -> Result<Value, String> {
    let analyze = |build: &Build| {
        paths::analyze(build).map_err(|e| {
            format!(
                "{}:{}:{}: {}: {}",
                e.source.as_deref().unwrap_or(&build.root().design.source),
                e.at.line,
                e.at.column,
                e.code,
                e.message
            )
        })
    };
    Ok(structural(a, b, analyze(a)?, analyze(b)?))
}

fn structural(a: &Build, b: &Build, left: Value, right: Value) -> Value {
    let changes = objects::compare(a, b, &left, &right);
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
    json!({"format":"xdl-diff-v1","changed":changed,
                        "old":left,"new":right,"changes":changes,"warnings":warnings})
}

fn deliver(report: Value, machine: bool) -> Result<ExitCode, String> {
    let code = resources::status(&report);
    let code = if code == ExitCode::SUCCESS {
        physical::status(&report)
    } else {
        code
    };
    let result = if machine {
        report
    } else {
        let mut out = render(&report);
        if let Some(behavior) = report.get("behavior") {
            behavior::render(&mut out, behavior);
        }
        out.push_str(&resources::render(&report));
        if let Some(check) = report.get("equivalence") {
            writeln!(out, "Equivalence: {check}").unwrap();
        }
        if let Some(mapped) = report.get("physical") {
            out.push_str(&physical::render(mapped));
        }
        Value::String(out)
    };
    crate::deliver(result, None, std::iter::empty()).map(|_| code)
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

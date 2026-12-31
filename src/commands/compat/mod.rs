//! Machine-facing compatibility checks. Negotiation does not change the
//! session, manifest or lock formats, nor authorize an extension task.
mod migrate;
mod tasks;
use crate::commands::project;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;
use std::process::ExitCode;

const HELP: &str = "Usage: xumi compat describe
       xumi compat check REQUIREMENTS.toml [--project MANIFEST] [--events]
                        [--extension DIR]... [--extension-lock FILE] [--task PACKAGE:TASK]...
       xumi compat migrate OLD_ROOT NEW_ROOT RELATIVE_MANIFEST --out NEW_DIR [--events]
       xumi compat rollback INSTALL_DIR
List accepted format versions or select the highest mutual version per interface.
Check reads a TOML table of version lists, for example session = [1].
An explicit project requires its lock and replays the default and every named configuration.
An extension task is resolved on explicit roots but never executed.
Migrate installs matching tested trees in active/ and standby/ under a new directory.
On Linux, rollback verifies standby and atomically exchanges the directories.";

const FORMAT: &str = "xumi-compat-v1";
type Result<T> = std::result::Result<T, Value>;
type Versions = BTreeMap<String, BTreeSet<u32>>;

fn failure(code: &str, message: impl std::fmt::Display) -> Value {
    json!({"format":FORMAT,"status":"failed","code":code,"message":message.to_string()})
}

fn invalid(message: impl std::fmt::Display) -> Value {
    failure("E_REQUEST", message)
}

fn supported() -> Value {
    json!({
        "project":[1], "project_lock":[1], "matrix":[1], "session":[1], "diagnostic":[1],
        "extension":[1,2], "extension_lock":[1,2], "task":[2], "task_report":[1]
    })
}

fn describe() -> Value {
    json!({"format":FORMAT,"status":"available","supported":supported(),
        "diagnostic_fields":["code","message","primary","secondary","instance","params","event"],
        "engines":if cfg!(feature="llvm-orc") {vec!["interpreter","orc"]} else {vec!["interpreter"]}})
}

// A package version identifies library content, not the wire format.
// Mixed closures can use both manifest schemas under a single v2 lock.
fn record_extensions(used: &mut Versions, lock: &Value) {
    let version = if lock["format"] == "xumi-extensions-v2" {
        2
    } else {
        1
    };
    used.entry("extension_lock".into())
        .or_default()
        .insert(version);
    for package in lock["packages"].as_object().unwrap().values() {
        let schema = package["schema"].as_u64().unwrap_or(1);
        used.entry("extension".into())
            .or_default()
            .insert(schema as u32);
    }
}

fn negotiate(requirements: &Versions, used: &Versions) -> Result<Value> {
    let supported = supported();
    let mut selected = json!({});
    for (name, accepted) in requirements {
        let versions = supported[name]
            .as_array()
            .ok_or_else(|| invalid(format!("unknown interface {name}")))?;
        if accepted.is_empty() || accepted.contains(&0) {
            return Err(invalid(format!("{name}: expected positive versions")));
        }
        let common = versions
            .iter()
            .filter_map(|n| n.as_u64().map(|n| n as u32))
            .filter(|n| accepted.contains(n))
            .max();
        let actual = used.get(name);
        let chosen = actual.and_then(|set| set.last().copied()).or(common);
        if chosen.is_none() || actual.is_some_and(|set| !set.is_subset(accepted)) {
            let mut e = failure(
                "E_COMPAT",
                format!("{name}: no compatible contract for this request"),
            );
            e["interface"] = name.as_str().into();
            e["requested"] = json!(accepted);
            e["supported"] = json!(versions);
            e["observed"] = json!(actual);
            return Err(e);
        }
        selected[name] = json!(chosen);
    }
    Ok(selected)
}

fn project_error(text: String) -> Value {
    let mut e: Value = serde_json::from_str(&text).expect("native project diagnostic");
    e["format"] = FORMAT.into();
    e
}

struct Checked {
    base: Value,
    configs: BTreeMap<String, Value>,
}

impl Checked {
    fn reports(&self) -> impl Iterator<Item = &Value> {
        std::iter::once(&self.base).chain(self.configs.values())
    }

    fn inventory(&self) -> Value {
        let configs: BTreeMap<_, _> = self
            .configs
            .iter()
            .map(|(name, build)| (name, &build["inputs"]))
            .collect();
        json!({"default":self.base["inputs"],"configs":configs})
    }
}

fn locked(manifest: &Path, events: bool) -> Result<Checked> {
    let expected = project::inputs(manifest, true).map_err(project_error)?;
    let report = project::build(manifest, events).map_err(project_error)?;
    if expected["inputs"] != report["inputs"] || expected["lock"] != report["lock"] {
        return Err(failure(
            "E_CHANGED",
            format!("{} changed during build", manifest.display()),
        ));
    }
    let configs = project::locked_configurations(manifest, events).map_err(project_error)?;
    let all = Checked {
        base: report,
        configs,
    };
    // Do not combine a root and configurations built from different versions
    // of any shared file, even when that file is outside the dependency lock.
    let mut seen = BTreeMap::new();
    for build in all.reports() {
        for unit in build["inputs"].as_object().unwrap().values() {
            for (file, digest) in unit["sha256"].as_object().unwrap() {
                if seen.insert(file, digest).is_some_and(|old| old != digest) {
                    return Err(failure(
                        "E_CHANGED",
                        format!("{file} changed between configurations"),
                    ));
                }
            }
        }
    }
    Ok(all)
}

fn check(mut args: impl Iterator<Item = String>) -> Result<Value> {
    let raw = args.next().ok_or_else(|| invalid(HELP))?;
    let mut manifest = None;
    let mut events = false;
    let mut dirs = vec![];
    let mut lock = None;
    let mut tasks = vec![];
    while let Some(flag) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| invalid(format!("missing value for {flag}")))
        };
        match flag.as_str() {
            "--project" if manifest.is_none() => manifest = Some(take()?),
            "--events" if !events => events = true,
            "--extension" => dirs.push(take()?),
            "--extension-lock" if lock.is_none() => lock = Some(take()?),
            "--task" => tasks.push(take()?),
            _ => return Err(invalid(format!("unexpected argument {flag}"))),
        }
    }
    if events && manifest.is_none() || dirs.is_empty() && (lock.is_some() || !tasks.is_empty()) {
        return Err(invalid(HELP));
    }
    let text = fs::read_to_string(&raw).map_err(|e| failure("E_INPUT", format!("{raw}: {e}")))?;
    let requirements: Versions = toml::from_str(&text).map_err(invalid)?;
    if requirements.is_empty() {
        return Err(invalid("expected at least one interface"));
    }
    let mut used = Versions::new();
    negotiate(&requirements, &used)?;
    let mut result = json!({"format":FORMAT,"status":"compatible"});
    if let Some(path) = manifest {
        let checked = locked(Path::new(&path), events)?;
        let build = &checked.base;
        let root = &build["units"][build["unit"].as_str().unwrap()];
        used.insert("project".into(), BTreeSet::from([1]));
        used.insert("project_lock".into(), BTreeSet::from([1]));
        result["project"] = json!({"module":root["top"],"traces":root["traces"]});
        if !checked.configs.is_empty() {
            used.insert("matrix".into(), BTreeSet::from([1]));
            result["project"]["configs"] = json!(checked.configs.keys().collect::<Vec<_>>());
        }
        if let Some(lock) = build.get("extensions") {
            record_extensions(&mut used, lock);
        }
    }
    if let Some(registry) = crate::extensions::load(&dirs, &mut BTreeMap::new())
        .map_err(|e| failure("E_EXTENSION", e))?
    {
        if let Some(path) = &lock {
            registry
                .check_lock(path)
                .map_err(|e| failure("E_LOCK", e))?;
        }
        result["extension_lock_checked"] = lock.is_some().into();
        record_extensions(&mut used, &registry.lock);
        let mut resolved = BTreeSet::new();
        for name in tasks {
            let task = registry.task(&name).map_err(|e| {
                let code = if e.starts_with("E_LEGACY:") {
                    "E_LEGACY"
                } else {
                    "E_TASK"
                };
                failure(code, e)
            })?;
            result["task_interfaces"][&task.name] = tasks::interface(task.task)?;
            used.insert("task".into(), BTreeSet::from([2]));
            if !resolved.insert(task.name) {
                return Err(invalid(format!("duplicate task {name}")));
            }
        }
        result["resolved_tasks"] = json!(resolved);
    }
    result["selected"] = negotiate(&requirements, &used)?;
    result["observed"] = json!(used);
    Ok(result)
}

pub(super) fn run(mut args: impl Iterator<Item = String>) -> std::result::Result<ExitCode, String> {
    let result = match args.next().as_deref() {
        Some("--help" | "-h") => {
            println!("{HELP}");
            return Ok(ExitCode::SUCCESS);
        }
        Some("describe") if args.next().is_none() => Ok(describe()),
        Some("check") => check(args),
        Some("migrate") => migrate::migrate(args),
        #[cfg(target_os = "linux")]
        Some("rollback") => match (args.next(), args.next()) {
            (Some(out), None) => migrate::rollback(Path::new(&out)),
            _ => Err(invalid(HELP)),
        },
        #[cfg(not(target_os = "linux"))]
        Some("rollback") => Err(failure(
            "E_TARGET",
            "rollback requires Linux atomic directory exchange",
        )),
        _ => Err(invalid(HELP)),
    };
    match result {
        Ok(report) => {
            println!("{report}");
            Ok(ExitCode::SUCCESS)
        }
        Err(error) => {
            eprintln!("{error}");
            Ok(ExitCode::FAILURE)
        }
    }
}

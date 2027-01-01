//! Transactional previews: pin one source inventory, validate an entire edit,
//! and return overlays rather than ever replacing files one at a time.
use super::nav::{self, Action};
use super::text::Document;
use super::workspace::{disk, Disk, Documents, Group, Workspace};
use super::{text, uri, LIMIT};
use crate::commands::{digest, wiring};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;
use std::process::ExitCode;
use xumi::project::{Build, Project};

type Texts = BTreeMap<String, String>;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    baseline: String,
    #[serde(default)]
    edits: Vec<Action>,
    wiring: Option<Value>,
    restore: Option<Restore>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Restore {
    target: String,
    overlays: Texts,
}

pub(super) fn diagnostic(e: xumi::Error) -> String {
    let instance = e
        .context
        .as_ref()
        .and_then(|c| c.instance.as_deref())
        .filter(|name| !e.message.contains(*name));
    format!(
        "{}:{}:{}-{}: {}: {}{}",
        e.source.as_deref().unwrap_or("edit"),
        e.at.line,
        e.at.column,
        e.at.end_column,
        e.code,
        e.message,
        instance.map_or(String::new(), |i| format!(" at {i}"))
    )
}

pub(super) fn version(group: &Group, tracked: &Disk) -> String {
    // Bind the checkout, the selected logical names, even absent alternative
    // candidates, and the *effective* source texts (including open buffers).
    let hashes: BTreeMap<_, _> = tracked
        .iter()
        .map(|(path, bytes)| {
            let text = if group.members.contains(path) {
                Some(group.text(path).as_bytes())
            } else {
                bytes.as_deref()
            };
            (path, text.map(digest))
        })
        .collect();
    // Identical file inventories may select different parameters or tests.
    // Retain the original encoding for unconfigured roots and loose files.
    let snapshot = (&group.root, &group.bindings, hashes);
    match &group.config {
        Some(name) => digest(serde_json::to_vec(&(name, snapshot)).unwrap()),
        None => digest(serde_json::to_vec(&snapshot).unwrap()),
    }
}

fn check(workspace: &Workspace, group: &Group, project: &mut Project) -> Result<Build, String> {
    workspace
        .check(group, project)
        .map_err(diagnostic)?
        .ok_or_else(|| "expected a design".into())
}

fn validate_wiring(
    workspace: &Workspace,
    group: &Group,
    spec: Option<Value>,
    required: &BTreeSet<String>,
) -> Result<Value, String> {
    let Some(spec) = spec else {
        return if required.is_empty() {
            Ok(json!({"status":"not_requested"}))
        } else {
            Err("E_WIRING: supply wiring checks for new or changed input bindings".into())
        };
    };
    let audited = check(workspace, group, &mut Project::for_wiring())?;
    let (result, covered) =
        wiring::review(audited, spec, "wiring").map_err(|e| format!("E_WIRING: {e}"))?;
    if let Some(path) = required.difference(&covered).next() {
        return Err(format!("E_WIRING: missing rule for {path}"));
    }
    Ok(result)
}

pub(super) struct Preview {
    pub overlays: Texts,
    pub report: Value,
}

pub(super) fn preview(
    workspace: &Workspace,
    docs: &Documents,
    original: &Group,
    build: &Build,
    tracked: &Disk,
    plan: Value,
) -> Result<Preview, String> {
    let plan: Plan = serde_json::from_value(plan).map_err(|e| format!("E_EDIT: {e}"))?;
    let baseline = version(original, tracked);
    if plan.baseline != baseline {
        return Err("E_STALE: source snapshot changed; refresh before editing".into());
    }
    let (draft, target) = match plan.restore {
        Some(restore) if plan.edits.is_empty() && plan.wiring.is_none() => {
            let mut draft = nav::Draft::default();
            draft.overlays = restore.overlays;
            (draft, Some(restore.target))
        }
        None if !plan.edits.is_empty() => (nav::plan(&original.sources, build, &plan.edits)?, None),
        _ => return Err("E_EDIT: supply edits or one inverse preview".into()),
    };
    let overlays = &draft.overlays;
    if overlays.is_empty() {
        return Err("E_EDIT: no source changes".into());
    }
    let files: Vec<_> = overlays.keys().cloned().collect();
    workspace.edit_allowed(original, docs, &files)?;
    let mut before = Texts::new();
    let mut buffers = docs.clone();
    for (file, source) in overlays {
        text::check_endings(source)?;
        before.insert(file.clone(), original.text(file).into());
        buffers.insert(
            file.clone(),
            Document {
                version: 0,
                uri: uri(file),
                text: source.clone(),
            },
        );
    }
    let candidate = workspace
        .groups(&buffers)
        .remove(&original.root)
        .ok_or("edit changed project root")?;
    if original.members != candidate.members
        || original.bindings != candidate.bindings
        || workspace.tracked(&candidate) != workspace.tracked(original)
        || original.members.iter().any(|path| {
            let expected = overlays
                .get(path)
                .map_or_else(|| original.text(path), String::as_str);
            candidate.text(path) != expected
        })
    {
        return Err("E_STALE: source inventory or underlying inputs changed".into());
    }
    let snapshot = version(&candidate, tracked);
    if target.is_some_and(|v| v != snapshot) {
        return Err("E_STALE: undo does not restore the pinned snapshot".into());
    }
    let after = check(workspace, &candidate, &mut Project::default())?;
    draft.verify(&candidate.sources, &after, &plan.edits)?;
    let wiring = validate_wiring(workspace, &candidate, plan.wiring, &draft.required)?;
    let diff = crate::diff::compare(build, &after)?;
    let report = json!({
        "format":"xumi-edit-v1", "baseline":baseline, "snapshot":snapshot,
        "undo":{"baseline":snapshot, "restore":{"target":baseline,"overlays":before}},
        "diff":diff, "wiring":wiring,"notices":after.notices()
    });
    if report["undo"].to_string().len() > LIMIT {
        return Err("E_LIMIT: inverse exceeds editor limit".into());
    }
    Ok(Preview {
        overlays: draft.overlays,
        report,
    })
}

fn read(path: &str) -> Result<Value, String> {
    let mut data = String::new();
    let input: Box<dyn Read> = if path == "-" {
        Box::new(std::io::stdin())
    } else {
        Box::new(std::fs::File::open(path).map_err(|e| format!("{path}: {e}"))?)
    };
    input
        .take(LIMIT as u64 + 1)
        .read_to_string(&mut data)
        .map_err(|e| e.to_string())?;
    if data.len() > LIMIT {
        return Err("E_LIMIT: edit request exceeds 16 MiB".into());
    }
    xumi::strict_json(&data).map_err(|e| format!("E_EDIT: {e}"))
}

pub(super) fn run(workspace: Workspace, file: Option<&str>) -> Result<ExitCode, String> {
    let group = workspace.project_group()?;
    let tracked = disk(workspace.tracked(&group))?;
    if !workspace.unchanged()
        || group
            .members
            .iter()
            .any(|p| tracked[p].as_deref() != Some(group.text(p).as_bytes()))
    {
        return Err("E_STALE: inputs changed while loading the workspace".into());
    }
    let docs = Documents::new();
    workspace.edit_allowed(&group, &docs, &[])?;
    let build = check(&workspace, &group, &mut Project::default())?;
    let report = match file {
        None => {
            json!({"format":"xumi-edit-v1","snapshot":version(&group, &tracked),"root":group.root,"notices":build.notices()})
        }
        Some(file) => {
            let mut result = preview(&workspace, &docs, &group, &build, &tracked, read(file)?)?;
            result.report["overlays"] = json!(result.overlays);
            result.report
        }
    };
    if disk(tracked.keys().cloned())? != tracked {
        return Err("E_STALE: inputs changed during preview".into());
    }
    println!("{report}");
    Ok(ExitCode::SUCCESS)
}

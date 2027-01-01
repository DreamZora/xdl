//! Replay the complete set of checked observations, and optionally a source
//! draft, against one immutable set of expectations.
mod differences;
mod lookup;
mod review;
pub(crate) mod session;
mod workspace;

use super::trace::{Graph, Options};
use crate::session::v1::{self, digest};
use crate::{read_source, source_key, DesignArgs};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::ExitCode;
use xumi::project::Project;

const FORMAT: &str = "xumi-assist-v1";
const COMPACT_LIMIT: usize = 64;
const HELP: &str =
    "Usage: xumi assist TOP.xum|xumi.toml [--lib FILE] [--library KEY=FILE] [--library-root DIR]
       [-P NAME=VALUE] [--image NAME=FILE] [--timing FILE]
       [--sim FILE | --events FILE] [--replace SOURCE=DRAFT]... [--baseline REPORT]
       [--capture NEW_BUNDLE] [--path SIGNAL [--bit N] [--sample N | --event N]
       [--phase before|after]] [--history 0..32] [--limit 1..4096] [--witnesses 1..32]
       xumi assist TOP.xum|xumi.toml [design options] --review PLAN.json [--path SIGNAL]
       [--compact [--history 0..32]] [--limit N] [--baseline BASE.json [--replace SOURCE=DRAFT ... [--full]]]
       xumi assist TOP.xum|xumi.toml [design options] --context [--config NAME]
       [--example TOPIC] [--path SIGNAL] [--limit N] [--review PLAN.json [review options]]
Review a bounded source context, then select replay tests by affected outputs.
--context reports actual specializations, call sites, source text and a checked example.
Use --config to select one workspace configuration and --example to pick an explain topic.
With --review, context follows the current draft and includes the plan's checks.
--compact shows numbered lines, the first mismatch and static sources (default limit 64).
Query the original until its first failure or show selected draft failures. Raise --limit
or --history with the same --baseline to expand; omit --compact for full JSON.
Save the context report as BASE.json before previewing replacements.
Plans specify tests [{name, sim|events, outputs?}], optional wiring and logical limits.
An optional intent checks fix or feature witnesses, or compares a refactor to its base.
It can require sampled triggers and retain detectors from an xumi mutants report.
--full checks all tests. No draft is installed, even when all checks pass.
Workspace design options come from the manifest. Dependencies require a matching lock.
Supply a signal path or a checked JSONL stimulus. Reports are JSON; paths and captures
refer to the original design. --replace replays the same inputs without writing sources.
Exit: 0 query or all expectations met, 1 remaining differences, 2 invalid request.";

fn error(code: &str, message: impl std::fmt::Display) -> Value {
    json!({"code":code, "message":message.to_string()})
}

fn invalid(message: impl std::fmt::Display) -> Value {
    error("E_ASSIST", message)
}

fn stale(message: &str) -> Value {
    error("E_STALE", message)
}

fn io_error(e: std::io::Error) -> Value {
    error("E_IO", e)
}

enum Draft {
    File(String),
    Text(String),
}

enum Previous {
    File(String),
    Snapshot(String),
}

struct Config {
    request: Value,
    events: bool,
    path: Option<String>,
    sample: usize,
    phase: String,
    bit: Option<usize>,
    history: usize,
    limit: usize,
    witnesses: usize,
    changes: Vec<(String, Draft)>,
    capture: Option<String>,
    baseline: Option<Previous>,
    review: Option<String>,
    full: bool,
    compact: bool,
    context: bool,
    example: Option<String>,
    config: Option<String>,
}

impl Config {
    fn new() -> Self {
        Self {
            request: Value::Null,
            events: false,
            path: None,
            sample: 1,
            phase: "after".into(),
            bit: None,
            history: 1,
            limit: 192,
            witnesses: 12,
            changes: Vec::new(),
            capture: None,
            baseline: None,
            review: None,
            full: false,
            compact: false,
            context: false,
            example: None,
            config: None,
        }
    }

    fn parse(top: String, mut args: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut design = DesignArgs::default();
        let mut cfg = Self::new();
        let mut seen = BTreeSet::new();
        let mut stimulus = None;
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| format!("missing value after {arg}"))
            };
            if !matches!(arg.as_str(), "--extension" | "--extension-lock")
                && design.option(&arg, &mut take)?
            {
                if top.ends_with(".toml") {
                    return Err("use the workspace's own design options".into());
                }
                continue;
            }
            let key = match arg.as_str() {
                "--sample" | "--event" => "sample",
                "--sim" | "--events" => "stimulus",
                s => s,
            };
            if key != "--replace" && !seen.insert(key.to_owned()) {
                return Err(format!("duplicate or conflicting option {arg}"));
            }
            let mut number = || {
                take()?
                    .parse::<usize>()
                    .map_err(|_| format!("expected an integer after {arg}"))
            };
            match arg.as_str() {
                "--sim" | "--events" => {
                    cfg.events = arg == "--events";
                    stimulus = Some(take()?);
                }
                "--baseline" => cfg.baseline = Some(Previous::File(take()?)),
                "--review" => cfg.review = Some(take()?),
                "--full" => cfg.full = true,
                "--compact" => cfg.compact = true,
                "--context" => cfg.context = true,
                "--example" => cfg.example = Some(take()?),
                "--config" => cfg.config = Some(take()?),
                "--capture" => cfg.capture = Some(take()?),
                "--replace" => {
                    let item = take()?;
                    let (source, draft) = item
                        .split_once('=')
                        .filter(|(s, d)| !s.is_empty() && !d.is_empty())
                        .ok_or("expected SOURCE=DRAFT after --replace")?;
                    cfg.changes.push((source.into(), Draft::File(draft.into())));
                }
                "--path" => cfg.path = Some(take()?),
                "--sample" | "--event" => cfg.sample = number()?,
                "--phase" => cfg.phase = take()?,
                "--bit" => cfg.bit = Some(number()?),
                "--limit" => cfg.limit = number()?,
                "--history" => cfg.history = number()?,
                "--witnesses" => cfg.witnesses = number()?,
                _ => return Err(format!("unknown option {arg}")),
            }
        }
        if cfg.sample == 0
            || !matches!(cfg.phase.as_str(), "before" | "after")
            || cfg.history > 32
            || !(1..=4096).contains(&cfg.limit)
            || !(1..=32).contains(&cfg.witnesses)
        {
            return Err("expected a positive sample, before/after phase, history 0..32, limit 1..4096 and witnesses 1..32".into());
        }
        if cfg.path.is_none()
            && ["sample", "--phase", "--bit"]
                .iter()
                .any(|k| seen.contains(*k))
        {
            return Err("sample, phase and bit require --path".into());
        }
        if cfg.compact && cfg.review.is_none() {
            return Err("--compact requires --review".into());
        }
        if cfg.config.is_some() && !top.ends_with(".toml") {
            return Err("--config requires a workspace".into());
        }
        if !cfg.context && (cfg.example.is_some() || cfg.config.is_some()) {
            return Err("--example and --config require --context".into());
        }
        cfg.compact |= cfg.context;
        if cfg.compact && !seen.contains("--limit") {
            cfg.limit = COMPACT_LIMIT;
        }
        if cfg.review.is_some() || cfg.context {
            if cfg.review.is_none()
                && (!cfg.changes.is_empty() || cfg.full || seen.contains("--history"))
            {
                return Err("drafts, --full and --history require a review plan".into());
            }
            if [
                "stimulus",
                "sample",
                "--phase",
                "--bit",
                "--witnesses",
                "--capture",
            ]
            .iter()
            .any(|key| seen.contains(*key))
                || (!cfg.compact && seen.contains("--history"))
            {
                return Err(
                    "use --path, --limit or --compact [--history N] with --review; put replay inputs in the plan".into(),
                );
            }
            if cfg.full && cfg.changes.is_empty() {
                return Err("use --full with at least one replacement".into());
            }
            if !cfg.changes.is_empty() && cfg.baseline.is_none() {
                return Err("save the --review report first and supply it with --baseline".into());
            }
        } else if cfg.full {
            return Err("--full requires --review".into());
        } else if stimulus.is_none()
            && (cfg.path.is_none() || !cfg.changes.is_empty() || cfg.capture.is_some())
        {
            return Err(
                "supply --path or a checked stimulus; replacements and capture require a stimulus"
                    .into(),
            );
        }
        cfg.design(top, design);
        if let Some(file) = stimulus {
            cfg.request[if cfg.events { "events" } else { "sim" }] = Value::String(file);
        }
        Ok(cfg)
    }

    fn design(&mut self, top: String, design: DesignArgs) {
        self.request = json!({"version":1,"top":top, "libs":design.libs, "libraries":design.libraries,
            "library_roots":design.library_roots, "images":design.images,"timing":design.timing,"params":design.params,"emit":["ir"]});
    }

    fn query(&self) -> Options<'_> {
        Options {
            history: self.history,
            limit: self.limit,
            ..Default::default()
        }
    }
}

#[derive(Deserialize)]
struct Baseline {
    format: String,
    snapshot: String,
}

// xumi may be the only executable in a mount namespace without /proc.
fn compiler_identity() -> Result<String, Value> {
    let executable = std::env::current_exe()
        .or_else(|e| {
            std::env::args_os()
                .next()
                .map(PathBuf::from)
                .filter(|p| p.is_absolute())
                .ok_or(e)
        })
        .map_err(io_error)?;
    super::project::file_digest(&executable).map_err(io_error)
}

fn file_hashes(sources: &Value) -> BTreeMap<String, String> {
    sources["files"]
        .as_array()
        .unwrap()
        .iter()
        .map(|f| {
            (
                f["path"].as_str().unwrap().to_owned(),
                f["sha256"].as_str().unwrap().to_owned(),
            )
        })
        .collect()
}

fn overlays(cfg: &Config, planned: &mut BTreeMap<String, String>) -> Result<(Value, Value), Value> {
    let mut originals = BTreeMap::new();
    for file in planned.keys() {
        originals.insert(fs::canonicalize(file).map_err(io_error)?, file.clone());
    }
    let mut replacements = BTreeMap::new();
    let mut changes = BTreeMap::new();
    for (source, draft) in &cfg.changes {
        let canonical = fs::canonicalize(source).map_err(io_error)?;
        let original = originals.remove(&canonical).ok_or_else(|| {
            invalid(format!(
                "{source}: each replacement must select a different project source"
            ))
        })?;
        let path = source_key(&std::path::absolute(&original).map_err(io_error)?);
        let text = match draft {
            Draft::File(path) => read_source(path).map_err(invalid)?,
            Draft::Text(data) => data.clone(),
        };
        let hash = digest(&text);
        planned.insert(original, hash.clone());
        changes.insert(path.clone(), hash);
        replacements.insert(path, text);
    }
    Ok((json!(replacements), json!(changes)))
}

fn capture(path: &str, bundle: &Value) -> Result<(), Value> {
    let bytes = bundle.to_string();
    v1::reproduce(bytes.as_bytes(), false).map_err(|mut e| e["diagnostic"].take())?;
    let mut opts = fs::OpenOptions::new();
    opts.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let mut file = opts
        .open(path)
        .map_err(|e| error("E_IO", format!("{path}: {e}")))?;
    if let Err(e) = writeln!(file, "{bytes}") {
        drop(file);
        let _ = fs::remove_file(path);
        return Err(io_error(e));
    }
    Ok(())
}

fn assess(mut cfg: Config, session: Option<&mut session::Session>) -> Result<Value, Value> {
    let workspace =
        workspace::Workspace::resolve(&mut cfg.request, cfg.context, cfg.config.as_deref())?;
    let mut local = session::Session::default();
    let resident = session.is_some();
    let session = session.unwrap_or(&mut local);
    let review = cfg
        .review
        .as_deref()
        .map(|file| review::Plan::load(file, &session.stimuli))
        .transpose()?;
    let mut project = session.base.clone();
    let known_compiler = session.compiler.is_some();
    let mut report = json!({"format":FORMAT,"compiler":session.identity()?});
    let mut request = cfg.request.clone();
    request["capture"] = json!(cfg.capture.is_some());
    let mut dependencies = json!({});
    let mut manifest = Value::Null;
    let original = v1::inspect(
        &mut project,
        &request,
        false,
        |sources, images, timing, text| {
            let mut inputs = json!({});
            for (name, data) in images {
                let item = json!({"path":cfg.request["images"][name],"sha256":digest(data)});
                report["images"][name] = item.clone();
                inputs["images"][name] = item;
            }
            for (file, data) in timing {
                inputs["timing"][file] = json!(digest(data));
            }
            if let Some(text) = text {
                report["stimulus"] = json!(digest(text));
                inputs["stimulus"] = report["stimulus"].clone();
            }
            let mut context = json!({"request":cfg.request,"sources":sources,"inputs":inputs,
            "compiler":report["compiler"],"cwd":std::env::current_dir().map_err(io_error)?});
            if let Some(plan) = &review {
                context["review"] = plan.identity.clone();
            }
            if let Some(ws) = &workspace {
                ws.verify_inputs(sources, &inputs["images"], &inputs["timing"])?;
                context["workspace"] = ws.identity.clone();
                if !ws.images.as_object().unwrap().is_empty() {
                    report["images"] = ws.images.clone();
                }
            }
            report["snapshot"] = json!(digest(context.to_string()));
            if let Some(previous) = &cfg.baseline {
                let matches = match previous {
                    Previous::File(path) => {
                        let previous: Baseline =
                            serde_json::from_str(&read_source(path).map_err(invalid)?)
                                .map_err(invalid)?;
                        previous.format == FORMAT && previous.snapshot == report["snapshot"]
                    }
                    Previous::Snapshot(token) => token == &report["snapshot"],
                };
                if !matches {
                    let mut err = stale("previous report has different build or replay inputs");
                    if let Previous::Snapshot(token) = previous {
                        if session.snapshot.as_ref() == Some(token) {
                            err["changed"] = json!(session.changed(&context));
                        }
                    }
                    return Err(err);
                }
            }
            if text.is_some_and(|t| !(1..=100_000).contains(&t.lines().count())) {
                return Err(invalid("expected 1..100000 samples or events"));
            }
            dependencies = inputs;
            if resident {
                manifest = context;
            }
            Ok(())
        },
    )?;
    if let Some(ws) = &workspace {
        ws.check(&original.ir)?;
        if cfg.context {
            report["project"] = ws.selection.clone();
        }
    }
    let check_wiring = review.as_ref().is_some_and(|p| p.wiring.is_some());
    let mut draft = |project: &mut Project, sources: &Value| {
        let mut planned = file_hashes(sources);
        let (replacements, changes) = overlays(&cfg, &mut planned)?;
        request["overlays"] = replacements;
        request["capture"] = json!(false);
        let candidate = v1::inspect(
            project,
            &request,
            check_wiring,
            |sources, images, timing, text| {
                if file_hashes(sources) != planned
                    || json!(text.map(digest)) != dependencies["stimulus"]
                    || images
                        .iter()
                        .any(|(name, data)| dependencies["images"][name]["sha256"] != digest(data))
                    || timing
                        .iter()
                        .any(|(path, data)| dependencies["timing"][path] != digest(data))
                {
                    return Err(stale(
                        "replacement changed the source inventory or replay inputs",
                    ));
                }
                Ok(())
            },
        )?;
        if let Some(ws) = &workspace {
            ws.check(&candidate.ir)?;
        }
        Ok::<_, Value>((candidate, changes))
    };
    if let Some(plan) = review {
        let snapshot = report["snapshot"].as_str().unwrap();
        let hit = session.snapshot.as_deref() == Some(snapshot);
        // A failed compile, stale source, wiring error or exceeded budget
        // must never replace the last accepted preview or its base.
        let previous = session.preview.as_ref().filter(|_| hit);
        let mut preview = None;
        let candidate = if cfg.changes.is_empty() {
            None
        } else {
            let fork = preview.insert(previous.unwrap_or(&project).clone());
            Some(draft(fork, &original.sources)?)
        };
        let result = plan.compare(&cfg, &original, candidate, &mut report)?;
        if resident {
            let reason = match &session.snapshot {
                None => "first",
                Some(_) if hit => "same_snapshot",
                Some(_) => "inputs_changed",
            };
            let source = if preview.is_none() {
                "none"
            } else if previous.is_some() {
                "previous_preview"
            } else {
                "baseline"
            };
            report["reuse"] = json!({
                "compiler":known_compiler, "reason":reason, "draft_from":source,
                "inputs":plan.reuse(), "base":{
                    "rebuilt":original.build.rebuilt, "reused":original.build.reused,
                }
            });
            if !hit && session.snapshot.is_some() {
                report["reuse"]["changed"] = json!(session.changed(&manifest));
            }
            if result["status"] != "rejected" {
                session.inputs = manifest;
                session.snapshot = Some(report["snapshot"].as_str().unwrap().into());
                session.stimuli = plan.stimuli;
                session.base = project;
                session.preview = preview;
            }
        }
        report["review"] = result;
        return Ok(report);
    }
    if cfg.context {
        report["context"] = review::brief::standalone(&cfg, &original)?;
        return Ok(report);
    }
    report["sources"] = original.sources.clone();
    let graph = Graph::new(
        &original.ir,
        None,
        cfg.events.then_some(original.rows.as_slice()),
    )
    .map_err(invalid)?;
    if let Some(path) = &cfg.path {
        report["query"] = lookup::signal(&cfg, &original, &graph, path).map_err(invalid)?;
    }
    if original.rows.is_empty() {
        return Ok(report);
    }
    let old = differences::summarize(&cfg, &original, &graph, &mut report["simulation"])?;
    if !original.diagnostic.is_null() {
        report["diagnostic"] = original.diagnostic;
    }
    if !cfg.changes.is_empty() {
        // Only the difference keys and values need to outlive the first replay.
        drop((
            graph,
            original.ir,
            original.rows,
            original.trace,
            original.build,
        ));
        let (candidate, changes) = draft(&mut project, &original.sources)?;
        let graph = Graph::new(
            &candidate.ir,
            None,
            cfg.events.then_some(candidate.rows.as_slice()),
        )
        .map_err(invalid)?;
        let mut summary = json!({"overlays":changes});
        let new = differences::summarize(&cfg, &candidate, &graph, &mut summary)?;
        differences::compare(&old, &new, &report["simulation"]["witnesses"], &mut summary);
        report["candidate"] = summary;
    }
    if let Some(path) = &cfg.capture {
        if let Some(bundle) = &original.bundle {
            capture(path, bundle)?;
        }
        report["reproduced"] = json!(original.bundle.is_some());
    }
    Ok(report)
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let top = args.next();
    if matches!(top.as_deref(), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let parsed = top
        .ok_or_else(|| "expected a top file".to_owned())
        .and_then(|top| Config::parse(top, args));
    let (report, status) = match parsed.map_err(invalid).and_then(|cfg| assess(cfg, None)) {
        Ok(report) => {
            let checked = report.get("candidate").unwrap_or(&report["simulation"]);
            let failed = checked["differences"].as_u64().is_some_and(|n| n > 0)
                || report["review"]["status"] == "rejected";
            (report, ExitCode::from(u8::from(failed)))
        }
        Err(e) => (json!({"format":FORMAT,"diagnostic":e}), ExitCode::from(2)),
    };
    println!("{report}");
    Ok(status)
}

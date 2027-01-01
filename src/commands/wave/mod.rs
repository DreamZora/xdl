//! Optional source-level waveform delivery on the native simulation plan.
//! Check the entire immutable stimulus first. Only requested observations are
//! replayed, and a successful failure-only request never opens a destination.
mod locate;
mod select;
mod vcd;

use super::{digest, project};
use crate::{read_source, vectors, DesignArgs, Files};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use xumi::project::Build;
use xumi::sim::SignalObserver;

const HELP: &str = "Usage: xumi wave SOURCE.xum [design options] | MANIFEST.toml [--config NAME]
       (--sim FILE | --events FILE) [--probe TOP.PATH]... --out FILE.vcd
       [--from FIRST] [--to LAST] [--on-failure [--history N]] [--check]
       xumi wave locate --help
Probes can name a field, array element and inclusive bit slice: top.u.q[1].data[7:4].
Default: top ports, excluding implicit clocks. Row numbers start at 1.
Logical ticks 2*(row-1) and 2*(row-1)+1 are before and after, not nanoseconds.
Only --events supplies actual clock levels. Capture uses the native interpreter.
--on-failure records the first mismatch and up to N preceding rows (default 1).
Both the VCD and FILE.vcd.json must be new; --check compares an existing pair.
Exit 1 on mismatch even if the trace was successfully recorded or verified.";

// A selected manifest owns the lock, overlays and effective dependency closure.
// Never reinterpret resolved library names as new CLI source declarations.
fn snapshot(
    source: String,
    config: Option<&str>,
    design: DesignArgs,
) -> Result<(Files, Build, Value), String> {
    if !source.ends_with(".toml") {
        if config.is_some() {
            return Err("--config requires a project manifest".into());
        }
        let (files, build) = design.snapshot(source)?;
        return Ok((files, build, Value::Null));
    }
    if !design.params.is_empty()
        || !design.libs.is_empty()
        || !design.libraries.is_empty()
        || !design.timing.is_empty()
        || !design.images.is_empty()
        || !design.library_roots.is_empty()
        || design.lock_file.is_some()
    {
        return Err("design options come from the selected manifest".into());
    }
    let dirs: Vec<_> = design.package_dirs.into_iter().map(PathBuf::from).collect();
    project::snapshot(Path::new(&source), config, &dirs, false, None)
}

#[derive(Default)]
struct Request {
    design: DesignArgs,
    config: Option<String>,
    input: Option<String>,
    events: bool,
    probes: Vec<String>,
    from: Option<usize>,
    to: Option<usize>,
    history: Option<usize>,
    failure: bool,
    check: bool,
    out: Option<String>,
}

impl Request {
    fn parse(mut args: impl Iterator<Item = String>) -> Result<Self, String> {
        let mut req = Self::default();
        while let Some(arg) = args.next() {
            let mut take = || {
                args.next()
                    .ok_or_else(|| format!("missing argument after {arg}"))
            };
            let number = |s: String| {
                s.parse::<usize>()
                    .map_err(|_| format!("expected a row number after {arg}"))
            };
            match arg.as_str() {
                "--config" if req.config.is_none() => req.config = Some(take()?),
                "--sim" | "--events" if req.input.is_none() => {
                    req.events = arg == "--events";
                    req.input = Some(take()?);
                }
                "--from" if req.from.is_none() => req.from = Some(number(take()?)?),
                "--to" if req.to.is_none() => req.to = Some(number(take()?)?),
                "--history" if req.history.is_none() => req.history = Some(number(take()?)?),
                "--on-failure" if !req.failure => req.failure = true,
                "--check" if !req.check => req.check = true,
                "--probe" => req.probes.push(take()?),
                "--out" if req.out.is_none() => req.out = Some(take()?),
                _ if req.design.option(&arg, take)? => (),
                _ => return Err(format!("unexpected argument {arg}\n{HELP}")),
            }
        }
        if matches!(req.input.as_deref(), None | Some("" | "-"))
            || matches!(req.out.as_deref(), None | Some("" | "-"))
            || req.from == Some(0)
            || req.to == Some(0)
            || req.from.zip(req.to).is_some_and(|(a, b)| a > b)
            || req.failure && (req.from.is_some() || req.to.is_some())
            || req.history.is_some() && !req.failure
        {
            return Err(HELP.into());
        }
        Ok(req)
    }

    fn run(mut self, source: String) -> Result<ExitCode, String> {
        let output = self.out.take().unwrap();
        let index = format!("{output}.json");
        let design = std::mem::take(&mut self.design);
        let (files, build, project) = if source.ends_with(".toml") {
            let snapshot = snapshot(source, self.config.as_deref(), design)?;
            if !self.check {
                let plan = &snapshot.2;
                for file in plan["absent"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str)
                    .chain(
                        plan["design"]["lockfile"]
                            .as_str()
                            .filter(|path| !Path::new(path).exists()),
                    )
                {
                    for dest in [&output, &index] {
                        crate::protect_candidate(file, dest)?;
                    }
                }
            }
            snapshot
        } else {
            if self.config.is_some() {
                return Err("--config requires a project manifest".into());
            }
            let (files, build) = design.snapshot_outputs(source, Some(&output), Some(&index))?;
            (files, build, Value::Null)
        };
        let input = self.input.take().unwrap();
        let text = read_source(&input)?;
        let observed = build.with_array_views();
        let plan = observed
            .simulation_plan()
            .map_err(|e| files.diagnostic(e))?;
        let probes = select::probes(&observed, plan.design(), self.events, self.probes)?;
        let ranges: Vec<_> = probes.iter().map(|p| (p.index, p.lsb, p.width)).collect();

        let mut receipt = json!({"format":"xumi-wave-v1","engine":"interpreter","top":build.top,
            "mode":if self.events{"events"}else{"sim"},"wave":null});
        let (end, stop_before, failed) = match vectors::checked(plan, self.events, &text) {
            Ok(counts) => {
                receipt["status"] = json!(if counts.checked == counts.count {
                    "passed"
                } else {
                    "observed"
                });
                receipt["rows"] = json!(counts.count);
                receipt["checked"] = json!(counts.checked);
                (counts.count, false, false)
            }
            Err(e) if e.code == "E_MISMATCH" => {
                let event = e
                    .context
                    .as_deref()
                    .and_then(|c| c.event.as_ref())
                    .expect("checked mismatch");
                let row = event["index"].as_u64().expect("one-based input") as usize;
                receipt["status"] = json!("failed");
                receipt["diagnostic"] = json!({"code":e.code,"message":e.message,"event":event,
                    "primary":{"file":build.root().design.source,"line":e.at.line,"column":e.at.column,"end_column":e.at.end_column}});
                (row, event["phase"] == "before", true)
            }
            Err(e) => return Err(files.diagnostic(e)),
        };
        for notice in build.notices() {
            eprintln!("{notice}");
        }
        if self.failure && !failed {
            if self.check {
                return Err("E_STALE: no expectation mismatch for this capture".into());
            }
            println!("{receipt}");
            return Ok(ExitCode::SUCCESS);
        }

        let first = if self.failure {
            end.saturating_sub(self.history.unwrap_or(1)).max(1)
        } else {
            self.from.unwrap_or(1)
        };
        let last = self.to.unwrap_or(end).min(end);
        if first > last || !failed && self.to.is_some_and(|n| n > end) {
            return Err(format!("E_WINDOW: expected a window inside rows 1..{end}"));
        }
        let window = vcd::Window {
            events: self.events,
            first,
            last,
            stop_before: stop_before && last == end,
        };
        let mut observer = plan
            .signal_observer(self.events, &ranges)
            .map_err(|e| files.diagnostic(e))?;
        let mut metadata = json!({"format":"xumi-wave-index-v1","top":build.top,"config":self.config,"plan":project["identity"],
            "engine":"interpreter","mode":receipt["mode"], "signals":probes,
            "axis":{"unit":"logical","before":"2*(row-1)","after":"2*(row-1)+1",
                "before_from":if self.events{Some(1)}else if plan.design().domains.is_empty(){None}else{Some(2)}},
            "design":identity(&files,&build),
            "stimulus":{"file":input,"sha256":digest(&text)},
            "failure":receipt["diagnostic"]["event"],"on_failure":self.failure});
        let pair = Pair {
            output: &output,
            index: &index,
            window,
            probes: &probes,
            text: &text,
        };
        pair.deliver(&mut observer, &mut metadata, self.check)?;
        receipt["wave"] = json!({"vcd":output,"index":index,"window":metadata["window"]});
        receipt["verified"] = json!(self.check);
        println!("{receipt}");
        Ok(if failed {
            ExitCode::FAILURE
        } else {
            ExitCode::SUCCESS
        })
    }
}

fn identity(files: &Files, build: &Build) -> Value {
    let sources: BTreeMap<_, _> = build
        .source_files()
        .map(|(path, text)| (path, digest(text)))
        .collect();
    let timing: Vec<_> = build
        .timing_files()
        .iter()
        .map(|(path, text)| (path, digest(text)))
        .collect();
    let images: BTreeMap<_, _> = build
        .images()
        .iter()
        .map(|(name, text)| (name, digest(text)))
        .collect();
    json!({"version":env!("CARGO_PKG_VERSION"),"sources":sources,"images":images,"timing":timing,
        "libraries":files.libraries,"extensions":files.extensions.as_ref().map(|r|&r.lock),
        "params":build.root().design.parameter_values()})
}

struct Pair<'a> {
    output: &'a str,
    index: &'a str,
    window: vcd::Window,
    probes: &'a [select::Probe],
    text: &'a str,
}

impl Pair<'_> {
    fn deliver(
        &self,
        observer: &mut SignalObserver<'_>,
        meta: &mut Value,
        check: bool,
    ) -> Result<(), String> {
        if check {
            for path in [self.output, self.index] {
                if !fs::symlink_metadata(path).is_ok_and(|m| m.is_file()) {
                    return Err(format!("E_STALE: missing or non-regular file {path}"));
                }
            }
            meta["window"] =
                self.window
                    .write(std::io::sink(), observer, self.probes, self.text)?;
            let saved = xumi::strict_json(&read_source(self.index)?)
                .map_err(|e| format!("E_STALE: invalid index: {e}"))?;
            if saved != *meta {
                return Err(format!(
                    "E_STALE: waveform index {} differs from this replay",
                    self.index
                ));
            }
            if meta["window"]["sha256"] != crate::extensions::digest(Path::new(self.output))? {
                return Err(format!(
                    "E_STALE: waveform {} differs from this replay",
                    self.output
                ));
            }
            return Ok(());
        }
        let file =
            fs::File::create_new(self.output).map_err(|e| format!("{}: E_IO: {e}", self.output))?;
        let result = self
            .window
            .write(file, observer, self.probes, self.text)
            .and_then(|window| {
                meta["window"] = window;
                let data = crate::pretty_json(meta)?;
                crate::publish_new([(self.index, data.as_str())])
            });
        if result.is_err() {
            let _ = fs::remove_file(self.output);
        }
        result
    }
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let source = args.next().ok_or(HELP)?;
    match source.as_str() {
        "--help" | "-h" => {
            println!("{HELP}");
            Ok(ExitCode::SUCCESS)
        }
        "locate" => locate::run(args),
        _ => Request::parse(args)?.run(source),
    }
}

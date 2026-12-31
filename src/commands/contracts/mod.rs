//! Check a finite input trace. Contract prefixes carry observations, not commands.
mod monitor;
mod replay;
mod temporal;

pub(super) use replay::decode as decode_report;

use crate::{vectors, DesignArgs};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::BTreeSet;
use std::process::ExitCode;

const HELP: &str = "\
Usage: xumi contracts SOURCE (--sim FILE | --events FILE) [DESIGN] [CHECKS] [--capture FILE]
       xumi contracts SOURCE --replay FILE [DESIGN] [--sim FILE | --events FILE]
DESIGN: [-P NAME=VALUE] [--lib FILE] [--library KEY=FILE] [--library-root DIR]
        [--engine interpreter|orc]
CHECKS: --field OUTPUT ... [--valid VALID_OUT] [--ready READY_OUT] [--reset-valid 0|1]
        [--order VALID_IN READY_IN TAG_IN TAG_OUT]
        or --observe DOMAIN for reference checks without a stream
        [--clear PIN] [--match VALID compare|zero|ignore FIELD] ...
        [--completion pulse|sticky FIELD] [--drain EDGES]
Each JSONL row needs inputs. Optional expect and before check output pins.
With --completion or --drain supply trigger or drain:{credit,debit,premise} on each
non-reset edge. --events with --field uses the preceding event as setup; only
--observe accepts explicit before values in event mode.
Replay requires the same local source, dependencies, arguments and executable.";

#[derive(Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Spec {
    valid: Option<String>,
    ready: Option<String>,
    fields: Vec<String>,
    clear: Option<String>,
    order: Option<[String; 4]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    observe: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    reset_valid: Option<u8>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    matches: Vec<Match>,
    #[serde(skip_serializing_if = "Option::is_none")]
    completion: Option<Completion>,
    #[serde(skip_serializing_if = "Option::is_none")]
    drain: Option<usize>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Match {
    valid: String,
    inactive: String,
    field: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Completion {
    mode: String,
    field: String,
}

#[derive(Default)]
struct Options {
    design: DesignArgs,
    arguments: Vec<String>,
    engine: Option<String>,
    timeline: Option<(&'static str, String)>,
    capture: Option<String>,
    replay: Option<String>,
    spec: Spec,
}

fn parse(mut args: impl Iterator<Item = String>) -> Result<Options, String> {
    let mut opts = Options::default();
    let mut top = None;
    let mut seen = BTreeSet::new();
    let mut checking = false;
    let spec = &mut opts.spec;
    while let Some(flag) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing value after {flag}"))
        };
        match flag.as_str() {
            "--lib" | "--library" | "--library-root" | "-P" => {
                let value = take()?;
                opts.design.option(&flag, || Ok(value.clone()))?;
                opts.arguments.extend([flag, value]);
                continue;
            }
            "--sim" | "--events" if opts.timeline.is_none() => {
                opts.timeline = Some((if flag == "--sim" { "sim" } else { "events" }, take()?));
                continue;
            }
            "--capture" if opts.capture.is_none() => {
                opts.capture = Some(take()?);
                continue;
            }
            "--replay" if opts.replay.is_none() => {
                opts.replay = Some(take()?);
                continue;
            }
            "--engine" if opts.engine.is_none() => {
                opts.engine = Some(take()?);
                continue;
            }
            _ if !flag.starts_with('-') && top.is_none() => {
                top = Some(flag);
                continue;
            }
            _ => {}
        }
        checking = true;
        if !matches!(flag.as_str(), "--field" | "--match") && !seen.insert(flag.clone()) {
            return Err(format!("duplicate {flag}"));
        }
        match flag.as_str() {
            "--field" => spec.fields.push(take()?),
            "--valid" => spec.valid = Some(take()?),
            "--ready" => spec.ready = Some(take()?),
            "--clear" => spec.clear = Some(take()?),
            "--order" => spec.order = Some([take()?, take()?, take()?, take()?]),
            "--observe" => spec.observe = Some(take()?),
            "--reset-valid" => {
                spec.reset_valid = Some(take()?.parse().map_err(|_| "expected --reset-valid 0|1")?)
            }
            "--match" => spec.matches.push(Match {
                valid: take()?,
                inactive: take()?,
                field: take()?,
            }),
            "--completion" => {
                spec.completion = Some(Completion {
                    mode: take()?,
                    field: take()?,
                })
            }
            "--drain" => {
                spec.drain = Some(
                    take()?
                        .parse()
                        .map_err(|_| "expected a positive edge bound")?,
                )
            }
            _ => return Err(format!("invalid or conflicting argument: {flag}")),
        }
    }
    opts.arguments.insert(0, top.ok_or("expected SOURCE")?);
    if vectors::select_engine(opts.engine.as_deref(), true)? {
        opts.arguments.extend(["--engine".into(), "orc".into()]);
    }
    if opts.replay.is_some() {
        if checking || opts.capture.is_some() {
            return Err("replay uses the stored contract and cannot capture".into());
        }
    } else {
        if opts.timeline.is_none() {
            return Err("need --sim or --events and an output contract".into());
        }
        if spec.observe.is_none() {
            spec.valid.get_or_insert_with(|| "valid_out".into());
            spec.ready.get_or_insert_with(|| "ready_out".into());
        }
    }
    Ok(opts)
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let mut args = args.peekable();
    if matches!(args.peek().map(String::as_str), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let report = parse(args)
        .and_then(replay::execute)
        .unwrap_or_else(|error| json!({"status":"error","error":error}));
    println!("{report}");
    Ok(ExitCode::from(match report["status"].as_str() {
        Some("sampled") => 0,
        Some("failed") => 1,
        Some("uncovered" | "incomplete") => 3,
        Some("unknown") => 5,
        _ => 2,
    }))
}

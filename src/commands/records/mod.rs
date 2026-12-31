//! Field tables and instance slots stay external to Xumi module scope.
mod catalog;
mod plan;

use super::{digest, wiring};
use crate::{deliver, DesignArgs};
use catalog::Catalog;
use plan::Plan;
use serde_json::Value;
use std::{fs, process::ExitCode};

const HELP: &str = "Usage: xumi records export CATALOG
       xumi records codec CATALOG RECORD
       xumi records connect CATALOG PLAN TEMPLATE --intent CONTRACT [OPTIONS]
       xumi records check CATALOG PLAN SOURCE --intent CONTRACT [OPTIONS]
Options: --lib FILE, --library KEY=FILE, --library-root DIR, -P NAME=VALUE, --image NAME=FILE
export and check print JSON. codec and connect print ordinary Xumi.
connect fills {{instance}} slots and checks the expanded caller before writing it.";

fn read(path: &str) -> Result<String, String> {
    fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))
}

struct Document<'a> {
    path: &'a str,
    text: String,
    data: Value,
}

impl<'a> Document<'a> {
    fn load(path: &'a str) -> Result<Self, String> {
        let text = read(path)?;
        let data = xumi::strict_json(&text).map_err(|e| format!("{path}: {e}"))?;
        Ok(Self { path, text, data })
    }

    fn digest(&self) -> String {
        digest(self.text.as_bytes())
    }

    fn unchanged(&self) -> Result<(), String> {
        if read(self.path)? != self.text {
            return Err(format!("{}: declaration changed during check", self.path));
        }
        Ok(())
    }
}

fn execute(mut args: impl Iterator<Item = String>) -> Result<(Value, Vec<String>), String> {
    let action = args.next().ok_or(HELP)?;
    let audit = matches!(action.as_str(), "connect" | "check");
    let mut files = Vec::new();
    let mut intent = None;
    let mut design = DesignArgs::default();
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing value for {arg}"))
        };
        match arg.as_str() {
            "--intent" if audit && intent.is_none() => intent = Some(take()?),
            "--lib" | "--library" | "--library-root" | "-P" | "--image" if audit => {
                design.option(&arg, take)?;
            }
            flag if flag.starts_with('-') => {
                return Err(format!("unexpected option {arg}\n{HELP}"))
            }
            _ => files.push(arg),
        }
    }
    match (action.as_str(), files.as_slice()) {
        ("export", [path]) => Ok((Catalog::new(&Document::load(path)?)?.public(), Vec::new())),
        ("codec", [path, record]) => {
            let text = Catalog::new(&Document::load(path)?)?.codec(record)?;
            Ok((Value::String(text), Vec::new()))
        }
        ("connect" | "check", [path, plan_path, source]) => {
            let intent = intent.ok_or("expected --intent CONTRACT")?;
            let table = Document::load(path)?;
            let catalog = Catalog::new(&table)?;
            let spec = Document::load(plan_path)?;
            let plan = Plan::new(&catalog, &spec)?;
            let contract = Document::load(&intent)?;
            let expanded = if action == "connect" {
                Some(plan.render(&read(source)?)?)
            } else {
                None
            };
            let result = plan.check(source, expanded, &contract, design)?;
            for document in [&table, &spec, &contract] {
                document.unchanged()?;
            }
            Ok(result)
        }
        _ => Err(HELP.into()),
    }
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let args = args.collect::<Vec<_>>();
    if args
        .iter()
        .any(|arg| matches!(arg.as_str(), "--help" | "-h"))
    {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let (artifact, notices) = execute(args.into_iter()).map_err(|e| format!("E_RECORD: {e}"))?;
    let status = deliver(artifact, None, std::iter::empty())?;
    for notice in notices {
        eprintln!("{notice}");
    }
    Ok(status)
}

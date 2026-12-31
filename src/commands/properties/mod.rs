//! Monitors are not part of the design. Simulation, probing and the separate
//! SAT copy all consume the same immutable elaboration.
mod args;
mod formal;
mod probe;
mod replay;
mod rules;
pub(super) mod verilog;

use crate::commands::verify::formal::{values, Interface, Work};
use crate::vectors::Pins;
use crate::{DesignArgs, Files};
use num_bigint::BigUint;
use num_traits::One;
use serde_json::{json, Value};
use std::collections::{BTreeMap, VecDeque};
use std::fmt::Write;
use std::io::Write as _;
use std::process::ExitCode;
use std::time::Duration;
use xumi::ir::{Domain, Edge, ResetMode, Role, Type};
use xumi::project::{Build, Project};
use xumi::sim::{Observed, Values};

type Result<T> = std::result::Result<T, String>;

const HELP: &str = "Usage: xumi properties FILE [design options] RULE MODE
Modes:
  --sim INPUTS.jsonl [--engine interpreter|orc]
  --events INPUTS.jsonl [--domain NAME] [--deliver-domain NAME]
  --formal sv|v|rtlil|gates --yosys PATH [--depth N]
  --emit-monitor                 print a Verilog XumiCheck module
Rules (one per run):
  --assert PIN [--equals N] [--trigger BIT]...
  --response BIT --trigger BIT... --within N [--enable BIT]
  --past SOURCE DEST [--cycles N] [--trigger BIT]...
  --stable VALID READY FIELD...
  --cover BIT...                 simulation only
  --ordered IN_ID OUT_ID --accept BIT... --deliver BIT... [--within N]
Before-edge samples. --reset PIN defaults to rst for --sim and --formal.
--events follows each domain's reset and release automatically. --cancel BIT
is an additional data pin for assert/past/stable/ordered, not the reset pin.
Low --enable cancels responses. With --sim or --events, --pause BIT freezes
history and --assume BIT (repeatable) checks but never filters active samples.
--probe TOP.PATH observes internals with or without a rule. For --sim, add
--iverilog PATH --vvp PATH to cross-check the RTL and all sampled probes.
--capture FILE writes the first failing input prefix as new JSONL, ready to
replay with --sim or --events. It never overwrites an existing file.
Inputs are JSONL objects with only an inputs field. For --events, use domain
names from the design; --deliver-domain selects the receipt clock for ordered.
Exit 0 success, 1 counterexample, 2 error, 3 incomplete, 4 timeout, 5 unknown.";

enum Rule {
    Assert {
        pin: String,
        equals: BigUint,
    },
    Response {
        pin: String,
        within: usize,
        enable: Option<String>,
    },
    Past {
        source: String,
        target: String,
        cycles: usize,
    },
    Stable {
        valid: String,
        ready: String,
        fields: Vec<String>,
    },
    Cover(Vec<String>),
    Ordered {
        input: String,
        output: String,
        accept: Vec<String>,
        deliver: Vec<String>,
        within: Option<usize>,
    },
    Observe,
}

enum Mode {
    Samples {
        file: String,
        orc: bool,
        icarus: Option<(String, String)>,
    },
    Events {
        file: String,
        domain: Option<String>,
        deliver_domain: Option<String>,
    },
    Formal {
        target: String,
        yosys: String,
        depth: usize,
    },
    Export,
}

struct Check {
    rule: Rule,
    mode: Mode,
    trigger: Vec<String>,
    cancel: Option<String>,
    pause: Option<String>,
    assumptions: Vec<String>,
    probes: Vec<String>,
    reset: Option<String>,
}

fn number(n: &BigUint) -> Value {
    Value::Number(n.to_string().parse().expect("unsigned decimal"))
}

fn execute(args: impl Iterator<Item = String>) -> Result<Value> {
    let (files, params, check) = args::parse(args)?;
    let (build, _) = files.build(&mut Project::default(), &params, std::iter::empty())?;
    for notice in build.notices() {
        eprintln!("{notice}");
    }
    let (issue, receipt) = check.bind(&build)?;
    let report = match &check.mode {
        Mode::Formal { .. } | Mode::Export => formal::solve(&files, &build, &check, issue),
        Mode::Samples { file, .. } | Mode::Events { file, .. } => {
            let rows = replay::read(file)?;
            replay::check(&files, &build, &check, issue, receipt, &rows)
        }
    }?;
    if let (Some(path), Some(prefix)) = (
        &files.output,
        report.get("inputs").and_then(Value::as_array),
    ) {
        let error = |e| format!("{path}: E_IO: {e}");
        let out = std::fs::File::create_new(path).map_err(error)?;
        let mut out = std::io::BufWriter::new(out);
        for inputs in prefix {
            writeln!(out, "{{\"inputs\":{inputs}}}").map_err(error)?;
        }
        out.flush().map_err(error)?;
    }
    Ok(report)
}

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode> {
    let mut args = args.peekable();
    if matches!(args.peek().map(String::as_str), Some("--help" | "-h")) {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    let report = match execute(args) {
        Ok(Value::String(monitor)) => {
            return crate::deliver(Value::String(monitor), None, std::iter::empty());
        }
        Ok(report) => report,
        Err(error) => {
            let status = if error.starts_with("E_TIMEOUT:") {
                "timeout"
            } else if error.starts_with("E_UNKNOWN:") {
                "unknown"
            } else {
                "error"
            };
            json!({"status":status,"error":error})
        }
    };
    let code = match report["status"].as_str() {
        Some("sampled" | "proved" | "bounded" | "covered" | "observed") => 0,
        Some("counterexample" | "assumption_failed") => 1,
        Some("not_triggered" | "unobserved" | "pending") => 3,
        Some("timeout") => 4,
        Some("unknown") => 5,
        _ => 2,
    };
    writeln!(std::io::stdout().lock(), "{report}").map_err(|e| e.to_string())?;
    Ok(ExitCode::from(code))
}

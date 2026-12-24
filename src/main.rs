mod vectors;
use num_bigint::BigUint;
use std::collections::{BTreeMap, BTreeSet};
use std::env;
use std::fs;
use std::io::{self, Write};
use std::process::ExitCode;

const USAGE: &str =
    "Usage: xdl FILE [OPTIONS] [--emit sv|v|ir|timing] [--sim-rtl] [--no-source-comments] [-o FILE]
       xdl FILE [OPTIONS] --sim VECTORS.jsonl
       xdl FILE [OPTIONS] --events EVENTS.jsonl
OPTIONS: [-P NAME=VALUE]... [--timing FILE.xdlt]...
--timing adds explicit constraints to any mode. --emit timing prints L0 clock checks as JSON.
For simulation, use - for stdin. Each JSON line has inputs and optional expect.
--sim assumes one active edge and allows before. --events requires all clock levels
and allows null for unknown outputs. --sim-rtl allows behavioral dual-edge RTL.";

// Canonical paths alone do not catch multiple hard links to one input.
fn same_file(a: &str, b: &str) -> io::Result<bool> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        let (a, b) = (fs::metadata(a)?, fs::metadata(b)?);
        Ok(a.dev() == b.dev() && a.ino() == b.ino())
    }
    #[cfg(not(unix))]
    {
        Ok(fs::canonicalize(a)? == fs::canonicalize(b)?)
    }
}

fn run() -> Result<(), String> {
    let mut args = env::args().skip(1);
    let mut source = None;
    let mut out = None;
    let mut target = None;
    let mut vectors = None;
    let mut sim_rtl = false;
    let mut comments = true;
    let mut params = BTreeMap::new();
    let mut timing = BTreeSet::new();
    while let Some(arg) = args.next() {
        let mut take = || {
            args.next()
                .ok_or_else(|| format!("missing argument after {arg}"))
        };
        match arg.as_str() {
            "--help" | "-h" => {
                println!("{USAGE}");
                return Ok(());
            }
            "--version" => {
                println!("xdl {}", env!("CARGO_PKG_VERSION"));
                return Ok(());
            }
            "-o" | "--output" => out = Some(take()?),
            "--emit" => target = Some(take()?),
            "--timing" => {
                timing.insert(take()?);
            }
            "--sim" | "--events" => {
                if vectors.is_some() {
                    return Err("specify --sim or --events only once".into());
                }
                vectors = Some((arg == "--events", take()?));
            }
            "--sim-rtl" => sim_rtl = true,
            "--no-source-comments" => comments = false,
            "-P" => {
                let item = take()?;
                let (name, raw) = item.split_once('=').ok_or("expected NAME=VALUE after -P")?;
                if name.is_empty() || params.contains_key(name) {
                    return Err(format!("E_PARAM: invalid or duplicate parameter {name}"));
                }
                if raw
                    .split('_')
                    .any(|piece| piece.is_empty() || !piece.bytes().all(|b| b.is_ascii_digit()))
                {
                    return Err(format!(
                        "E_PARAM: expected natural number for {name}, got {raw}"
                    ));
                }
                let value = raw
                    .replace('_', "")
                    .parse::<BigUint>()
                    .map_err(|e| e.to_string())?;
                params.insert(name.to_owned(), value);
            }
            _ if arg.starts_with('-') || source.is_some() => {
                return Err(format!("unexpected argument {arg}\n{USAGE}"))
            }
            _ => source = Some(arg),
        }
    }
    let path = source.ok_or(USAGE)?;
    if vectors.is_some() && (target.is_some() || sim_rtl || !comments || out.is_some()) {
        return Err(
            "--sim and --events cannot be combined with --emit, --sim-rtl, --no-source-comments or -o".into(),
        );
    }
    let target = target.as_deref().unwrap_or("sv");
    if matches!(target, "ir" | "timing") && sim_rtl {
        return Err("--sim-rtl requires an RTL target".into());
    }
    if matches!(target, "ir" | "timing") && !comments {
        return Err("--no-source-comments requires an RTL target".into());
    }
    let text = fs::read_to_string(&path).map_err(|e| format!("{path}: {e}"))?;
    let diagnostic = |e: xdl::Error| {
        let path = e.source.as_deref().unwrap_or(&path);
        format!(
            "{path}:{}:{}: {}: {} (end column {})",
            e.at.line, e.at.column, e.code, e.message, e.at.end_column
        )
    };
    let compiled = {
        let mut selected = BTreeMap::new();
        for file in &timing {
            let invalid = |e| format!("{file}: E_TIMING_FILE: {e}");
            let key = fs::canonicalize(file).map_err(invalid)?;
            if let std::collections::btree_map::Entry::Vacant(entry) = selected.entry(key) {
                let contents = fs::read_to_string(file).map_err(invalid)?;
                entry.insert((file.as_str(), contents));
            }
        }
        let files: Vec<_> = selected
            .values()
            .map(|(file, text)| (*file, text.as_str()))
            .collect();
        xdl::compile_with_timing(&path, &text, &params, &files).map_err(diagnostic)?
    };
    let graph = &compiled.design;
    if let Some((events, file)) = vectors {
        let reader: Box<dyn io::BufRead> = if file == "-" {
            Box::new(io::stdin().lock())
        } else {
            Box::new(io::BufReader::new(
                fs::File::open(&file).map_err(|e| format!("{file}: {e}"))?,
            ))
        };
        let mut stdout = io::stdout().lock();
        return if events {
            vectors::events(graph, reader, &mut stdout)
        } else {
            vectors::run(graph, reader, &mut stdout)
        }
        .map_err(diagnostic);
    }
    let code = if matches!(target, "ir" | "timing") {
        let json = if target == "timing" {
            compiled.timing_json()
        } else {
            xdl::dump(graph)
        };
        format!(
            "{}\n",
            serde_json::to_string_pretty(&json).map_err(|e| e.to_string())?
        )
    } else {
        let emit = if sim_rtl {
            xdl::rtl::emit_sim
        } else {
            xdl::rtl::emit
        };
        emit(graph, if target == "rtl" { "sv" } else { target }, comments).map_err(diagnostic)?
    };
    if let Some(dest) = out {
        if fs::exists(&dest).map_err(|e| format!("{dest}: {e}"))? {
            for input in std::iter::once(&path).chain(&timing) {
                if same_file(input, &dest).map_err(|e| format!("{input}: {e}"))? {
                    return Err(format!("output would overwrite input {input}"));
                }
            }
        }
        fs::write(&dest, code).map_err(|e| format!("{dest}: {e}"))?;
    } else {
        io::stdout()
            .write_all(code.as_bytes())
            .map_err(|e| e.to_string())?;
    }
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}

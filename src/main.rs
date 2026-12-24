use num_bigint::BigUint;
use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::io::{self, Write};
use std::process::ExitCode;

const USAGE: &str =
    "Usage: xdl FILE [-P NAME=VALUE]... [--emit sv|v|ir] [--no-source-comments] [-o FILE]";

fn run() -> Result<(), String> {
    let mut args = env::args().skip(1);
    let mut source = None;
    let mut out = None;
    let mut target = String::from("sv");
    let mut comments = true;
    let mut params = BTreeMap::new();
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
            "--emit" => target = take()?,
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
    if target == "ir" && !comments {
        return Err("--no-source-comments requires an RTL target".into());
    }
    let text = fs::read_to_string(&path).map_err(|e| format!("{path}: {e}"))?;
    let diagnostic = |e: xdl::Error| {
        format!(
            "{path}:{}:{}: {}: {} (end column {})",
            e.at.line, e.at.column, e.code, e.message, e.at.end_column
        )
    };
    let graph = xdl::compile(&path, &text, &params).map_err(diagnostic)?;
    let code = if target == "ir" {
        format!(
            "{}\n",
            serde_json::to_string_pretty(&xdl::dump(&graph)).map_err(|e| e.to_string())?
        )
    } else {
        xdl::rtl::emit(
            &graph,
            if target == "rtl" { "sv" } else { &target },
            comments,
        )
        .map_err(diagnostic)?
    };
    if let Some(dest) = out {
        if let Ok(existing) = fs::canonicalize(&dest) {
            if Some(existing) == fs::canonicalize(&path).ok() {
                return Err("output would overwrite input".into());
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

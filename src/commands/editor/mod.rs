//! Native editor: keep the input snapshot, elaborator and LSP transport in one process.
mod edit;
mod format;
mod nav;
mod protocol;
mod server;
mod text;
mod workspace;

use crate::session::libraries;
use std::{path::Path, process::ExitCode};
use text::{offset, range, uri};
use workspace::Workspace;

const LIMIT: usize = 16 * 1024 * 1024;
const HELP: &str = "Usage: xumi editor fmt [FILE|-] [--check | --write [OPTIONS]]
       xumi editor edit --project xumi.toml [PLAN.json|-] [--library KEY=FILE]...
       xumi editor lsp [OPTIONS]
OPTIONS: [--project xumi.toml] [--library KEY=FILE]...
fmt previews to stdout. --check exits 1 when formatting would change the source.
--write checks both layouts before replacing one named file. Errors exit 2.
edit without a plan returns a snapshot. Supply baseline, edits and optional wiring
to preview versioned overlays, a hardware diff and an undo plan. No source is written.
lsp speaks UTF-16 LSP on stdin/stdout; use only with trusted workspaces.
Imports may read relative paths including ../. No compiler subprocess is needed.";

pub(crate) fn run(args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    execute(args).or_else(|message| {
        eprintln!("xumi editor: {message}");
        Ok(ExitCode::from(2))
    })
}

fn execute(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let command = args.next().ok_or(HELP)?;
    let fmt = command == "fmt";
    let edit = command == "edit";
    let mut manifest = None;
    let mut bindings = libraries::Paths::new();
    let mut file = None;
    let (mut check, mut write) = (false, false);
    if matches!(command.as_str(), "-h" | "--help") {
        println!("{HELP}");
        return Ok(ExitCode::SUCCESS);
    }
    if !fmt && !edit && command != "lsp" {
        return Err(HELP.into());
    }
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "-h" | "--help" => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--check" if fmt && !write && !check => check = true,
            "--write" if fmt && !check && !write => write = true,
            "--project" if manifest.is_none() => {
                manifest = Some(args.next().ok_or("missing manifest")?)
            }
            "--library" => {
                let mapping = args.next().ok_or("expected KEY=FILE")?;
                let (key, value) = mapping.split_once('=').ok_or("expected KEY=FILE")?;
                let path = text::absolute(Path::new(value))?;
                libraries::add(&mut bindings, key, &path)?;
            }
            "-" if (fmt || edit) && file.is_none() => file = Some(arg),
            path if (fmt || edit) && file.is_none() && !path.starts_with('-') => file = Some(arg),
            _ => return Err(format!("unexpected argument {arg}\n{HELP}")),
        }
    }
    if fmt && !write && (manifest.is_some() || !bindings.is_empty()) {
        return Err("project and library options require --write".into());
    }
    let workspace = Workspace::new(manifest.as_deref(), bindings)?;
    if edit {
        edit::run(workspace, file.as_deref())
    } else if fmt {
        format::run(
            file.as_deref().unwrap_or("-"),
            check,
            write,
            |path, text| workspace.validate(path, text),
        )
    } else {
        protocol::serve(workspace)
    }
}

fn operand_after(word: &str) -> bool {
    matches!(
        word,
        "=" | "("
            | "["
            | ","
            | "?"
            | ":"
            | "!"
            | "+"
            | "-"
            | "*"
            | "/"
            | "&"
            | "|"
            | "^"
            | "=="
            | "!="
            | "<"
            | ">"
            | "<="
            | ">="
            | "+%"
            | "-%"
            | "+&"
    )
}

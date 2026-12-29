//! Require a caller-selected native executable, never a command name to
//! resolve via PATH. This rejects ordinary script wrappers; it is not a
//! sandbox or a substitute for trusting the selected binary and inputs.
use std::io::Read;
use std::path::{Path, PathBuf};

fn interpreter(path: &Path) -> bool {
    let stem = path
        .file_stem()
        .unwrap_or_default()
        .to_string_lossy()
        .to_lowercase();
    let name = stem.trim_end_matches(|c: char| c.is_ascii_digit() || c == '.');
    matches!(
        name,
        "sh" | "dash"
            | "bash"
            | "zsh"
            | "ksh"
            | "env"
            | "busybox"
            | "python"
            | "pypy"
            | "perl"
            | "ruby"
            | "node"
            | "lua"
            | "tclsh"
            | "cmd"
            | "powershell"
            | "pwsh"
    )
}

pub(crate) fn native_tool(path: &str) -> Result<PathBuf, String> {
    let error = |e| format!("E_TOOL: {path}: {e}");
    let program = std::path::absolute(path).map_err(error)?;
    let resolved = program.canonicalize().map_err(error)?;
    if !resolved.is_file() || interpreter(&program) || interpreter(&resolved) {
        return Err(format!("E_TOOL: expected a native tool, got {path}"));
    }
    let mut magic = [0; 4];
    std::fs::File::open(&resolved)
        .and_then(|mut f| f.read_exact(&mut magic))
        .map_err(error)?;
    if magic.starts_with(b"#!") || (cfg!(target_os = "linux") && magic != *b"\x7fELF") {
        return Err(format!("E_TOOL: scripts are not supported: {path}"));
    }
    // Keep argv[0]: a native multi-call binary can use different symlink names.
    Ok(program)
}

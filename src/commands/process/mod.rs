//! One short-lived supervisor per trusted tool, never a shell command line.
mod record;
#[cfg(target_os = "linux")]
mod supervisor;
use serde::Serialize;
use std::collections::BTreeSet;
use std::path::Path;
use std::process::{Command, ExitCode, Output};
use std::time::Duration;

#[derive(Default, Serialize)]
struct Resources {
    samples: u64,
    max_stack_map_kib: Option<u64>,
    stack_soft_bytes: Vec<i64>,
    peak_rss_kib: i64,
}

#[derive(Default, Serialize)]
struct Observation {
    returncode: Option<i32>,
    launch_error: Option<String>,
    timeout: bool,
    cancelled: Option<i32>,
    orphan_pids: BTreeSet<i32>,
    stack_bytes: [i64; 2],
    #[serde(skip_serializing_if = "Option::is_none")]
    resources: Option<Resources>,
}

impl Observation {
    fn failure(&self, signal: Option<i32>, diagnostic: Option<&str>) -> Option<&'static str> {
        if self.launch_error.is_some() {
            Some("launch_error")
        } else if self.cancelled.is_some() {
            Some("cancelled")
        } else if self.timeout {
            Some("timeout")
        } else if signal.is_some() {
            Some("signal")
        } else if diagnostic.is_some() {
            Some("diagnostic")
        } else if self.returncode.is_some_and(|code| code != 0) {
            Some("exit_error")
        } else if !self.orphan_pids.is_empty() {
            Some("orphan")
        } else {
            None
        }
    }

    fn signal(&self) -> Option<i32> {
        self.returncode.filter(|n| *n < 0).map(|n| -n)
    }
}

fn duration(seconds: f64) -> Result<Duration, String> {
    Duration::try_from_secs_f64(seconds)
        .ok()
        .filter(|d| !d.is_zero())
        .ok_or_else(|| "expected a positive finite timeout in seconds".into())
}

// Include source:line[:column] prefixes from compiler diagnostics. The
// Icarus runtime can print ERROR followed by PASS and exit successfully.
fn error_line(line: &[u8]) -> bool {
    if error_prefix(line.trim_ascii_start()) {
        return true;
    }
    // Check after a line or column number; never discard an error prefix
    // just because the message itself contains a location.
    line.iter().enumerate().any(|(end, &c)| {
        if c != b':' || end < 2 || !line[end - 1].is_ascii_digit() {
            return false;
        }
        let before = &line[..end];
        before.iter().rfind(|b| !b.is_ascii_digit()) == Some(&b':')
            && error_prefix(line[end + 1..].trim_ascii_start())
    })
}

fn error_prefix(line: &[u8]) -> bool {
    let prefix = |p: &[u8]| {
        line.get(..p.len())
            .is_some_and(|b| b.eq_ignore_ascii_case(p))
    };
    prefix(b"ERROR:")
        || prefix(b"FATAL:")
        || (prefix(b"syntax error")
            && !line
                .get(12)
                .is_some_and(|b| b.is_ascii_alphanumeric() || *b == b'_'))
        || prefix(b"%Error:")
        || prefix(b"%Error-")
            && line[7..].iter().position(|b| *b == b':').is_some_and(|i| {
                i > 0
                    && line[7..7 + i]
                        .iter()
                        .all(|b| b.is_ascii_alphanumeric() || *b == b'_')
            })
}

fn diagnostic(stderr: &[u8], stdout: &[u8]) -> Option<String> {
    [stderr, stdout]
        .into_iter()
        .flat_map(|s| s.split(|b| *b == b'\n'))
        .find(|line| error_line(line))
        .map(|line| {
            String::from_utf8_lossy(&line[..line.len().min(512)])
                .trim_end()
                .to_string()
        })
}

fn invoke(command: &Command, timeout: Duration, clear: bool) -> Result<Output, String> {
    let program =
        std::path::absolute(Path::new(command.get_program())).map_err(|e| e.to_string())?;
    let mut supervisor = Command::new(std::env::current_exe().map_err(|e| e.to_string())?);
    supervisor
        .arg("process")
        .arg("supervise")
        .arg(std::process::id().to_string())
        .arg(timeout.as_secs_f64().to_string())
        .arg("--")
        .arg(&program)
        .args(command.get_args());
    if let Some(dir) = command.get_current_dir() {
        supervisor.current_dir(dir);
    }
    if clear {
        supervisor.env_clear();
    }
    for (key, value) in command.get_envs() {
        if let Some(v) = value {
            supervisor.env(key, v);
        } else {
            supervisor.env_remove(key);
        }
    }
    supervisor
        .output()
        .map_err(|e| format!("E_PROCESS: {}: {e}", program.display()))
}

/// Capture a supervised run in the caller's own scratch directory. On a
/// supervision error the supervisor appends the failure to stderr.
pub(crate) fn capture(command: &mut Command, timeout: Duration) -> Result<Output, String> {
    invoke(command, timeout, false)
}

/// Like capture, but use only variables explicitly provided on command.
/// Command::get_envs does not expose whether env_clear was called.
pub(crate) fn capture_clean(command: &mut Command, timeout: Duration) -> Result<Output, String> {
    invoke(command, timeout, true)
}

fn validate_output(command: &Command, output: Output) -> Result<Output, String> {
    if let Some(line) = diagnostic(&output.stderr, &output.stdout) {
        return Err(format!(
            "E_PROCESS: {:?}: diagnostic: {line}",
            command.get_program()
        ));
    }
    if !output.status.success() {
        let stderr =
            String::from_utf8_lossy(&output.stderr[output.stderr.len().saturating_sub(2048)..]);
        let stdout = String::from_utf8_lossy(&output.stdout[..output.stdout.len().min(512)]);
        return Err(format!(
            "E_PROCESS: {:?}: {}\n{stdout}\n{stderr}",
            command.get_program(),
            output.status
        ));
    }
    Ok(output)
}

/// The caller supplies a tool path, argv and a clean working directory; no
/// shell or PATH lookup. Standard input is closed and both logs are captured.
pub(crate) fn checked(command: &mut Command, timeout: Duration) -> Result<Output, String> {
    let output = capture(command, timeout)?;
    validate_output(command, output)
}

#[cfg(not(target_os = "linux"))]
mod supervisor {
    pub(super) fn execute(
        _: &mut std::process::Command,
        _: std::time::Duration,
        _: bool,
        _: Option<u32>,
    ) -> std::io::Result<super::Observation> {
        Err(std::io::Error::other(
            "process supervision requires Linux with procfs",
        ))
    }
}

fn supervise(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    let usage = "E_PROCESS: expected parent pid, timeout and -- TOOL [ARG...]";
    let parent = args
        .next()
        .ok_or(usage)?
        .parse::<u32>()
        .map_err(|_| usage)?;
    let timeout = duration(args.next().ok_or(usage)?.parse().map_err(|_| usage)?)?;
    if args.next().as_deref() != Some("--") {
        return Err(usage.into());
    }
    let program = args.next().ok_or(usage)?;
    if !Path::new(&program).is_absolute() {
        return Err("E_PROCESS: expected absolute executable path".into());
    }
    let report = supervisor::execute(
        Command::new(program).args(args),
        timeout,
        false,
        Some(parent),
    )
    .map_err(|e| format!("E_PROCESS: {e}"))?;
    if let Some(status) = report.failure(report.signal(), None) {
        if status == "exit_error" {
            return Ok(ExitCode::from(report.returncode.unwrap() as u8));
        }
        return Err(format!(
            "E_PROCESS: {status}, returncode {:?}: {}",
            report.returncode,
            report.launch_error.unwrap_or_default()
        ));
    }
    Ok(ExitCode::SUCCESS)
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode, String> {
    match args.next().as_deref() {
        Some("supervise") => supervise(args),
        action => record::dispatch(action, args).map_err(|e| format!("E_PROCESS: {e}")),
    }
}

//! File identity and explicit, out-of-tree tool invocations for mapping and replay.
use sha2::{Digest, Sha256};
use std::fs;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
use std::time::Duration;

pub(crate) fn read(path: &Path) -> Result<Vec<u8>, String> {
    fs::read(path).map_err(|e| format!("{}: {e}", path.display()))
}

pub(crate) fn digest(bytes: impl AsRef<[u8]>) -> String {
    hex(&Sha256::digest(bytes.as_ref()))
}

pub(crate) fn file_digest(path: &Path) -> Result<String, String> {
    let mut input = fs::File::open(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut hash = Sha256::new();
    let mut buf = [0; 64 * 1024];
    loop {
        let count = input
            .read(&mut buf)
            .map_err(|e| format!("{}: {e}", path.display()))?;
        if count == 0 {
            break;
        }
        hash.update(&buf[..count]);
    }
    Ok(hex(&hash.finalize()))
}

pub(crate) struct Scratch(pub(crate) PathBuf);

impl Scratch {
    pub(crate) fn new(parent: &Path) -> Result<Self, String> {
        let mut builder = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            builder.mode(0o700);
        }
        let pid = std::process::id();
        for n in 0.. {
            let path = parent.join(format!(".xumi-map-{pid}-{n}"));
            match builder.create(&path) {
                Ok(()) => return Ok(Self(path)),
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(format!("{}: {e}", path.display())),
            }
        }
        unreachable!()
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

pub(crate) fn command(work: &Path, executable: &Path, args: &[&str]) -> Result<Output, String> {
    let program = executable
        .canonicalize()
        .map_err(|e| format!("{}: {e}", executable.display()))?;
    crate::commands::process::checked(
        Command::new(program).args(args).current_dir(work),
        Duration::from_secs(180),
    )
}

pub(crate) fn version(executable: &Path, args: &[&str]) -> Result<String, String> {
    let work = Scratch::new(&std::env::temp_dir())?;
    let output = command(&work.0, executable, args)?;
    let response = if output.stdout.is_empty() {
        output.stderr
    } else {
        output.stdout
    };
    String::from_utf8_lossy(&response)
        .lines()
        .map(str::trim)
        .find(|line| !line.is_empty())
        .map(str::to_owned)
        .ok_or_else(|| format!("{}: missing tool version", executable.display()))
}

pub(crate) fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut result = String::with_capacity(64);
    for byte in bytes {
        write!(result, "{byte:02x}").unwrap();
    }
    result
}

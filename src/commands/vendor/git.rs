//! No checkout, source configuration or hooks: read selected Git objects in a
//! private bare repository. Local sources only supply an alternate object store.
use super::{
    failure,
    manifest::{Source, Sources},
    store::Scratch,
    Files, Result,
};
use crate::commands::process::capture_clean;
use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

fn git_error(e: impl ToString) -> String {
    failure("E_VENDOR_GIT", e)
}

fn objects(root: &Path, cache: &Path, path: &str) -> Result<PathBuf> {
    let repo = root
        .join(path)
        .canonicalize()
        .map_err(|e| git_error(format!("{path}: {e}")))?;
    let sub = repo.join(".git");
    let dir = if sub.is_dir() { &sub } else { &repo }.join("objects");
    let dir = dir
        .canonicalize()
        .map_err(|e| git_error(format!("{path}: {e}")))?;
    if cache.starts_with(&repo) || cache.starts_with(&dir) || repo.starts_with(root.join("vendor"))
    {
        return Err(failure(
            "E_VENDOR_PATH",
            "keep the source separate from cache and vendor",
        ));
    }
    if !dir.is_dir() || env::join_paths([&dir]).is_err() {
        return Err(git_error(format!(
            "{path}: unsupported local object directory"
        )));
    }
    Ok(dir)
}

pub(super) fn acquire(
    root: &Path,
    cache: &Path,
    sources: &Sources,
    ca: Option<&Path>,
) -> Result<Files> {
    let mut local = BTreeMap::new();
    let mut revisions = BTreeMap::new();
    for (name, source) in sources {
        if !source.git.starts_with("https://") {
            let dir = objects(root, cache, &source.git)?;
            if revisions
                .insert(dir.clone(), &source.rev)
                .is_some_and(|rev| rev != &source.rev)
            {
                return Err(failure(
                    "E_VENDOR_CONFLICT",
                    format!("{name}: conflicting Git revisions"),
                ));
            }
            local.insert(name, dir);
        }
    }
    let path = env::var_os("PATH").unwrap_or_default();
    let git = env::split_paths(&path)
        .filter(|dir| !dir.as_os_str().is_empty())
        .map(|dir| dir.join("git"))
        .find(|file| file.is_file())
        .ok_or_else(|| git_error("Git executable not found on PATH"))?
        .canonicalize()
        .map_err(git_error)?;
    let mut files = Files::new();
    for (name, source) in sources {
        let work = Scratch::new(&env::temp_dir(), "git").map_err(git_error)?;
        let repo = Repository {
            work: &work.0,
            git: &git,
            name,
            local: local.get(name).map(PathBuf::as_path),
        };
        repo.read(source, ca, &mut files)?;
    }
    Ok(files)
}

struct Repository<'a> {
    git: &'a Path,
    work: &'a Path,
    name: &'a str,
    local: Option<&'a Path>,
}

impl Repository<'_> {
    fn run(&self, args: &[&str], ca: Option<&Path>) -> Result<Vec<u8>> {
        let mut cmd = Command::new(self.git);
        cmd.current_dir(self.work)
            .env("HOME", self.work)
            .env("XDG_CONFIG_HOME", self.work)
            .envs([
                ("PATH", "/usr/bin:/bin"),
                ("LC_ALL", "C"),
                ("GIT_CONFIG_NOSYSTEM", "1"),
                ("GIT_CONFIG_GLOBAL", "/dev/null"),
                ("GIT_TERMINAL_PROMPT", "0"),
                ("GIT_PROTOCOL_FROM_USER", "0"),
                ("GIT_ALLOW_PROTOCOL", "https"),
                ("GIT_LITERAL_PATHSPECS", "1"),
                ("GIT_NO_LAZY_FETCH", "1"),
                ("GIT_NO_REPLACE_OBJECTS", "1"),
            ])
            .args([
                "-c",
                "core.hooksPath=/dev/null",
                "-c",
                "http.followRedirects=false",
                "-c",
                "http.sslVerify=true",
                "-c",
                "credential.helper=",
                "-c",
                "fetch.fsckObjects=true",
            ])
            .args(args);
        if let Some(ca) = ca {
            cmd.env("GIT_SSL_CAINFO", ca.canonicalize().map_err(git_error)?);
        }
        if let Some(dir) = self.local {
            if args[0] != "init" {
                cmd.env("GIT_ALTERNATE_OBJECT_DIRECTORIES", dir);
            }
        }
        let result = capture_clean(&mut cmd, Duration::from_secs(90)).map_err(git_error)?;
        if !result.status.success() {
            let detail: String = String::from_utf8_lossy(&result.stderr)
                .trim()
                .chars()
                .take(500)
                .collect();
            return Err(git_error(format!(
                "{}: git {} failed: {detail}",
                self.name, args[0]
            )));
        }
        Ok(result.stdout)
    }

    fn read(&self, source: &Source, ca: Option<&Path>, files: &mut Files) -> Result<()> {
        let name = self.name;
        let rev = &source.rev;
        let format = if rev.len() == 40 {
            "--object-format=sha1"
        } else {
            "--object-format=sha256"
        };
        self.run(&["init", "--bare", "--quiet", "--template=", format], None)?;
        if self.local.is_none() {
            self.run(
                &[
                    "fetch",
                    "--quiet",
                    "--no-tags",
                    "--no-recurse-submodules",
                    "--depth=1",
                    "--no-auto-maintenance",
                    "--no-write-fetch-head",
                    "--",
                    &source.git,
                    rev,
                ],
                ca,
            )?;
        }
        if self.run(&["cat-file", "-t", rev], None)? != b"commit\n" {
            return Err(failure(
                "E_VENDOR_REV",
                format!("{name}: expected a commit, got another object type"),
            ));
        }

        let mut args = vec!["ls-tree", "-rz", "--full-tree", rev, "--"];
        args.extend(source.files.iter().map(String::as_str));
        let listing = self.run(&args, None)?;
        for line in listing.split(|&b| b == 0).filter(|line| !line.is_empty()) {
            let line = std::str::from_utf8(line).map_err(git_error)?;
            let (header, path) = line
                .split_once('\t')
                .ok_or_else(|| git_error("invalid Git tree"))?;
            let key = format!("{name}/{path}");
            let oid = header
                .strip_prefix("100644 blob ")
                .filter(|_| {
                    source
                        .files
                        .binary_search_by(|file| file.as_str().cmp(path))
                        .is_ok()
                        && !files.contains_key(&key)
                })
                .ok_or_else(|| {
                    failure(
                        "E_VENDOR_PATH",
                        format!("{key}: expected a plain source file"),
                    )
                })?;
            let data = self.run(&["cat-file", "blob", oid], None)?;
            // cat-file alone does not verify the content of a loose object.
            fs::write(self.work.join("check-blob"), &data).map_err(git_error)?;
            let actual = self.run(&["hash-object", "--no-filters", "check-blob"], None)?;
            if actual != format!("{oid}\n").as_bytes() {
                return Err(git_error(format!("{key}: invalid Git blob")));
            }
            files.insert(key, data);
        }
        for path in &source.files {
            if !files.contains_key(&format!("{name}/{path}")) {
                return Err(failure(
                    "E_VENDOR_PATH",
                    format!("{name}/{path}: absent at {rev}"),
                ));
            }
        }
        Ok(())
    }
}

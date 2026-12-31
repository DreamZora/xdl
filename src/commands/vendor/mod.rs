//! Install a pinned set of source files, separately from ordinary compilation.
mod git;
mod manifest;
mod store;

use manifest::Lock;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const HELP: &str =
    "Usage: xumi vendor MANIFEST --cache DIR [--offline | --fetch | --write-lock] [--ca-file FILE]
MANIFEST (vendor.toml) sits next to xumi.toml. Install only the declared files into vendor/.
--offline     Use vendor.lock and the cache, without Git or the source repositories (default).
--fetch       Fetch the pinned commits with Git and verify against the existing lock.
--write-lock  Fetch the pinned commits with Git and create or update vendor.lock.
--ca-file     Trust the supplied CA bundle for HTTPS Git fetches.";

type Result<T> = std::result::Result<T, String>;
type Paths = BTreeMap<String, String>;
type Files = BTreeMap<String, Vec<u8>>;

fn failure(code: &str, message: impl ToString) -> String {
    json!({"status":"failed", "code":code, "message":message.to_string()}).to_string()
}

fn digest(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut hex = String::with_capacity(64);
    for byte in Sha256::digest(bytes) {
        write!(hex, "{byte:02x}").unwrap();
    }
    hex
}

fn install(manifest: &Path, cache: &Path, action: &str, ca: Option<&Path>) -> Result<Value> {
    let manifest = manifest
        .canonicalize()
        .map_err(|e| failure("E_VENDOR_SPEC", format!("{}: {e}", manifest.display())))?;
    let root = crate::containing_dir(&manifest);
    let cache = store::cache_path(root, cache)?;
    let spec = manifest::load(&manifest)?;
    let prior = Lock::read(root)?;
    if action != "write-lock"
        && prior
            .as_ref()
            .is_none_or(|lock| lock.sources != spec.sources)
    {
        return Err(failure("E_VENDOR_LOCK", "missing or stale vendor.lock"));
    }

    let existing = store::inventory(root)?;
    if existing.is_some() && existing.as_ref() != prior.as_ref().map(|l| &l.sha256) {
        return Err(failure(
            "E_VENDOR_DIRTY",
            "vendor/ contains local changes or unmanaged files",
        ));
    }
    let (record, fetched) = if action == "offline" {
        (prior.as_ref().unwrap().clone(), None)
    } else {
        let files = git::acquire(root, &cache, &spec.sources, ca)?;
        let record = Lock {
            sources: spec.sources.clone(),
            sha256: files
                .iter()
                .map(|(p, data)| (p.clone(), digest(data)))
                .collect(),
        };
        if action == "fetch" && Some(&record) != prior.as_ref() {
            return Err(failure(
                "E_VENDOR_LOCK",
                "Git contents differ from vendor.lock",
            ));
        }
        (record, Some(files))
    };

    let contents = store::blobs(&cache, &record.sha256, fetched)?;
    let replace = existing.as_ref() != Some(&record.sha256);
    let encoded = record.encode();
    let update = Some(&record) != prior.as_ref();
    // A slow fetch or writing the staged files may outlive an editor save.
    let recheck = || {
        if Lock::read(root)? != prior
            || store::inventory(root)? != existing
            || manifest::load(&manifest)? != spec
        {
            return Err(failure(
                "E_VENDOR_CHANGED",
                "project or vendor/ changed during installation",
            ));
        }
        Ok(())
    };
    if replace || update {
        store::publish(
            root,
            replace.then_some(&contents),
            update.then_some(&encoded),
            existing.is_some(),
            recheck,
        )?;
    } else if action != "offline" {
        recheck()?;
    }
    Ok(
        json!({"format":"xumi-vendor-result-v1", "action":action, "installed":replace,
        "libraries":spec.bindings, "files":contents.len(), "lock_sha256":digest(&encoded)}),
    )
}

pub(crate) fn run(mut args: impl Iterator<Item = String>) -> Result<ExitCode> {
    let (mut manifest, mut cache, mut action, mut ca) = (None, None, None, None);
    let invalid = || failure("E_VENDOR_SPEC", HELP);
    while let Some(arg) = args.next() {
        let option = arg.split_once('=');
        let mut path = || {
            let value = match option {
                Some((_, value)) => Some(value.to_owned()),
                None => args.next().filter(|value| !value.starts_with('-')),
            };
            value
                .filter(|v| !v.is_empty())
                .map(PathBuf::from)
                .ok_or_else(invalid)
        };
        match option.map_or(arg.as_str(), |(flag, _)| flag) {
            "-h" | "--help" if option.is_none() => {
                println!("{HELP}");
                return Ok(ExitCode::SUCCESS);
            }
            "--cache" => cache = Some(path()?),
            "--ca-file" => ca = Some(path()?),
            "--write-lock" | "--fetch" | "--offline" if action.is_none() && option.is_none() => {
                action = Some(arg[2..].to_owned());
            }
            _ if !arg.starts_with('-') && manifest.is_none() => manifest = Some(PathBuf::from(arg)),
            _ => return Err(invalid()),
        }
    }
    let result = install(
        &manifest.ok_or_else(invalid)?,
        &cache.ok_or_else(invalid)?,
        action.as_deref().unwrap_or("offline"),
        ca.as_deref(),
    )?;
    println!("{result}");
    Ok(ExitCode::SUCCESS)
}

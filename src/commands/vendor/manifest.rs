//! Resolution is lexical: a disconnected repository must not affect offline use.
use super::{digest, failure, store, Paths, Result};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::Path;

#[derive(Serialize, Deserialize, PartialEq, Clone)]
#[serde(deny_unknown_fields)]
pub(super) struct Source {
    pub git: String,
    pub rev: String,
    pub files: Vec<String>,
    libraries: Paths,
}

pub(super) type Sources = BTreeMap<String, Source>;

#[derive(PartialEq)]
pub(super) struct Spec {
    pub sources: Sources,
    pub bindings: Paths,
}

fn plain(value: &str) -> bool {
    !value.is_empty()
        && value
            .chars()
            .all(|c| !c.is_control() && (c == ' ' || !c.is_whitespace()))
}

fn source_path(path: &str) -> bool {
    path.ends_with(".xum")
        && plain(path)
        && !path.contains([':', '\\'])
        && path.split('/').all(|part| {
            !part.is_empty() && !part.ends_with([' ', '.']) && !part.eq_ignore_ascii_case(".git")
        })
}

fn hex_id(value: &str) -> bool {
    value
        .bytes()
        .all(|c| c.is_ascii_digit() || matches!(c, b'a'..=b'f'))
}

// Permit only simple, credential-free HTTPS URLs or ordinary local directories.
// Compare explicit :443 and mixed-case hosts as one origin.
fn origin(root: &Path, git: &str) -> Result<String> {
    let invalid = || {
        failure(
            "E_VENDOR_ORIGIN",
            "expected a local directory or a simple HTTPS Git URL",
        )
    };
    if let Some(url) = git.strip_prefix("https://") {
        let (server, path) = url.split_once('/').ok_or_else(invalid)?;
        let (host, port) = server.split_once(':').unwrap_or((server, "443"));
        if host.is_empty()
            || !host
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-'))
            || !port.bytes().all(|b| b.is_ascii_digit())
            || path.split('/').any(|s| matches!(s, "" | "." | ".."))
            || !path
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.~/-".contains(&b))
        {
            return Err(invalid());
        }
        let port = port
            .parse::<u16>()
            .ok()
            .filter(|n| *n != 0)
            .ok_or_else(invalid)?;
        return Ok(format!(
            "https://{}:{port}/{path}",
            host.to_ascii_lowercase()
        ));
    }
    if !plain(git)
        || git.contains([':', '\\'])
        || git.starts_with(['-', '~'])
        || git.starts_with("//")
    {
        return Err(invalid());
    }
    Ok(crate::source_key(&root.join(git))
        .to_string_lossy()
        .into_owned())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Manifest {
    version: u32,
    source: Vec<toml::Table>,
}

pub(super) fn load(manifest: &Path) -> Result<Spec> {
    let root = crate::containing_dir(manifest);
    let invalid = |message: String| {
        failure(
            "E_VENDOR_SPEC",
            format!("{}: {message}", manifest.display()),
        )
    };
    let text = fs::read_to_string(manifest).map_err(|e| invalid(e.to_string()))?;
    let data: Manifest = toml::from_str(&text).map_err(|e| invalid(e.to_string()))?;
    if data.version != 1 || data.source.is_empty() {
        return Err(invalid(
            "expected version = 1 and [[source]] entries".into(),
        ));
    }
    let mut sources = Sources::new();
    let mut bindings = Paths::new();
    let mut revisions = Paths::new();
    for mut row in data.source {
        // name becomes the lock key. Decode the remaining table strictly:
        // flattening it would silently discard misspelled source fields.
        let Some(toml::Value::String(name)) = row.remove("name") else {
            return Err(invalid("each source needs a name".into()));
        };
        let mut source: Source = toml::Value::Table(row)
            .try_into()
            .map_err(|e| invalid(format!("{name}: {e}")))?;
        if !name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
            || !name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        {
            return Err(failure(
                "E_VENDOR_PATH",
                format!("invalid source directory: {name:?}"),
            ));
        }
        if !matches!(source.rev.len(), 40 | 64) || !hex_id(&source.rev) {
            return Err(failure(
                "E_VENDOR_REV",
                format!("{name}: expected a full lowercase commit ID"),
            ));
        }
        let key = origin(root, &source.git)?;
        if sources.contains_key(&name)
            || revisions
                .insert(key, source.rev.clone())
                .is_some_and(|r| r != source.rev)
        {
            return Err(failure(
                "E_VENDOR_CONFLICT",
                format!("{name}: duplicate name or conflicting revision"),
            ));
        }
        if source.files.is_empty() || source.libraries.is_empty() {
            return Err(invalid(format!(
                "{name}: expected nonempty files and libraries"
            )));
        }
        source.files.sort();
        let mut names = BTreeSet::new();
        for path in &source.files {
            // Sorting puts every exact parent before its descendants.
            if !source_path(path)
                || !names.insert(path.as_str())
                || path
                    .match_indices('/')
                    .any(|(i, _)| names.contains(&path[..i]))
            {
                return Err(failure(
                    "E_VENDOR_PATH",
                    format!("{name}: unsafe or overlapping .xum path {path:?}"),
                ));
            }
        }
        for (key, entry) in &source.libraries {
            if !xumi::project::valid_library_key(key) {
                return Err(failure(
                    "E_LIBRARY",
                    format!("expected dotted ASCII identifiers, got {key:?}"),
                ));
            }
            if !names.contains(entry.as_str()) {
                return Err(failure(
                    "E_VENDOR_PATH",
                    format!("{name}: missing index in files: {entry}"),
                ));
            }
            if bindings
                .insert(key.clone(), format!("vendor/{name}/{entry}"))
                .is_some()
            {
                return Err(failure(
                    "E_VENDOR_CONFLICT",
                    format!("duplicate library: {key}"),
                ));
            }
        }
        sources.insert(name, source);
    }

    #[derive(Deserialize)]
    struct Project {
        libraries: Paths,
    }
    let library_error = |message: String| failure("E_LIBRARY", format!("xumi.toml: {message}"));
    let text =
        fs::read_to_string(root.join("xumi.toml")).map_err(|e| library_error(e.to_string()))?;
    let project: Project = toml::from_str(&text).map_err(|e| library_error(e.to_string()))?;
    for (key, entry) in &bindings {
        let actual = project.libraries.get(key);
        if actual != Some(entry) {
            return Err(library_error(format!(
                "{key}: expected {entry:?}, got {actual:?}"
            )));
        }
    }
    for (key, entry) in project.libraries {
        if !bindings.contains_key(&key)
            && crate::source_key(&root.join(entry)).starts_with(root.join("vendor"))
        {
            return Err(library_error(format!("{key}: unpinned vendor path")));
        }
    }
    Ok(Spec { sources, bindings })
}

// v1 is sorted, indented ASCII JSON (non-BMP scalars use a surrogate pair).
fn encoded(value: &Value) -> Vec<u8> {
    use std::fmt::Write;
    let mut out = String::new();
    for unit in serde_json::to_string_pretty(value).unwrap().encode_utf16() {
        if unit < 127 {
            out.push(unit as u8 as char);
        } else {
            write!(out, "\\u{unit:04x}").unwrap();
        }
    }
    out.push('\n');
    out.into_bytes()
}

#[derive(Deserialize, PartialEq, Clone)]
pub(super) struct Lock {
    pub sources: Sources,
    pub sha256: Paths,
}

impl Lock {
    pub fn encode(&self) -> Vec<u8> {
        let mut data =
            json!({"format":"xumi-vendor-v1", "sources":self.sources, "sha256":self.sha256});
        data["record_sha256"] = Value::String(digest(&encoded(&data)));
        encoded(&data)
    }

    pub fn read(root: &Path) -> Result<Option<Self>> {
        let path = root.join("vendor.lock");
        let Some(raw) = store::read(&path, "E_VENDOR_LOCK")? else {
            return Ok(None);
        };
        let invalid = || {
            failure(
                "E_VENDOR_LOCK",
                format!("{}: invalid lock or checksum", path.display()),
            )
        };
        let lock: Self = serde_json::from_slice(&raw).map_err(|_| invalid())?;
        let names = lock
            .sources
            .iter()
            .flat_map(|(name, source)| source.files.iter().map(move |p| format!("{name}/{p}")))
            .collect::<BTreeSet<_>>();
        if lock.sha256.is_empty()
            || !names.iter().eq(lock.sha256.keys())
            || lock
                .sha256
                .iter()
                .any(|(file, hash)| !source_path(file) || hash.len() != 64 || !hex_id(hash))
            || lock.encode() != raw
        {
            return Err(invalid());
        }
        Ok(Some(lock))
    }
}

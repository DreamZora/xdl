//! A failure reproducer is data, never a command to run or files to extract.
//! Read the original paths only when explicitly comparing to a live project.
use super::{diagnostic, failure, Request, Snapshot, VERSION};
use serde::{Deserialize, Serialize};
use serde_json::{json, value::RawValue, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::io::{self, Write};
use std::process::ExitCode;
use xumi::project::Project;

const COMPILER: &str = concat!("xumi ", env!("CARGO_PKG_VERSION"));
const COMMAND: [&str; 2] = ["xumi", "--session-v1"];

pub(crate) fn digest(bytes: impl AsRef<[u8]>) -> String {
    hex(&Sha256::digest(bytes))
}

pub(super) fn hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut hex = String::with_capacity(64);
    for byte in bytes {
        write!(hex, "{byte:02x}").unwrap();
    }
    hex
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    path: String,
    text: String,
    sha256: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Bundle {
    version: u32,
    compiler: String,
    command: Vec<String>,
    request: Box<RawValue>,
    files: Vec<Input>,
    #[serde(default)]
    library_candidates: Vec<(String, bool)>,
    diagnostic: Value,
    prefix_sha256: Option<String>,
    manifest_sha256: String,
}

// Hash the canonical request (including overrides and seed) and an ordered
// inventory of logical paths. The file digests cover the original UTF-8 bytes.
fn manifest(request: &Value, files: &[Input], candidates: &[(String, bool)]) -> String {
    let entries: Vec<_> = files.iter().map(|f| (&f.path, &f.sha256)).collect();
    // Preserve the original digest for requests without directory lookups.
    let bytes = if candidates.is_empty() {
        serde_json::to_vec(&(request, entries))
    } else {
        serde_json::to_vec(&(request, entries, candidates))
    };
    digest(bytes.expect("serializable manifest"))
}

pub(super) fn capture(
    req: &Request,
    line: &[u8],
    snapshot: Snapshot,
    diagnostic: &Value,
    prefix_sha256: Option<String>,
) -> Value {
    let request: Value = serde_json::from_slice(line).expect("validated request");
    let stimulus = req.stimulus().cloned().zip(snapshot.stimulus);
    let files: Vec<_> = snapshot
        .sources
        .into_iter()
        .chain(snapshot.timing)
        .chain(
            snapshot
                .images
                .into_iter()
                .map(|(name, text)| (req.images[&name].clone(), text)),
        )
        .chain(stimulus)
        .map(|(path, text)| Input {
            sha256: digest(&text),
            path,
            text,
        })
        .collect();
    let candidates: Vec<_> = snapshot.selection.candidates.into_iter().collect();
    let mut bundle = json!({"version":VERSION,"compiler":COMPILER,"command":COMMAND,
        "request":request,"files":files,"manifest_sha256":manifest(&request,&files,&candidates),
        "diagnostic":diagnostic,"prefix_sha256":prefix_sha256});
    if !candidates.is_empty() {
        bundle["library_candidates"] = json!(candidates);
    }
    bundle
}

pub(crate) fn reproduce(bytes: &[u8], verify: bool) -> Result<Value, Value> {
    let invalid = |msg: &str| failure("E_BUNDLE", msg);
    if bytes.iter().find(|c| !c.is_ascii_whitespace()) != Some(&b'{') {
        return Err(invalid("expected a bundle object"));
    }
    let bundle: Bundle = serde_json::from_slice(bytes).map_err(|e| invalid(&e.to_string()))?;
    if bundle.version != VERSION || bundle.compiler != COMPILER || bundle.command != COMMAND {
        return Err(invalid("incompatible protocol, compiler or command"));
    }
    let bytes = bundle.request.get().as_bytes();
    let req = Request::parse(bytes).map_err(|e| invalid(&e))?;
    let request = serde_json::from_slice(bytes).map_err(|e| invalid(&e.to_string()))?;
    if !req.capture
        || manifest(&request, &bundle.files, &bundle.library_candidates) != bundle.manifest_sha256
    {
        return Err(invalid("changed request or dependency inventory"));
    }
    let mut inputs = BTreeMap::new();
    for input in bundle.files {
        if digest(&input.text) != input.sha256 {
            return Err(failure(
                "E_STALE",
                &format!("changed embedded input {}", input.path),
            ));
        }
        if inputs.insert(input.path, input.text).is_some() {
            return Err(invalid("repeated input"));
        }
    }
    // Walk the same import graph as a live request using only embedded text.
    // Missing, repeated and unreachable files invalidate the closed snapshot.
    let mut check_import = req.import_check();
    // Probe results include negative dependencies, such as the absence of
    // a second candidate. Never re-run filesystem lookup in offline replay.
    let mut candidates = BTreeMap::new();
    for (path, present) in bundle.library_candidates {
        if candidates.insert(path, present).is_some() {
            return Err(invalid("repeated library candidate"));
        }
    }
    let snapshot = Snapshot::load(
        &req,
        |name, _, _| {
            let present = candidates
                .remove(name)
                .ok_or_else(|| invalid("missing library candidate"))?;
            if verify && super::libraries::probe(name).ok() != Some(present) {
                return Err(failure(
                    "E_STALE",
                    &format!("changed library candidate {name}"),
                ));
            }
            Ok(present)
        },
        |kind, name| {
            let text = inputs
                .remove(name)
                .ok_or_else(|| invalid(&format!("missing input {name}")))?;
            if verify {
                check_import(&kind, name).map_err(|e| failure("E_STALE", &e))?;
                if !std::fs::read(name).is_ok_and(|current| current == text.as_bytes()) {
                    return Err(failure(
                        "E_STALE",
                        &format!("missing or changed dependency {name}"),
                    ));
                }
            }
            Ok(text)
        },
    )?;
    if !inputs.is_empty() || !candidates.is_empty() {
        return Err(invalid("unreferenced inputs in bundle"));
    }
    if verify {
        crate::check_source_aliases(&snapshot.sources).map_err(|e| failure("E_STALE", &e))?;
        req.check_image_paths()
            .map_err(|e| failure("E_STALE", &e))?;
    }
    let mut trace = None;
    let error = snapshot
        .execute(
            &mut Project::default(),
            &req,
            Default::default(),
            crate::vectors::Expectations::Check,
            None,
            || trace.insert(super::stream::Prefix::default()),
        )
        .err()
        .ok_or_else(|| invalid("expected an error, got success"))?;
    let actual = diagnostic(&req, error);
    if actual["diagnostic"] != bundle.diagnostic
        || trace.as_ref().map(super::stream::Prefix::hex) != bundle.prefix_sha256
    {
        return Err(invalid("first diagnostic or successful prefix differs"));
    }
    Ok(json!({"version":VERSION,"ok":true,"reproduced":true,"diagnostic":actual["diagnostic"]}))
}

pub fn replay(file: &str, verify: bool) -> io::Result<ExitCode> {
    let result = std::fs::read(file)
        .map_err(|e| failure("E_IO", &format!("{file}: {e}")))
        .and_then(|bytes| reproduce(&bytes, verify));
    let (reply, status) = match result {
        Ok(reply) => (reply, ExitCode::SUCCESS),
        Err(reply) => (reply, ExitCode::FAILURE),
    };
    let mut out = io::stdout().lock();
    writeln!(out, "{reply}")?;
    out.flush()?;
    Ok(status)
}

//! Bundles are inert input snapshots. No path recorded inside a bundle is
//! opened, and no command or external tool can be selected by replay.
use super::{samples, Rules};
use crate::{libraries, DesignArgs};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs::File;
use std::io::Write;
use xdl::project::{Build, Project};

const FORMAT: &str = "xdl-diff-bundle-v1";
const VERSION: &str = env!("CARGO_PKG_VERSION");
type Texts = BTreeMap<String, String>;

pub(super) struct Bindings {
    params: Texts,
    libraries: Texts,
    roots: Vec<String>,
}

impl Bindings {
    pub(super) fn new(args: &DesignArgs) -> Self {
        Self {
            params: args
                .params
                .iter()
                .map(|(k, v)| (k.clone(), v.to_string()))
                .collect(),
            libraries: args.libraries.clone(),
            roots: args.library_roots.clone(),
        }
    }

    fn snapshot(&self, b: &Build, destination: Option<&str>) -> Result<Snapshot, String> {
        let mut sources: Texts = b
            .source_files()
            .map(|(p, s)| (p.to_owned(), s.to_owned()))
            .collect();
        // All loaded modules are already in the snapshot. Resolve only logical
        // names, using membership instead of probing the live filesystem again.
        let present = sources
            .keys()
            .cloned()
            .collect::<std::collections::BTreeSet<_>>();
        let selection = libraries::Selection::load(
            &mut sources,
            &self.libraries,
            &self.roots,
            |name, _, _| Ok(present.contains(name)),
            |name, _, _| Err(format!("E_BUNDLE: missing source {name}")),
        )?;
        if let Some(e) = selection.error {
            return Err(format!("E_BUNDLE: {}", e.message));
        }
        if let Some(dest) = destination {
            for (path, exists) in &selection.candidates {
                if !exists {
                    crate::protect_candidate(path, dest)?;
                }
            }
        }
        Ok(Snapshot {
            top: b.root().design.source.clone(),
            sources,
            params: self.params.clone(),
            images: b.images().clone(),
            timing: b.timing_files().to_vec(),
            libraries: selection.bindings.into_owned(),
        })
    }
}

#[derive(Deserialize, Serialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Snapshot {
    top: String,
    params: Texts,
    sources: Texts,
    images: Texts,
    timing: Vec<(String, String)>,
    libraries: Texts,
}

impl Snapshot {
    fn build(&self) -> Result<Build, String> {
        let params = self
            .params
            .iter()
            .map(|(k, v)| {
                v.parse()
                    .map(|n| (k.clone(), n))
                    .map_err(|_| format!("E_BUNDLE: invalid parameter {k}"))
            })
            .collect::<Result<_, _>>()?;
        let files = self
            .timing
            .iter()
            .map(|(p, s)| (p.as_str(), s.as_str()))
            .collect::<Vec<_>>();
        Project::default()
            .build_with_libraries(
                &self.sources,
                &self.top,
                &params,
                &files,
                &self.images,
                &self.libraries,
            )
            .map_err(|e| format!("E_BUNDLE: {}: {}", e.code, e.message))
    }
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Case {
    old: Snapshot,
    new: Snapshot,
    rules: Rules,
    stimulus: String,
    result: Result<Value, String>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Bundle {
    format: String,
    compiler: String,
    case: Case,
    manifest_sha256: String,
}

fn digest(case: &Case) -> String {
    let bytes = serde_json::to_vec(case).expect("serializable diff inputs");
    format!(
        "{:064x}",
        num_bigint::BigUint::from_bytes_be(&Sha256::digest(bytes))
    )
}

pub(super) fn save(
    path: &str,
    sides: [(&Bindings, &Build); 2],
    rules: &Rules,
    text: String,
    result: &Result<Value, String>,
) -> Result<(), String> {
    let [(a, old), (b, new)] = sides;
    let case = Case {
        old: a.snapshot(old, Some(path))?,
        new: b.snapshot(new, Some(path))?,
        rules: rules.clone(),
        stimulus: text,
        result: result.clone(),
    };
    let bundle = Bundle {
        format: FORMAT.into(),
        compiler: VERSION.into(),
        manifest_sha256: digest(&case),
        case,
    };
    let bytes = serde_json::to_vec(&bundle).expect("serializable diff bundle");
    File::create_new(path)
        .and_then(|mut f| f.write_all(&bytes))
        .map_err(|e| format!("{path}: E_BUNDLE: {e}"))
}

fn read(path: &str) -> Result<Case, String> {
    let bytes = std::fs::read(path).map_err(|e| format!("{path}: E_IO: {e}"))?;
    let bundle: Bundle =
        serde_json::from_slice(&bytes).map_err(|e| format!("{path}: E_BUNDLE: {e}"))?;
    if bundle.format != FORMAT || bundle.compiler != VERSION {
        return Err("E_BUNDLE: incompatible diff bundle or compiler".into());
    }
    if bundle.manifest_sha256 != digest(&bundle.case) {
        return Err("E_BUNDLE: changed diff input, rules or result".into());
    }
    Ok(bundle.case)
}

pub(in crate::diff) fn replay(path: &str) -> Result<Value, String> {
    let case = read(path)?;
    let old = case.old.build()?;
    let new = case.new.build()?;
    let mut report = crate::diff::compare(&old, &new)?;
    let actual = samples::run(&old, &new, &case.rules, case.stimulus.as_bytes());
    if actual != case.result {
        return Err("E_BUNDLE: behavior or first diagnostic did not reproduce".into());
    }
    report["behavior"] = actual.unwrap_or_else(|error| json!({"error":error}));
    report["behavior"]["reproduced"] = json!(true);
    Ok(report)
}

pub(super) fn check_edit(
    path: &str,
    old: &Build,
    new: &Build,
    before: &Bindings,
) -> Result<Value, String> {
    let case = read(path)?;
    if before.snapshot(old, None)? != case.old {
        return Err("E_STALE: old project differs from the recorded baseline".into());
    }
    let mut report = samples::run(old, new, &case.rules, case.stimulus.as_bytes())?;
    report["baseline_verified"] = json!(true);
    Ok(report)
}

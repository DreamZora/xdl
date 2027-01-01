//! Run named, explicit configurations in declaration order. Each root has
//! its own inputs and tests. Elaboration can reuse definitions from the last
//! run, but hardware comparisons always refer to the first configuration.
use super::*;

const HISTORY: &str = "xumi-matrix-history-v1";

fn history(path: Option<&Path>) -> Result<Value> {
    let Some(path) = path else {
        return Ok(Value::Null);
    };
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Value::Null),
        Err(e) => return Err(Error::at("E_CACHE", path, e)),
    };
    let old: Value = serde_json::from_slice(&bytes).map_err(|e| Error::at("E_CACHE", path, e))?;
    if old["format"] != HISTORY || !old["configs"].is_object() {
        return Err(Error::at("E_CACHE", path, "not a project matrix history"));
    }
    Ok(old)
}

// Report field and file names, not just an opaque changed cache key. This
// index is diagnostic only. Reuse itself requires a valid unit cache entry.
fn changes(old: &Value, new: &Value) -> Value {
    let mut causes = json!({});
    for field in ["compiler", "events", "implementation"] {
        if old[field] != new[field] {
            causes[field] = true.into();
        }
    }
    for name in keys(&old["inputs"], &new["inputs"]) {
        let (a, b) = (&old["inputs"][name], &new["inputs"][name]);
        for k in keys(a, b) {
            if a[k] == b[k] {
                continue;
            }
            if k == "sha256" || k == "config" {
                let changed: Vec<_> = keys(&a[k], &b[k])
                    .into_iter()
                    .filter(|s| a[k][*s] != b[k][*s])
                    .collect();
                let label = if k == "sha256" { "files" } else { "config" };
                causes["units"][name][label] = json!(changed);
            } else {
                causes["units"][name][k] = true.into();
            }
        }
    }
    causes
}

fn keys<'a>(a: &'a Value, b: &'a Value) -> BTreeSet<&'a str> {
    [a, b]
        .into_iter()
        .filter_map(Value::as_object)
        .flat_map(|m| m.keys().map(String::as_str))
        .collect()
}

pub(super) fn run(manifest: &manifest::Root, opts: &Options) -> Result<Value> {
    let names: Vec<_> = manifest.names().collect();
    if names.is_empty() {
        return Err(Error::at(
            "E_CONFIG",
            &opts.manifest,
            "--matrix requires at least one [[config]]",
        ));
    }
    let mut batch = build::Session::new()?;
    let path = opts.cache.as_ref().map(|dir| dir.join("matrix.json"));
    let old = history(path.as_deref())?;
    let mut saved = json!({"format":HISTORY,"configs":{}});
    let mut result = json!({"format":"xumi-matrix-v1","baseline":names[0],"order":names,"configs":{},"status":"passed"});
    let mut seen = BTreeMap::new();
    let mut previous = Value::Null;
    for (i, &name) in names.iter().enumerate() {
        let mut check = || -> Result<Value> {
            let ws = Workspace::configured(manifest, &opts.extensions, Some(name))?;
            check_lock(&ws, opts)?;
            let root = ws.root();
            if root.tests.is_empty() {
                return Err(Error::new(
                    "E_CONFIG",
                    "matrix entries require at least one root test",
                ));
            }
            // A single report must never compare different versions of the
            // same shared source, test, image or dependency.
            for (file, hash) in &ws.hashes {
                if seen
                    .insert(file.clone(), hash.clone())
                    .is_some_and(|first| first != *hash)
                {
                    return Err(Error::at(
                        "E_CHANGED",
                        file,
                        "changed between matrix entries",
                    ));
                }
            }
            let inputs = ws.closure(root);
            let mut report = batch.build(&inputs, opts)?;
            let mut record = json!({"manifest":root.manifest,"compiler":batch.identity,"events":opts.events,
                "inputs":inputs.compiler_inputs(true)});
            // A preference change belongs in selection history, not the
            // front-end cache key or the hardware comparison.
            ws.report_implementation(&mut record);
            ws.report_implementation(&mut report);
            report["params"] = json!(root.params);
            report["source"] = json!(relative(root.base(), &root.source));
            report["config"] = name.into();
            if i > 0 {
                report["from_previous"] = changes(&previous, &record);
            }
            let prior = &old["configs"][name];
            if prior["manifest"] == record["manifest"] {
                report["since_last_pass"] = changes(prior, &record);
            }
            previous = record;
            saved["configs"][name] = previous.clone();
            Ok(report)
        };
        result["configs"][name] =
            check().map_err(|e| e.with("config", name).with("completed", json!(names[..i])))?;
    }
    batch.finish(opts, path.as_deref().map(|p| (p, &saved, "E_CACHE")))?;
    Ok(result)
}

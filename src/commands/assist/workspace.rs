//! Convert the checked package closure to a V1 request without granting
//! one package access to its caller's private modules or images.
use super::{error, io_error, source_key, stale};
use crate::commands::project;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

pub(super) struct Workspace {
    manifest: PathBuf,
    module: String,
    files: BTreeMap<PathBuf, String>,
    pub identity: Value,
    pub selection: Value,
    pub images: Value,
}

fn diagnostic(text: String) -> Value {
    serde_json::from_str(&text).expect("native project diagnostic")
}

impl Workspace {
    pub fn resolve(
        request: &mut Value,
        context: bool,
        config: Option<&str>,
    ) -> Result<Option<Self>, Value> {
        let name = Path::new(request["top"].as_str().unwrap());
        if name.extension().is_none_or(|ext| ext != "toml") {
            return Ok(None);
        }
        let manifest = fs::canonicalize(name).map_err(io_error)?;
        let lock = manifest.with_extension("lock");
        let locked = lock.try_exists().map_err(io_error)?;
        let resolved = if context {
            project::plan(&manifest, config, &[], locked)
        } else {
            project::inputs(&manifest, locked)
        }
        .map_err(diagnostic)?;
        let selection = if context {
            json!({"identity":resolved["identity"],"config":resolved["config"],"manifest":manifest})
        } else {
            Value::Null
        };
        let base = manifest.parent().expect("resolved manifest file");
        let design = &resolved["design"];
        if !locked && design["dependencies"] == true {
            return Err(error(
                "E_LOCK",
                format!("{}: missing dependency lock", lock.display()),
            ));
        }
        for key in [
            "top",
            "params",
            "libs",
            "images",
            "timing",
            "libraries",
            "library_roots",
        ] {
            request[key] = design[key].clone();
        }
        let mut images = json!({});
        let mut files = BTreeMap::new();
        for unit in resolved["inputs"].as_object().unwrap().values() {
            for (name, hash) in unit["sha256"].as_object().unwrap() {
                files.insert(
                    source_key(&base.join(name)),
                    hash.as_str().unwrap().to_owned(),
                );
            }
            if let Some(entries) = unit["images"].as_object() {
                for (key, item) in entries {
                    images[key] = item.clone();
                }
            }
        }
        // The project verifier requires byte-for-byte canonical locks.
        let mut identity = json!({"manifest":manifest,"inputs":resolved["inputs"],"locked":locked,"lock":resolved["lock"]});
        if config.is_some() {
            identity["selection"] = selection.clone();
        }
        Ok(Some(Self {
            manifest,
            selection,
            module: design["module"].as_str().unwrap().to_owned(),
            files,
            identity,
            images,
        }))
    }

    pub fn verify_inputs(
        &self,
        sources: &Value,
        images: &Value,
        timing: &Value,
    ) -> Result<(), Value> {
        let verify = |path: &str, sha: &Value| {
            if self.files.get(Path::new(path)).is_some_and(|h| h == sha) {
                Ok(())
            } else {
                Err(stale(&format!(
                    "workspace input changed during resolution: {path}"
                )))
            }
        };
        for file in sources["files"].as_array().unwrap() {
            verify(file["path"].as_str().unwrap(), &file["sha256"])?;
        }
        for image in images.as_object().into_iter().flat_map(|o| o.values()) {
            verify(image["path"].as_str().unwrap(), &image["sha256"])?;
        }
        for (path, sha) in timing.as_object().into_iter().flatten() {
            verify(path, sha)?;
        }
        Ok(())
    }

    pub fn check(&self, ir: &Value) -> Result<(), Value> {
        let top = ir.get("top").unwrap_or(&ir["module"]);
        if top != self.module.as_str() {
            return Err(error(
                "E_TOP",
                format!("expected {}, got {top}", self.module),
            ));
        }
        project::check_configured_boundaries(&self.manifest, self.selection["config"].as_str(), ir)
            .map_err(diagnostic)
    }
}

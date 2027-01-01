//! Keep ordinary V1 compilation, the approved base and its latest preview
//! separate. A request always supplies its whole design and all overrides.
use super::{assess, compiler_identity, review, Config, Draft, Previous};
use crate::DesignArgs;
use serde::Deserialize;
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::PathBuf;
use xumi::project::Project;

#[derive(Default)]
pub(crate) struct Session {
    pub(super) compiler: Option<String>,
    pub(super) snapshot: Option<String>,
    pub(super) inputs: Value,
    pub(super) base: Project,
    pub(super) preview: Option<Project>,
    pub(super) stimuli: review::Stimuli,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Review {
    plan: String,
    path: Option<String>,
    #[serde(default)]
    context: bool,
    config: Option<String>,
    example: Option<String>,
    baseline: Option<String>,
    limit: Option<usize>,
    history: Option<usize>,
    #[serde(default)]
    compact: bool,
    #[serde(default)]
    full: bool,
}

impl Session {
    pub(super) fn identity(&mut self) -> Result<&str, Value> {
        if self.compiler.is_none() {
            self.compiler = Some(compiler_identity()?);
        }
        Ok(self.compiler.as_deref().unwrap())
    }

    pub(super) fn changed(&self, current: &Value) -> Vec<&'static str> {
        ["request", "sources", "inputs", "workspace", "review"]
            .into_iter()
            .filter(|key| self.inputs[*key] != current[*key])
            .collect()
    }

    pub(crate) fn request(
        &mut self,
        review: Review,
        top: String,
        design: DesignArgs,
        buffers: BTreeMap<PathBuf, String>,
    ) -> Result<Value, Value> {
        let invalid = |message| super::error("E_REQUEST", message);
        let mut config = Config::new();
        if top.ends_with(".toml")
            && !(design.params.is_empty()
                && design.libs.is_empty()
                && design.library_roots.is_empty()
                && design.libraries.is_empty()
                && design.images.is_empty()
                && design.timing.is_empty())
        {
            return Err(invalid("use the workspace's own design options"));
        }
        if review.full && buffers.is_empty() {
            return Err(invalid("review.full requires overlays"));
        }
        if !buffers.is_empty() && review.baseline.is_none() {
            return Err(invalid("review.baseline is required for overlays"));
        }
        if !review.context && (review.example.is_some() || review.config.is_some()) {
            return Err(invalid(
                "review.example and review.config require review.context",
            ));
        }
        if review.config.is_some() && !top.ends_with(".toml") {
            return Err(invalid("review.config requires a workspace"));
        }
        config.context = review.context;
        config.config = review.config;
        config.example = review.example;
        config.compact = review.compact || review.context;
        if config.compact {
            config.limit = super::COMPACT_LIMIT;
        }
        if let Some(history) = review.history {
            if !config.compact || history > 32 {
                return Err(invalid(
                    "review.history requires compact and a depth of 0..32",
                ));
            }
            config.history = history;
        }
        if let Some(limit) = review.limit {
            if !(1..=4096).contains(&limit) {
                return Err(invalid("expected review.limit 1..4096"));
            }
            config.limit = limit;
        }
        config.design(top, design);
        config.review = Some(review.plan);
        config.path = review.path;
        config.full = review.full;
        config.baseline = review.baseline.map(Previous::Snapshot);
        for (source, text) in buffers {
            let path = source.into_os_string().into_string().expect("JSON path");
            config.changes.push((path, Draft::Text(text)));
        }
        assess(config, Some(self))
    }
}

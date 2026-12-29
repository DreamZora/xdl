//! Optional verification metadata is diagnostic only. Keep it outside IR and
//! derive instance paths from the current build, never a cached specialization.
use crate::{ir::Design, project::Build, syntax::Module, Span};
use num_bigint::BigUint;
use serde::{ser::SerializeMap, Serialize, Serializer};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

/// One successful specialization outside a module's declared verification set.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ParameterNotice {
    pub code: &'static str,
    pub source: String,
    pub at: Span,
    pub module: String,
    pub instance: String,
    #[serde(serialize_with = "serialize_params")]
    pub parameters: BTreeMap<String, BigUint>,
    pub message: String,
}

fn serialize_params<S: Serializer>(
    params: &BTreeMap<String, BigUint>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    let mut map = serializer.serialize_map(Some(params.len()))?;
    for (name, value) in params {
        map.serialize_entry(name, &crate::dump::integer(value))?;
    }
    map.end()
}

impl fmt::Display for ParameterNotice {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{}:{}:{}: NOTICE {}: {}",
            self.source, self.at.line, self.at.column, self.code, self.message
        )
    }
}

impl ParameterNotice {
    pub(crate) fn new(design: &Design, module: &Module, path: &str) -> Self {
        let covered = module
            .verified
            .iter()
            .map(|group| {
                group
                    .iter()
                    .map(ToString::to_string)
                    .collect::<Vec<_>>()
                    .join(", ")
            })
            .collect::<Vec<_>>()
            .join(" or ");
        // Report logical names and source indices, not internal RTL symbols.
        let name = design.module.replace("$$", ".").replace('$', ".");
        let path = path
            .split('.')
            .map(|part| match part.split_once("$gen$") {
                Some((base, indices)) => format!("{base}[{}]", indices.replace('$', "][")),
                None => part.to_owned(),
            })
            .collect::<Vec<_>>()
            .join(".");
        let parameters = &design.parameters;
        Self {
            code: "N_UNVERIFIED_PARAMS",
            source: design.source.clone(),
            at: module.verified[0][0].at,
            module: name.clone(),
            instance: path.to_owned(),
            parameters: parameters.clone(),
            message: format!("{name} {parameters:?} at {path} is outside declared verification coverage ({covered})"),
        }
    }
}

impl Build {
    pub(crate) fn collect_notices(&self) -> Vec<ParameterNotice> {
        if !self.definitions.values().any(|d| d.unverified) {
            return Vec::new();
        }
        // Traverse the definition DAG once in source order. Only materialize
        // a complete path for a reported specialization, even in deep trees.
        let mut seen = BTreeSet::new();
        let mut path = String::new();
        let mut stack = vec![(self.top.as_str(), self.top.as_str(), 0)];
        let mut notices = Vec::new();
        while let Some((key, name, prefix)) = stack.pop() {
            if !seen.insert(key) {
                continue;
            }
            path.truncate(prefix);
            if prefix != 0 {
                path.push('.');
            }
            path.push_str(name);
            let def = &self.definitions[key];
            if def.unverified {
                notices.push(ParameterNotice::new(&def.design, self.module(key), &path));
            }
            stack.extend(
                def.design
                    .instances
                    .iter()
                    .rev()
                    .map(|call| (call.definition.as_str(), call.name.as_str(), path.len())),
            );
        }
        notices
    }
}

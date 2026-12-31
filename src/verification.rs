//! A specialization's read-only verification program. No monitor owns or
//! modifies hardware nodes. Indices are local to one block; instance paths
//! and bindings are resolved separately at replay.
use crate::project::Build;
use crate::syntax::{Phase, PropertyKind};
use crate::Span;
use num_bigint::BigUint;
use serde::Serialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Serialize)]
pub struct Block {
    pub domain: String,
    pub clock: String,
    pub edge: String,
    pub phase: Phase,
    pub reset: Option<Reset>,
    pub reset_mode: Option<&'static str>,
    pub enable: Option<usize>,
    pub cancel: Option<usize>,
    pub require: Option<usize>,
    pub signals: Vec<Signal>,
    pub expressions: Vec<Node>,
    pub rules: Vec<Rule>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Reset {
    pub signal: String,
    pub active_high: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct Signal {
    pub name: String,
    pub pin: String,
    pub at: Span,
    pub width: usize,
    pub signed: bool,
    pub layout: Option<String>,
    pub history: usize,
}

#[derive(Debug, Clone, Serialize)]
pub struct Rule {
    pub kind: PropertyKind,
    pub name: String,
    pub at: Span,
    pub predicate: usize,
    pub when: Option<usize>,
    pub within: Option<usize>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Node {
    Read {
        signal: usize,
        ago: usize,
    },
    Literal {
        #[serde(serialize_with = "decimal")]
        value: BigUint,
    },
    Not {
        operand: usize,
    },
    Binary {
        operator: String,
        left: usize,
        right: usize,
        sign_bit: Option<usize>,
    },
}

fn decimal<S: serde::Serializer>(n: &BigUint, serializer: S) -> Result<S::Ok, S::Error> {
    serializer.collect_str(n)
}

fn parameters(design: &crate::ir::Design) -> BTreeMap<&str, String> {
    design
        .parameters
        .iter()
        .map(|(k, v)| (k.as_str(), v.to_string()))
        .chain(
            design
                .bool_parameters
                .iter()
                .map(|(k, v)| (k.as_str(), v.to_string())),
        )
        .collect()
}

impl crate::project::Definition {
    /// Checked, read-only rules of this specialization. Each block owns its
    /// expression indices; its monitor history lives outside the hardware IR.
    pub fn verification_blocks(&self) -> &[Block] {
        &self.verification
    }
}

impl Build {
    /// Export checked monitors once per definition, with enough control
    /// wiring to bind each instance without expanding the hardware graph.
    pub fn verification_ir(&self) -> Value {
        let mut definitions = BTreeMap::new();
        for (key, d) in &self.definitions {
            let design = &d.design;
            let instances: Vec<_> = design
                .instances
                .iter()
                .map(|call| {
                    json!({
                        "name": call.name, "definition": call.definition, "at": call.at,
                        "domains": call.domains, "controls": call.controls
                    })
                })
                .collect();
            definitions.insert(key, json!({"source": design.source, "module": design.module,
                "parameters": parameters(design), "instances": instances, "blocks": d.verification}));
        }
        json!({"format": "xumi-verification-v1", "top": self.top, "definitions": definitions})
    }
}

mod monitor;
mod replay;

pub use replay::Sampling;

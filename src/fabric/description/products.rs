//! A single combinational arithmetic lane. Other lanes and mutually exclusive
//! wide modes are sites, with their own resource claims and shared writes.
use super::modes::Arc;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Product {
    a: Vec<String>,
    b: Vec<String>,
    signed_a: bool,
    signed_b: bool,
    output: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pre_add: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    addend: Option<Vec<String>>,
    #[serde(default)]
    pub arcs: Vec<Arc>,
}

/// Shared, exact signature for the description compiler and the word mapper.
/// Pre-add wraps at A's width, then each operand gets its own interpretation.
/// The post-add wraps at the full product width. No implicit registers.
pub(in crate::fabric) struct Shape {
    pub a: usize,
    pub b: usize,
    pub signed_a: bool,
    pub signed_b: bool,
    pub pre_add: bool,
    pub addend: bool,
}

impl Shape {
    pub fn kind(&self) -> String {
        let sign = |signed| if signed { 's' } else { 'u' };
        format!(
            "product:{}{}x{}{}{}{}",
            sign(self.signed_a),
            self.a,
            sign(self.signed_b),
            self.b,
            if self.pre_add { "+pre" } else { "" },
            if self.addend { "+post" } else { "" }
        )
    }
}

impl Product {
    pub fn bind(&self, ports: &mut BTreeMap<String, String>) -> Result<String, String> {
        let a = self.a.len();
        let b = self.b.len();
        if a == 0 || b == 0 {
            return Err("product requires nonempty a and b operands".into());
        }
        let width = a + b;
        for (field, pins, expected) in [
            ("output", Some(&self.output), width),
            ("pre_add", self.pre_add.as_ref(), a),
            ("addend", self.addend.as_ref(), width),
        ] {
            if let Some(actual) = pins.map(Vec::len).filter(|&n| n != expected) {
                return Err(format!(
                    "product {field}: expected {expected} pins, got {actual}"
                ));
            }
        }
        for (prefix, pins) in [
            ("A", Some(&self.a)),
            ("B", Some(&self.b)),
            ("D", self.pre_add.as_ref()),
            ("C", self.addend.as_ref()),
            ("Q", Some(&self.output)),
        ] {
            for (i, name) in pins.into_iter().flatten().enumerate() {
                ports.insert(format!("{prefix}{i}"), name.clone());
            }
        }
        Ok(Shape {
            a,
            b,
            signed_a: self.signed_a,
            signed_b: self.signed_b,
            pre_add: self.pre_add.is_some(),
            addend: self.addend.is_some(),
        }
        .kind())
    }
}

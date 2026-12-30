//! Module value arguments retain their kind across specialization and replay.
//! Design::parameters remains the numeric API used by clock and width clients.
use crate::ir::Design;
use num_bigint::BigUint;
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use std::{collections::BTreeMap, fmt, str::FromStr};

#[derive(Clone, PartialEq, Eq)]
pub enum Parameter {
    Natural(BigUint),
    Bool(bool),
}

pub type Parameters = BTreeMap<String, Parameter>;

impl From<u32> for Parameter {
    fn from(n: u32) -> Self {
        Self::Natural(n.into())
    }
}

impl fmt::Display for Parameter {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Bool(b) => fmt::Display::fmt(b, f),
            Self::Natural(n) => fmt::Display::fmt(n, f),
        }
    }
}

impl fmt::Debug for Parameter {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Display::fmt(self, f)
    }
}

impl FromStr for Parameter {
    type Err = &'static str;

    fn from_str(text: &str) -> Result<Self, Self::Err> {
        match text {
            "true" => Ok(Self::Bool(true)),
            "false" => Ok(Self::Bool(false)),
            s if !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit()) => {
                Ok(Self::Natural(s.parse().expect("decimal digits")))
            }
            _ => Err("expected a natural number or bool"),
        }
    }
}

impl Serialize for Parameter {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        match self {
            Self::Natural(n) => crate::dump::integer(n).serialize(serializer),
            Self::Bool(b) => serializer.serialize_bool(*b),
        }
    }
}

// TOML manifests have a machine-sized integer syntax. The JSON session
// decodes raw parameter tokens with FromStr to retain arbitrary precision.
impl<'de> Deserialize<'de> for Parameter {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Self, D::Error> {
        #[derive(Deserialize)]
        #[serde(untagged)]
        enum Scalar {
            Number(u64),
            Flag(bool),
        }
        Ok(match Scalar::deserialize(d)? {
            Scalar::Number(n) => Self::Natural(n.into()),
            Scalar::Flag(b) => Self::Bool(b),
        })
    }
}

pub(crate) fn numeric(values: &BTreeMap<String, BigUint>) -> Parameters {
    values
        .iter()
        .map(|(k, v)| (k.clone(), Parameter::Natural(v.clone())))
        .collect()
}

impl Design {
    pub fn parameter_values(&self) -> Parameters {
        let mut values = numeric(&self.parameters);
        values.extend(
            self.bool_parameters
                .iter()
                .map(|(k, b)| (k.clone(), Parameter::Bool(*b))),
        );
        values
    }

    pub fn same_parameters(&self, other: &Self) -> bool {
        self.parameters == other.parameters && self.bool_parameters == other.bool_parameters
    }

    pub(crate) fn matches_parameters(&self, args: &Parameters) -> bool {
        args.len() == self.parameters.len() + self.bool_parameters.len()
            && args.iter().all(|(k, v)| match v {
                Parameter::Natural(n) => self.parameters.get(k) == Some(n),
                Parameter::Bool(b) => self.bool_parameters.get(k) == Some(b),
            })
    }
}

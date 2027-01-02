//! A combinational segment with an explicit carry source and optional exit.
//! Width and signal roles determine interchangeability, not the site name.
use super::modes::Arc;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Adder {
    a: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    b: Option<Vec<String>>,
    sum: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    initial: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    carry_in: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    carry_out: Option<String>,
    #[serde(default)]
    pub arcs: Vec<Arc>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(in crate::fabric) struct Shape {
    pub width: usize,
    pub pair: bool,
    pub initial: Option<bool>,
    pub output: bool,
}

impl Shape {
    pub fn kind(self) -> String {
        let inputs = if self.pair { "ab" } else { "a" };
        let carry = match self.initial {
            Some(false) => "0",
            Some(true) => "1",
            None => "in",
        };
        let exit = if self.output { "out" } else { "sum" };
        format!("adder:{}:{inputs}:{carry}:{exit}", self.width)
    }

    pub fn parse(kind: &str) -> Option<Self> {
        let mut tokens = kind.strip_prefix("adder:")?.split(':');
        let width = tokens.next()?.parse().ok()?;
        let pair = match tokens.next()? {
            "a" => false,
            "ab" => true,
            _ => return None,
        };
        let initial = match tokens.next()? {
            "in" => None,
            "0" => Some(false),
            "1" => Some(true),
            _ => return None,
        };
        let output = match tokens.next()? {
            "out" => true,
            "sum" => false,
            _ => return None,
        };
        (tokens.next().is_none() && width != 0).then_some(Self {
            width,
            pair,
            initial,
            output,
        })
    }

    pub fn validate(self, site: &crate::fabric::Site) -> bool {
        let inputs = if self.pair { 2 } else { 1 };
        let extras = usize::from(self.initial.is_none()) + usize::from(self.output);
        let pins = &site.pins;
        site.params.is_empty()
            && self.kind() == site.kind
            && self
                .width
                .checked_mul(inputs + 1)
                .and_then(|count| count.checked_add(extras))
                == Some(pins.len())
            && pins.contains_key("CI") == self.initial.is_none()
            && pins.contains_key("QCO") == self.output
            && (0..self.width).all(|i| {
                pins.contains_key(&format!("A{i}"))
                    && pins.contains_key(&format!("Q{i}"))
                    && (!self.pair || pins.contains_key(&format!("B{i}")))
            })
    }
}

impl Adder {
    pub fn bind(&self, ports: &mut BTreeMap<String, String>) -> Result<String, String> {
        let width = self.a.len();
        if width == 0
            || self.sum.len() != width
            || self.b.as_ref().is_some_and(|b| b.len() != width)
        {
            return Err("adder requires nonempty a and equal widths for a, b and sum".into());
        }
        if self.initial.is_some() == self.carry_in.is_some() {
            return Err("adder requires exactly one of initial or carry_in".into());
        }
        for (prefix, pins) in [
            ("A", Some(&self.a)),
            ("B", self.b.as_ref()),
            ("Q", Some(&self.sum)),
        ] {
            for (i, pin) in pins.into_iter().flatten().enumerate() {
                ports.insert(format!("{prefix}{i}"), pin.clone());
            }
        }
        if let Some(pin) = &self.carry_in {
            ports.insert("CI".into(), pin.clone());
        }
        if let Some(pin) = &self.carry_out {
            ports.insert("QCO".into(), pin.clone());
        }
        Ok(Shape {
            width,
            pair: self.b.is_some(),
            initial: self.initial,
            output: self.carry_out.is_some(),
        }
        .kind())
    }
}

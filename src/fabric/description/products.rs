//! A single arithmetic lane. Other lanes and mutually exclusive
//! wide modes are sites, with their own resource claims and shared writes.
use super::modes::Arc;
use crate::fabric::{Graph, Site};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Register {
    clock: String,
    enable: String,
    clear: String,
    edge: String,
    priority: String,
    feedback: bool,
}

#[derive(Clone, Copy, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(in crate::fabric) enum Cascade {
    DirectOut,
    DirectIn,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Product {
    a: Vec<String>,
    b: Vec<String>,
    signed_a: bool,
    signed_b: bool,
    output: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    low_bits: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pre_add: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    addend: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    register: Option<Register>,
    #[serde(skip_serializing_if = "Option::is_none")]
    cascade: Option<Cascade>,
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
    pub low_bits: Option<usize>,
    pub pre_add: bool,
    pub addend: bool,
    /// None: bypass. Some(false): register. Some(true): accumulate.
    pub feedback: Option<bool>,
    pub cascade: Option<Cascade>,
}

impl Shape {
    pub fn kind(&self) -> String {
        let sign = |signed| if signed { 's' } else { 'u' };
        let mut kind = format!(
            "{}product:{}{}x{}{}{}{}{}{}",
            if self.feedback.is_some() {
                "clocked_"
            } else {
                ""
            },
            sign(self.signed_a),
            self.a,
            sign(self.signed_b),
            self.b,
            if self.pre_add { "+pre" } else { "" },
            if self.addend { "+post" } else { "" },
            if self.feedback == Some(true) {
                "+feedback"
            } else {
                ""
            },
            match self.cascade {
                Some(Cascade::DirectIn) => "+direct_in",
                Some(Cascade::DirectOut) => "+direct_out",
                None => "",
            }
        );
        if let Some(width) = self.low_bits {
            kind.push_str(&format!("+low{width}"));
        }
        kind
    }
}

impl Product {
    pub fn clocked(&self) -> bool {
        self.register.is_some()
    }

    pub fn bind(&self, ports: &mut BTreeMap<String, String>) -> Result<String, String> {
        let a = self.a.len();
        let b = self.b.len();
        if a == 0 || b == 0 {
            return Err("product requires nonempty a and b operands".into());
        }
        let width = a + b;
        if let Some(n) = self.low_bits {
            if n == 0 || n >= width {
                return Err(format!("product low_bits: expected 1..{width}, got {n}"));
            }
            if self.pre_add.is_some()
                || self.addend.is_some()
                || self.clocked()
                || self.cascade.is_some()
            {
                return Err("low_bits requires a plain combinational product".into());
            }
        }
        if self.cascade == Some(Cascade::DirectIn) && self.addend.is_none() {
            return Err("direct_in requires a full-width addend".into());
        }
        if self.cascade == Some(Cascade::DirectOut) && (self.clocked() || self.addend.is_some()) {
            return Err("direct_out requires a combinational product without an addend".into());
        }
        if let Some(r) = &self.register {
            if r.edge != "rising" || r.priority != "clear" {
                return Err("product register requires edge=rising and priority=clear".into());
            }
            ports.insert("CLK".into(), r.clock.clone());
            ports.insert("EN".into(), r.enable.clone());
            ports.insert("CLEAR".into(), r.clear.clone());
        }
        for (field, pins, expected) in [
            ("output", Some(&self.output), self.low_bits.unwrap_or(width)),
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
            low_bits: self.low_bits,
            pre_add: self.pre_add.is_some(),
            addend: self.addend.is_some(),
            feedback: self.register.as_ref().map(|r| r.feedback),
            cascade: self.cascade,
        }
        .kind())
    }
}

// A mode can explicitly reserve a whole bus for a point-to-point cascade.
// In this case each wire is one conductor, not a programmable path. Several
// mutually exclusive site modes can describe the same end of a bus.
pub(super) fn validate_links(sites: &[Site], graph: &Graph) -> Result<(), String> {
    let endpoint = |site: &Site| {
        if site.kind.ends_with("+direct_out") {
            Some('Q')
        } else if site.kind.ends_with("+direct_in") {
            Some('C')
        } else {
            None
        }
    };
    let mut buses = BTreeMap::new();
    for site in sites {
        let Some(prefix) = endpoint(site) else {
            continue;
        };
        let width = site
            .pins
            .keys()
            .filter(|name| name.starts_with('Q'))
            .count();
        let word: Vec<_> = (0..width)
            .map(|i| site.pins[&format!("{prefix}{i}")])
            .collect();
        let ends = buses.entry(word).or_insert([None, None]);
        ends[usize::from(prefix == 'C')] = Some(site.name.as_str());
    }
    if buses.is_empty() {
        return Ok(());
    }
    let mut private = HashSet::new();
    for (word, [source, sink]) in buses {
        if source.is_none() || sink.is_none() {
            return Err(format!(
                "{}: direct cascade requires matching Q and C wires in bit order",
                source.or(sink).unwrap()
            ));
        }
        for wire in word {
            if !private.insert(wire) {
                return Err(format!("direct cascade aliases wire {wire}"));
            }
        }
    }
    for site in sites {
        for (pin, wire) in &site.pins {
            if private.contains(wire)
                && !endpoint(site).is_some_and(|p| {
                    pin.strip_prefix(p)
                        .is_some_and(|i| i.parse::<usize>().is_ok())
                })
            {
                return Err(format!(
                    "{}.{pin}: ordinary pin on direct cascade wire {wire}",
                    site.name
                ));
            }
        }
    }
    for (from, edges) in graph.edges.iter().enumerate() {
        for edge in edges {
            if private.contains(&(from as u32)) || private.contains(&edge.to) {
                return Err(format!(
                    "switch {from} -> {} touches direct cascade",
                    edge.to
                ));
            }
        }
    }
    Ok(())
}

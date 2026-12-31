//! Resolve an external layout once, before expanding repeated leaves.
use super::{wiring, Document};
use serde::Serialize;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Serialize)]
pub(super) struct Member {
    pub path: String,
    pin: String,
    #[serde(rename = "type")]
    pub kind: String,
    low: usize,
    high: usize,
    pub origins: Vec<String>,
}

impl Member {
    pub fn width(&self) -> usize {
        self.high - self.low + 1
    }
}

#[derive(Serialize)]
struct Record {
    width: usize,
    members: Vec<Member>,
}

fn primitive(kind: &str) -> Option<usize> {
    if kind == "bit" {
        return Some(1);
    }
    let n = kind
        .strip_prefix("uint[")
        .or_else(|| kind.strip_prefix("sint["))?
        .strip_suffix(']')?;
    if n.len() > 4 || n.starts_with('0') || !n.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    n.parse().ok()
}

const MAX_DEPTH: usize = 64;

fn flatten<'a>(
    root: &str,
    records: &'a Map<String, Value>,
    name: &'a str,
    cache: &mut BTreeMap<&'a str, Record>,
    trail: &mut Vec<&'a str>,
) -> Result<(), String> {
    let at = format!("{root}#/records/{name}");
    if trail.contains(&name) {
        return Err(format!(
            "{at}: recursive record {} -> {name}",
            trail.join(" -> ")
        ));
    }
    if trail.len() >= MAX_DEPTH {
        return Err(format!("{at}: record nesting exceeds {MAX_DEPTH} levels"));
    }
    if cache.contains_key(name) {
        return Ok(());
    }
    let spec = &records[name];
    let rows = spec["fields"]
        .as_array()
        .filter(|_| {
            spec.as_object()
                .is_some_and(|o| o.len() == 2 && o.contains_key("width"))
        })
        .ok_or_else(|| format!("{at}: expected width and fields"))?;
    let mut groups = Vec::new();
    let mut sizes = Vec::new();
    trail.push(name);
    for (index, row) in rows.iter().enumerate() {
        let loc = format!("{at}/fields/{index}");
        let parts = row
            .as_array()
            .filter(|r| matches!(r.len(), 3 | 4))
            .ok_or_else(|| format!("{loc}: expected [name, low, type, count?]"))?;
        let kind = parts[2]
            .as_str()
            .ok_or_else(|| format!("{loc}: expected a type name"))?;
        let repeat = match parts.get(3) {
            None => None,
            Some(v) => Some(
                v.as_u64()
                    .filter(|n| (1..=4096).contains(n))
                    .ok_or_else(|| format!("{loc}: expected count 1..4096"))?
                    as usize,
            ),
        };
        let size = if records.contains_key(kind) {
            flatten(root, records, kind, cache, trail)?;
            cache[kind].width
        } else {
            primitive(kind).ok_or_else(|| format!("{loc}: unknown data type {kind:?}"))?
        };
        sizes.push(json!([parts[0], parts[1], size * repeat.unwrap_or(1)]));
        groups.push((kind, size, repeat));
    }
    trail.pop();

    // Even a count of 1 introduces [0]. Validate the whole width first so an
    // oversized hierarchy cannot allocate a product of nested repeat counts.
    let fields = wiring::layout(&json!({"width":spec["width"],"fields":sizes}), &at)?;
    let width = fields[0].word_width;
    let mut members = Vec::new();
    let mut pins = BTreeSet::new();
    for (field, (kind, size, repeat)) in fields.iter().zip(groups) {
        let mut leaf = |path: String, kind: &str, low: usize, width: usize, origins: &[String]| {
            if origins.len() >= MAX_DEPTH {
                return Err(format!(
                    "{}: record nesting exceeds {MAX_DEPTH} levels",
                    field.origin
                ));
            }
            let pin = path.replace(['.', '['], "_").replace(']', "");
            if !pins.insert(pin.clone()) {
                return Err(format!("{}: ambiguous flat pin {pin}", field.origin));
            }
            members.push(Member {
                path,
                pin,
                kind: kind.to_owned(),
                low,
                high: low + width - 1,
                origins: std::iter::once(&field.origin)
                    .chain(origins)
                    .cloned()
                    .collect(),
            });
            Ok(())
        };
        for i in 0..repeat.unwrap_or(1) {
            let prefix = if repeat.is_some() {
                format!("{}[{i}]", field.name)
            } else {
                field.name.clone()
            };
            let low = field.low + i * size;
            if let Some(child) = cache.get(kind) {
                for m in &child.members {
                    leaf(
                        format!("{prefix}.{}", m.path),
                        &m.kind,
                        low + m.low,
                        m.width(),
                        &m.origins,
                    )?;
                }
            } else {
                leaf(prefix, kind, low, size, &[])?;
            }
        }
    }
    cache.insert(name, Record { width, members });
    Ok(())
}

pub(super) struct Catalog<'a> {
    pub document: &'a Document<'a>,
    records: BTreeMap<&'a str, Record>,
    interfaces: BTreeMap<&'a str, &'a Value>,
}

impl<'a> Catalog<'a> {
    pub fn new(document: &'a Document<'a>) -> Result<Self, String> {
        let data = &document.data;
        let root = document.path;
        let declarations = data["records"]
            .as_object()
            .filter(|defs| {
                !defs.is_empty()
                    && data
                        .as_object()
                        .unwrap()
                        .keys()
                        .all(|key| matches!(key.as_str(), "records" | "interfaces"))
            })
            .ok_or_else(|| format!("{root}: expected records and optional interfaces"))?;
        let mut records = BTreeMap::new();
        for name in declarations.keys() {
            if !wiring::identifier(name) || matches!(name.as_str(), "bit" | "uint") {
                return Err(format!("{root}: bad record name {name:?}"));
            }
        }
        for name in declarations.keys() {
            flatten(root, declarations, name, &mut records, &mut Vec::new())?;
        }
        let mut catalog = Self {
            document,
            records,
            interfaces: BTreeMap::new(),
        };
        if let Some(specs) = data.get("interfaces") {
            for (name, spec) in specs
                .as_object()
                .ok_or_else(|| format!("{root}: expected interfaces object"))?
            {
                let loc = format!("{root}#/interfaces/{name}");
                let directions = spec
                    .as_object()
                    .filter(|o| {
                        wiring::identifier(name)
                            && o.contains_key("forward")
                            && o.keys()
                                .all(|d| matches!(d.as_str(), "forward" | "reverse"))
                    })
                    .ok_or_else(|| format!("{loc}: expected forward and optional reverse"))?;
                let mut seen = BTreeSet::new();
                for value in directions.values() {
                    let record = value
                        .as_str()
                        .and_then(|s| catalog.records.get(s))
                        .ok_or_else(|| format!("{loc}: unknown record {value}"))?;
                    for member in &record.members {
                        if !seen.insert(&member.path) {
                            return Err(format!(
                                "{loc}: field has two directions: {}",
                                member.path
                            ));
                        }
                    }
                }
                catalog.interfaces.insert(name, spec);
            }
        }
        Ok(catalog)
    }

    pub fn has_interface(&self, name: &str) -> bool {
        self.interfaces.contains_key(name)
    }

    pub fn members(&self, name: &str) -> impl Iterator<Item = (&'static str, &Member)> {
        let spec = self.interfaces[name];
        ["forward", "reverse"]
            .into_iter()
            .filter_map(|direction| {
                let record = spec[direction].as_str()?;
                Some(
                    self.records[record]
                        .members
                        .iter()
                        .map(move |m| (direction, m)),
                )
            })
            .flatten()
    }

    pub fn public(&self) -> Value {
        let mut interfaces = Map::new();
        for (&name, spec) in &self.interfaces {
            let members = self
                .members(name)
                .map(|(direction, m)| {
                    let mut value = json!(m);
                    value["direction"] = direction.into();
                    value
                })
                .collect::<Vec<_>>();
            interfaces.insert(
                name.into(),
                json!({"records":spec,"members":members,
                "origin":format!("{}#/interfaces/{name}",self.document.path)}),
            );
        }
        json!({"format":"xumi-records-v1","source":self.document.path,"sha256":self.document.digest(),
               "records":self.records,"interfaces":interfaces})
    }

    pub fn codec(&self, name: &str) -> Result<String, String> {
        let record = self
            .records
            .get(name)
            .ok_or_else(|| format!("{}: unknown record {name}", self.document.path))?;
        let fields = record
            .members
            .iter()
            .map(|m| wiring::Field {
                name: m.pin.clone(),
                low: m.low,
                width: m.width(),
                word_width: record.width,
                origin: format!("{} {}", m.path, m.origins.join(" -> ")),
            })
            .collect::<Vec<_>>();
        let types = record
            .members
            .iter()
            .map(|m| m.kind.clone())
            .collect::<Vec<_>>();
        wiring::generate(name, &fields, Some(&types))
    }
}

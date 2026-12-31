//! A plan describes logical fields. The independently supplied intent and
//! the compiled caller must agree on the physical source of every input.
use super::{catalog::Member, wiring, Catalog, DesignArgs, Document};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

struct View<'a> {
    side: &'a str,
    interface: &'a str,
    definition: &'a str,
    pins: BTreeMap<&'a str, &'a str>,
}

impl<'a> View<'a> {
    fn parse(catalog: &Catalog, spec: &'a Value, at: &str) -> Result<Self, String> {
        let keys = ["interface", "side", "definition", "pins"];
        if !spec
            .as_object()
            .is_some_and(|o| o.len() == keys.len() && keys.iter().all(|k| o.contains_key(*k)))
        {
            return Err(format!("{at}: expected {keys:?}"));
        }
        let interface = spec["interface"]
            .as_str()
            .filter(|s| catalog.has_interface(s))
            .ok_or_else(|| format!("{at}: unknown interface {}", spec["interface"]))?;
        let side = spec["side"]
            .as_str()
            .filter(|s| matches!(*s, "left" | "right"))
            .ok_or_else(|| format!("{at}: expected left or right"))?;
        let definition = spec["definition"]
            .as_str()
            .filter(|s| !s.is_empty())
            .ok_or_else(|| format!("{at}: missing specialized definition"))?;
        let fields = spec["pins"]
            .as_object()
            .ok_or_else(|| format!("{at}: expected a field to pin map"))?;
        let expected = catalog
            .members(interface)
            .map(|(_, m)| &m.path)
            .collect::<BTreeSet<_>>();
        let actual = fields.keys().collect::<BTreeSet<_>>();
        if expected != actual {
            let diff = expected.symmetric_difference(&actual).collect::<Vec<_>>();
            return Err(format!("{at}: missing or extra fields {diff:?}"));
        }
        let mut pins = BTreeMap::new();
        let mut used = BTreeSet::new();
        for (path, name) in fields {
            let pin = name
                .as_str()
                .filter(|s| wiring::identifier(s))
                .ok_or_else(|| format!("{at}/pins/{path}: expected pin names"))?;
            if !used.insert(pin) {
                return Err(format!("{at}: aliased pins: {pin}"));
            }
            pins.insert(path.as_str(), pin);
        }
        Ok(Self {
            side,
            interface,
            definition,
            pins,
        })
    }
}

struct Wire<'a> {
    interface: &'a str,
    origin: String,
    direction: &'static str,
    field: &'a Member,
    source: String,
    target: String,
}

pub(super) struct Plan<'a> {
    catalog: &'a Catalog<'a>,
    spec: &'a Document<'a>,
    top: &'a str,
    instances: BTreeMap<String, &'a str>,
    wires: Vec<Wire<'a>>,
}

impl<'a> Plan<'a> {
    pub fn new(catalog: &'a Catalog, spec: &'a Document) -> Result<Self, String> {
        let data = &spec.data;
        let invalid = || format!("{}: expected top, views and nonempty links", spec.path);
        let top = data["top"]
            .as_str()
            .filter(|s| wiring::identifier(s))
            .ok_or_else(invalid)?;
        let links = data["links"]
            .as_array()
            .filter(|l| !l.is_empty() && data.as_object().unwrap().len() == 3)
            .ok_or_else(invalid)?;
        let mut views = BTreeMap::new();
        for (name, entry) in data["views"].as_object().ok_or_else(invalid)? {
            if !wiring::identifier(name) {
                return Err(format!("{}: bad view name {name:?}", spec.path));
            }
            let view = View::parse(catalog, entry, &format!("{}#/views/{name}", spec.path))?;
            views.insert(name.as_str(), view);
        }
        let mut instances = BTreeMap::new();
        let mut endpoint = |value: &'a Value, side: &str, at: &str| {
            let (site, view_name) = value
                .as_str()
                .and_then(|s| s.split_once('.'))
                .filter(|(site, _)| wiring::identifier(site))
                .ok_or_else(|| format!("{at}: bad endpoint {value}"))?;
            let view = views
                .get(view_name)
                .ok_or_else(|| format!("{at}: bad endpoint {value}"))?;
            if view.side != side {
                return Err(format!(
                    "{at}: {site}.{view_name} must be on the {}",
                    view.side
                ));
            }
            let previous = instances.insert(format!("{top}.{site}"), view.definition);
            if previous.is_some_and(|name| name != view.definition) {
                return Err(format!("{at}: conflicting definitions for {site}"));
            }
            Ok((site, view))
        };
        let mut wires = Vec::new();
        let mut driven = BTreeSet::new();
        for (index, pair) in links.iter().enumerate() {
            let at = format!("{}#/links/{index}", spec.path);
            let pair = pair
                .as_array()
                .filter(|p| p.len() == 2)
                .ok_or_else(|| format!("{at}: expected [left, right]"))?;
            let (left, l) = endpoint(&pair[0], "left", &at)?;
            let (right, r) = endpoint(&pair[1], "right", &at)?;
            let interface = l.interface;
            if interface != r.interface {
                return Err(format!(
                    "{at}: different interfaces {interface} and {}",
                    r.interface
                ));
            }
            for (direction, field) in catalog.members(interface) {
                let mut source = format!("{left}.{}", l.pins[field.path.as_str()]);
                let mut target = format!("{right}.{}", r.pins[field.path.as_str()]);
                if direction == "reverse" {
                    std::mem::swap(&mut source, &mut target);
                }
                if !driven.insert(target.clone()) {
                    return Err(format!("{at}: duplicate driver for {target}"));
                }
                wires.push(Wire {
                    interface,
                    origin: at.clone(),
                    direction,
                    field,
                    source,
                    target,
                });
            }
        }
        Ok(Self {
            catalog,
            spec,
            top,
            instances,
            wires,
        })
    }

    pub fn render(&self, text: &str) -> Result<String, String> {
        let mut slots = BTreeMap::<_, Vec<_>>::new();
        for wire in &self.wires {
            let (site, pin) = wire.target.split_once('.').unwrap();
            let comment = wiring::quote(&format!(
                "{} {}.{} {}",
                wire.origin,
                wire.interface,
                wire.field.path,
                wire.field.origins.last().unwrap()
            ));
            slots
                .entry(site)
                .or_default()
                .push((comment, format!("{pin} = {}", wire.source)));
        }
        // Parse only source markers, never braces in an inserted file name.
        let mut rest = text;
        let mut result = String::new();
        let unused = || format!("{}: unused input slot", self.spec.path);
        while let Some((prefix, suffix)) = rest.split_once("{{") {
            if prefix.contains("}}") {
                return Err(unused());
            }
            result.push_str(prefix);
            let (site, tail) = suffix.split_once("}}").ok_or_else(unused)?;
            let args = slots
                .remove(site)
                .ok_or_else(|| format!("{site}: unused or duplicate input slot"))?;
            let indent = result.rsplit('\n').next().unwrap().chars().count();
            let newline = format!("\n{}", " ".repeat(indent));
            for (i, (comment, argument)) in args.into_iter().enumerate() {
                if i > 0 {
                    result.push(',');
                    result.push_str(&newline);
                }
                result.push_str("// ");
                result.push_str(&comment);
                result.push_str(&newline);
                result.push_str(&argument);
            }
            rest = tail;
        }
        if let Some(site) = slots.keys().next() {
            return Err(format!("{site}: expected exactly one input slot"));
        }
        if rest.contains("}}") {
            return Err(unused());
        }
        result.push_str(rest);
        Ok(result)
    }

    pub fn check(
        &self,
        source: &str,
        expanded: Option<String>,
        intent: &Document,
        design: DesignArgs,
    ) -> Result<(Value, Vec<String>), String> {
        let top = self.top;
        if intent.data["top"] != top || !intent.data["checks"].is_object() {
            return Err(format!(
                "{}: expected independent checks for {top}",
                intent.path
            ));
        }
        let (ir, mapping, notices) = wiring::exports(source, expanded.as_deref(), design)?;
        if ir["top"] != top {
            return Err(format!("{source}: expected project {top}"));
        }
        let mut checks = Map::new();
        let mut members = Map::new();
        for wire in &self.wires {
            let field = wire.field;
            let label = format!(
                "{} {}.{} ({} -> {}) from {}",
                wire.origin,
                wire.interface,
                field.path,
                wire.source,
                wire.target,
                field.origins.join(" -> ")
            );
            for (role, pin) in [("output", &wire.source), ("input", &wire.target)] {
                let (site, name) = pin.split_once('.').unwrap();
                let path = format!("{top}.{site}");
                let expected = self.instances[&path];
                let actual = &mapping["paths"][&path];
                if actual != expected {
                    return Err(format!("{label}: {path} expected {expected}, got {actual}"));
                }
                let unit = &ir["definitions"][expected];
                let formal = &unit["signature"][format!("{role}s")][name];
                if formal.is_null() {
                    return Err(format!("{label}: missing {role} {pin} in {expected}"));
                }
                let kind = unit["signals"][name]["port_role"].as_str().unwrap();
                if kind != "data" || formal["type"] != field.kind {
                    let pos = wiring::location(unit, &formal["at"]);
                    let ty = formal["type"].as_str().unwrap();
                    return Err(format!(
                        "{label}: {pin} at {pos} expected data {}, got {kind} {ty}",
                        field.kind
                    ));
                }
                // A named layout is lowered to uint[width] in the physical
                // signature. Only an actual word is a legal external leaf.
                if let Some(layout) = formal.get("layout") {
                    if layout["type"] != field.kind {
                        let pos = wiring::location(unit, &formal["at"]);
                        return Err(format!(
                            "{label}: {pin} at {pos} expected data {}, got named layout {}",
                            field.kind, layout["name"]
                        ));
                    }
                }
                let key = format!("{top}.{pin}");
                let rule = if role == "input" {
                    let rule = json!([role, field.width(), wire.source]);
                    let wanted = intent.data["checks"].get(&key).ok_or_else(|| {
                        format!(
                            "{label}: {} missing independent check for {key}",
                            intent.path
                        )
                    })?;
                    if wanted != &rule {
                        return Err(format!(
                            "{label}: {}#/checks/{key} expected {wanted}, plan has {rule}",
                            intent.path
                        ));
                    }
                    rule
                } else {
                    json!([role, field.width()])
                };
                checks.insert(key, rule);
            }
            if expanded.is_none() {
                members.insert(
                    wire.target.clone(),
                    json!({
                        "interface": wire.interface,
                        "link": wire.origin,
                        "direction": wire.direction,
                        "source": wire.source,
                        "field": field,
                    }),
                );
            }
        }
        let plan = json!({"top":top,"instances":self.instances,"checks":checks});
        let verify = |spec: &Value, path: &str| {
            wiring::verify(spec, path, &ir, &mapping)
                .map_err(|e| format!("{} against {}: {e}", self.spec.path, intent.path))
        };
        let mut report = verify(&plan, self.spec.path)?;
        verify(&intent.data, intent.path)?;
        if let Some(text) = expanded {
            return Ok((Value::String(text), notices));
        }
        report["format"] = "xumi-connections-v1".into();
        report["catalog"] = self.catalog.document.digest().into();
        report["plan"] = self.spec.digest().into();
        report["intent"] = json!({"path":intent.path,"sha256":intent.digest()});
        report["links"] = self.spec.data["links"].clone();
        report["members"] = members.into();
        Ok((report, notices))
    }
}

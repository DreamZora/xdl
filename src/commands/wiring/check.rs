//! Resolve contract names to actual formals using the compiler's interface
//! metadata. A flattened pin spelling is never guessed from a logical name.
use super::{layouts, location, object, Field};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

mod drivers;
type Endpoint = (String, String);

// Diagnose links in contract order, even when several wrong connections
// refer to the same instance or to reverse fields of a previous one.
#[derive(Default)]
struct Rules {
    order: Vec<Endpoint>,
    by_pin: BTreeMap<Endpoint, (String, Value)>,
}

fn internal(path: &str) -> String {
    path.split('.')
        .map(|part| {
            if let Some((base, indices)) = part.strip_suffix(']').and_then(|p| p.split_once('[')) {
                if indices.split("][").all(|i| {
                    !i.is_empty()
                        && (i == "0" || !i.starts_with('0'))
                        && i.bytes().all(|b| b.is_ascii_digit())
                }) {
                    return [base, "$gen$", &indices.replace("][", "$")].concat();
                }
            }
            part.to_owned()
        })
        .collect::<Vec<_>>()
        .join(".")
}

fn display(path: &str) -> String {
    path.split('.')
        .map(|part| match part.split_once("$gen$") {
            Some((base, indices)) => format!("{base}[{}]", indices.replace('$', "][")),
            None => part.to_owned(),
        })
        .collect::<Vec<_>>()
        .join(".")
}

struct Design<'a> {
    top: &'a str,
    ir: &'a Value,
    mapping: &'a Value,
    fields: BTreeMap<String, Field>,
}

impl<'a> Design<'a> {
    fn unit(&self, path: &str) -> Result<(&'a Value, &'a Value), String> {
        let mut parts = path.split('.');
        if parts.next() != Some(self.top) {
            return Err(format!("{path}: expected root {}", self.top));
        }
        let mut name = self.top;
        let definitions = &self.ir["definitions"];
        let mut unit = if definitions.is_null() {
            self.ir
        } else {
            &definitions[name]
        };
        for site in parts {
            name = unit["instances"][site]["definition"]
                .as_str()
                .ok_or_else(|| format!("{path}: missing instance {site} in {name}"))?;
            unit = &definitions[name];
        }
        if self.mapping["paths"][path] != name {
            return Err(format!("{path}: expected mapping to {name}"));
        }
        let mapped = &self.mapping["definitions"][name];
        if unit["source"] != mapped["source"] {
            return Err(format!("{path}: inconsistent source files"));
        }
        if unit["interface_pins"] != mapped["interface_pins"] {
            return Err(format!(
                "{path}: inconsistent interface pins in IR and RTL map"
            ));
        }
        Ok((unit, mapped))
    }

    fn endpoint(&self, target: &str) -> Result<Endpoint, String> {
        let normalized = internal(target);
        let (path, pin) = normalized
            .rsplit_once('.')
            .ok_or_else(|| format!("{target}: expected instance.signal"))?;
        if self.mapping["paths"].get(path).is_none() {
            if let Some((parent, port)) = path.rsplit_once('.') {
                let (unit, _) = self.unit(parent)?;
                let field = format!("{port}.{pin}");
                let mut matches = object(unit, "interface_pins")?
                    .iter()
                    .filter(|(_, meta)| meta["path"] == field);
                if let (Some((key, _)), None) = (matches.next(), matches.next()) {
                    return Ok((parent.into(), key.clone()));
                }
                return Err(format!("{target}: expected one declared interface field"));
            }
        }
        Ok((path.into(), pin.into()))
    }

    // A check may be run without the original producer (review/assist).
    // Compare compiler layouts at actual pins, never names inferred from RTL.
    fn payloads(&self, spec: &Value) -> Result<(), String> {
        let Some(payloads) = spec.get("payloads") else {
            return Ok(());
        };
        let types = object(payloads, "types")?;
        let pins = object(payloads, "pins")?;
        if payloads.as_object().is_none_or(|v| v.len() != 2) || types.is_empty() || pins.is_empty()
        {
            return Err("payloads: expected nonempty types and pins".into());
        }
        let mut used = BTreeSet::new();
        for (target, key) in pins {
            let key = key
                .as_str()
                .ok_or_else(|| format!("{target}: expected a payload key"))?;
            let expected = types
                .get(key)
                .filter(|t| t["name"].is_string() && t["width"].is_u64())
                .ok_or_else(|| format!("{target}: missing named layout {key}"))?;
            let (path, pin) = self.endpoint(target)?;
            let (unit, _) = self.unit(&path)?;
            let signal = &unit["signals"][&pin];
            if !matches!(signal["direction"].as_str(), Some("input" | "output")) {
                return Err(format!("{target}: expected a public payload port"));
            }
            let actual = &signal["layout"];
            if expected != actual {
                return Err(format!(
                    "{target} at {}: payload layout mismatch: expected {expected}, got {actual}",
                    location(unit, &signal["at"])
                ));
            }
            used.insert(key);
        }
        if let Some(extra) = types.keys().find(|key| !used.contains(key.as_str())) {
            return Err(format!("payloads: unused type {extra}"));
        }
        Ok(())
    }

    fn describe(&self, scope: &str, name: &str) -> Result<String, String> {
        let (path, pin) = self.endpoint(&format!("{scope}.{name}"))?;
        let (unit, _) = self.unit(&path)?;
        let field = &unit["interface_pins"][&pin];
        let label = field["path"].as_str().unwrap_or(&pin);
        let point = display(&format!("{path}.{label}"));
        let signal = &unit["signals"][&pin];
        if signal.is_null() {
            return Ok(format!("{point} (missing)"));
        }
        let mut source = location(unit, &signal["at"]);
        if !field.is_null() {
            source.push_str(&format!(
                ", field at {}",
                location(unit, &field["field_at"])
            ));
        }
        Ok(format!("{point} ({source})"))
    }

    // At a module's own boundary, sink fields supply this scope. At a
    // child's boundary the directions are reversed.
    fn interface(
        &self,
        scope: &str,
        port: &str,
        upstream: bool,
    ) -> Result<BTreeMap<&'a str, (bool, &'a Value)>, String> {
        let name = internal(port);
        let (child, local) = name.rsplit_once('.').unwrap_or(("", &name));
        if child.contains('.') || local.is_empty() || port.starts_with('.') {
            return Err(format!(
                "{port}: expected a local interface or a direct child's interface"
            ));
        }
        let local_port = child.is_empty();
        let path = if local_port {
            scope.to_owned()
        } else {
            format!("{scope}.{child}")
        };
        let (unit, _) = self.unit(&path)?;
        let role = if upstream == local_port {
            "sink"
        } else {
            "source"
        };
        let mut fields = BTreeMap::new();
        for (key, meta) in object(unit, "interface_pins")? {
            let Some((base, member)) = meta["path"].as_str().and_then(|p| p.split_once('.')) else {
                continue;
            };
            if local != base {
                continue;
            }
            let field = format!("{port}.{member}");
            if meta["role"] != role {
                return Err(format!(
                    "{}: expected {role}, got {}",
                    self.describe(scope, &field)?,
                    meta["role"].as_str().unwrap()
                ));
            }
            let signal = &unit["signals"][key];
            let sends = signal["direction"] == if local_port { "input" } else { "output" };
            if !local_port && sends {
                let target = display(&format!("{scope}.{field}"));
                self.check(
                    &target,
                    &(path.clone(), key.clone()),
                    &json!(["output", signal["width"]]),
                )?;
            }
            fields.insert(member, (sends, signal));
        }
        if fields.is_empty() {
            return Err(format!(
                "{}: missing interface at {}",
                display(&format!("{scope}.{port}")),
                location(unit, &unit["at"])
            ));
        }
        Ok(fields)
    }

    fn add(&self, rules: &mut Rules, target: String, rule: Value) -> Result<(), String> {
        let key = self.endpoint(&target)?;
        if let Some((previous, _)) = rules.by_pin.get(&key) {
            return Err(format!("{target}: also specified by {previous}"));
        }
        rules.order.push(key.clone());
        rules.by_pin.insert(key, (target, rule));
        Ok(())
    }

    fn links(&self, rules: &mut Rules, label: &str, pairs: &Value) -> Result<(), String> {
        let scope = internal(label);
        self.unit(&scope)?;
        let pairs = pairs
            .as_array()
            .filter(|v| !v.is_empty())
            .ok_or_else(|| format!("{label}: expected nonempty interface pairs"))?;
        for (i, pair) in pairs.iter().enumerate() {
            let at = format!("links/{label}/{i}");
            let [Value::String(left), Value::String(right)] =
                pair.as_array().map(Vec::as_slice).unwrap_or_default()
            else {
                return Err(format!("{at}: expected [from, to]"));
            };
            let first = self.interface(&scope, left, true)?;
            let second = self.interface(&scope, right, false)?;
            for (fields, other, found, missing) in [
                (&first, &second, left, right),
                (&second, &first, right, left),
            ] {
                if let Some(extra) = fields.keys().find(|f| !other.contains_key(**f)) {
                    let point = self.describe(&scope, &format!("{found}.{extra}"))?;
                    return Err(format!("{at}: {point} has no matching field on {missing}"));
                }
            }
            for (field, (sends, a)) in first {
                let (other_sends, b) = second[field];
                let src = format!("{left}.{field}");
                let dst = format!("{right}.{field}");
                if sends == other_sends
                    || ["type", "width", "layout"]
                        .iter()
                        .any(|key| a[*key] != b[*key])
                {
                    return Err(format!(
                        "{at}: incompatible direction or type: {} {} {}, {} {} {}",
                        self.describe(&scope, &src)?,
                        a["type"],
                        a["layout"],
                        self.describe(&scope, &dst)?,
                        b["type"],
                        b["layout"]
                    ));
                }
                let (source, target) = if sends { (src, dst) } else { (dst, src) };
                let role = if target.matches('.').count() == 2 {
                    "input"
                } else {
                    "drive"
                };
                self.add(
                    rules,
                    display(&format!("{scope}.{target}")),
                    json!([role, a["width"], ["origin", source]]),
                )?;
            }
        }
        Ok(())
    }
}

// Resolve logical interface fields and generated coordinates exactly
// as in the verifier. The diff names the underlying physical input pins.
pub(super) fn checked_inputs(
    report: &Value,
    ir: &Value,
    mapping: &Value,
) -> Result<BTreeSet<String>, String> {
    let design = Design {
        top: mapping["top"].as_str().ok_or("missing top")?,
        ir,
        mapping,
        fields: BTreeMap::new(),
    };
    let mut pins = BTreeSet::new();
    for (name, item) in object(report, "checked")? {
        if item["role"] == "input" {
            let (path, pin) = design.endpoint(name)?;
            pins.insert(format!("{path}.{pin}"));
        }
    }
    Ok(pins)
}

pub(crate) fn verify(
    spec: &Value,
    path: &str,
    ir: &Value,
    mapping: &Value,
) -> Result<Value, String> {
    let groups = layouts(spec, path)?;
    let top = ir["top"]
        .as_str()
        .or_else(|| ir["module"].as_str())
        .ok_or("missing IR top")?;
    if mapping["format"] != "xumi-rtl-map-v1" || mapping["top"] != top {
        return Err(format!("{top}: inconsistent RTL map"));
    }
    if spec["top"] != top {
        return Err(format!("top: expected {}, got {top}", spec["top"]));
    }
    let mut fields = Map::new();
    let mut design = Design {
        top,
        ir,
        mapping,
        fields: BTreeMap::new(),
    };
    for (name, group) in groups {
        for field in group {
            let key = format!("{name}.{}", field.name);
            fields.insert(
                key.clone(),
                json!({
                    "low": field.low, "high": field.high(),
                    "mask": format!("{:#x}", field.mask()), "origin": field.origin
                }),
            );
            design.fields.insert(key, field);
        }
    }

    design.payloads(spec)?;
    let instances = object(spec, "instances")?;
    let mut declared = BTreeSet::new();
    for (item, want) in instances {
        let key = internal(item);
        let (unit, _) = design.unit(&key)?;
        let got = &mapping["paths"][&key];
        if got != want {
            return Err(format!(
                "{item}: expected {want}, got {got} at {}",
                location(unit, &unit["at"])
            ));
        }
        if !declared.insert(key) {
            return Err(format!("{item}: duplicate instance contract"));
        }
    }
    let mut rules = Rules::default();
    for (target, rule) in object(spec, "checks")? {
        design.add(&mut rules, target.clone(), rule.clone())?;
    }
    for (label, pairs) in object(spec, "links")? {
        design.links(&mut rules, label, pairs)?;
    }
    if rules.order.is_empty() {
        return Err(format!("{top}: expected nonempty checks or links"));
    }
    let complete = match spec.get("complete") {
        Some(v) => v.as_array().ok_or("expected complete list")?.as_slice(),
        None => &[],
    };
    for item in complete {
        let item = item
            .as_str()
            .ok_or("expected instance path in complete list")?;
        let path = internal(item);
        if path != top && !declared.contains(&path) {
            return Err(format!("{item}: missing instance contract"));
        }
        let (unit, _) = design.unit(&path)?;
        for (pin, signal) in object(unit, "signals")? {
            if let Some(direction) = signal["direction"].as_str() {
                if !rules.by_pin.contains_key(&(path.clone(), pin.clone())) {
                    let port = unit["interface_pins"][pin]["path"].as_str().unwrap_or(pin);
                    return Err(format!(
                        "{item}.{port}: missing {direction} contract at {}",
                        location(unit, &signal["at"])
                    ));
                }
            }
        }
    }
    let mut checked = Map::new();
    for key in rules.order {
        let (target, rule) = &rules.by_pin[&key];
        checked.insert(target.clone(), design.check(target, &key, rule)?);
    }
    Ok(json!({
        "top": top, "sources": mapping["sources"], "instances": instances,
        "complete": complete, "fields": fields, "checked": checked
    }))
}

#[cfg(all(test, feature = "native"))]
mod tests {
    use super::*;
    use crate::commands::wiring::exports;

    #[test]
    fn origin_keeps_each_hop_and_stops_at_state() {
        let source =
            "module chain(in clk:clock, in rst:bit, in start:bit, in other:bit, out done:bit) {
            sync rising(clk) reset high(rst) {
                reg saved:bit=0
                let tmp[0]=start
                for i in 600 { if i>0 { let tmp[i]=tmp[i-1] } }
                next saved=tmp[599]
                drive done=saved
            }
        }";
        let (ir, mut map, _) = exports("chain.xum", Some(source), Default::default()).unwrap();
        let mut spec = json!({"top":"chain", "checks":{
            "chain.done":["drive",1,["origin","saved"]],
            "chain.saved":["next",1,["origin","start"]]
        }});
        let report = verify(&spec, "chain.json", &ir, &map).unwrap();
        assert_eq!(
            report["checked"]["chain.saved"]["through"]
                .as_object()
                .unwrap()
                .len(),
            600
        );
        spec["checks"]["chain.done"][2][1] = json!("start");
        let err = verify(&spec, "chain.json", &ir, &map).unwrap_err();
        assert!(err.contains("got chain.saved"), "{err}");
        spec["checks"]["chain.done"][2][1] = json!("saved");
        // The final input pin still has the expected reference. The stale
        // map of the *first* binding must independently invalidate the result.
        map["definitions"]["chain"]["signals"]["tmp$gen$0"]["drivers"]["bind"]["references"] =
            json!(["other"]);
        let err = verify(&spec, "chain.json", &ir, &map).unwrap_err();
        assert!(
            err.contains("via chain.tmp[0]") && err.contains("expected references"),
            "{err}"
        );
    }
}

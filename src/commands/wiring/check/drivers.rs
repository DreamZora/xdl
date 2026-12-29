//! Keep each alias in its own report, with the references seen by the RTL
//! emitter at that hop. Registers and instance outputs terminate the walk.
use super::{display, location, Design, Endpoint};
use serde_json::{json, Value};
use std::collections::VecDeque;

struct Hop<'r> {
    key: Endpoint,
    want: &'r Value,
    at: String,
}

struct Rule<'r> {
    role: &'r str,
    width: u64,
    want: Option<&'r Value>,
}

impl Design<'_> {
    pub(super) fn check(
        &self,
        target: &str,
        key: &Endpoint,
        rule: &Value,
    ) -> Result<Value, String> {
        let parts = rule
            .as_array()
            .filter(|v| matches!(v.len(), 2 | 3))
            .ok_or_else(|| format!("{target}: expected [role, width, optional expression]"))?;
        let role = parts[0]
            .as_str()
            .ok_or_else(|| format!("{target}: expected role"))?;
        let width = parts[1]
            .as_u64()
            .filter(|n| *n > 0)
            .ok_or_else(|| format!("{target}: invalid width"))?;
        let mut want = parts.get(2);
        let origin = want.is_some_and(|w| w[0] == "origin");
        if origin {
            let Some([_, expr]) = want.and_then(Value::as_array).map(Vec::as_slice) else {
                return Err(format!("{target}: expected [origin, expression]"));
            };
            want = Some(expr);
        }
        let mut pending = VecDeque::new();
        let mut report = self.one(
            target,
            key,
            Rule { role, width, want },
            origin.then_some(&mut pending),
        )?;
        if origin {
            let mut through = serde_json::Map::new();
            let source = report["declaration"].as_str().unwrap();
            while let Some(Hop { key, want, at }) = pending.pop_front() {
                let (scope, name) = &key;
                let alias = display(&format!("{scope}.{name}"));
                let site = format!("{target} declared at {source}, expression at {at} via {alias}");
                let (unit, _) = self.unit(scope)?;
                let width = unit["signals"][name]["width"].as_u64().unwrap();
                let rule = Rule {
                    role: "bind",
                    width,
                    want: Some(want),
                };
                let hop = self.one(&site, &key, rule, Some(&mut pending))?;
                through.insert(alias, hop);
            }
            report["through"] = Value::Object(through);
        }
        Ok(report)
    }

    fn one<'r>(
        &self,
        target: &str,
        key: &Endpoint,
        rule: Rule<'r>,
        pending: Option<&mut VecDeque<Hop<'r>>>,
    ) -> Result<Value, String> {
        let (path, name) = key;
        let (unit, mapped) = self.unit(path)?;
        let signal = &unit["signals"][name];
        let meta = &mapped["signals"][name];
        if signal.is_null() || meta.is_null() {
            return Err(format!("{target}: missing signal or pin"));
        }
        let source = location(unit, &signal["at"]);
        let site = format!("{target} declared at {source}");
        let Rule { role, width, want } = rule;
        let (ir_role, map_role) = match role {
            "input" => ("input", "input"),
            "output" | "drive" => ("output", "output"),
            "bind" => ("wire", "let"),
            "next" => ("register", "reg"),
            _ => return Err(format!("{site}: unknown role {role}")),
        };
        let child = path != self.top;
        let need_expr = matches!(role, "drive" | "bind" | "next") || (role == "input" && child);
        if want.is_some() != need_expr {
            return Err(format!("{site}: invalid expression count"));
        }
        if signal["role"] != ir_role || meta["role"] != map_role {
            return Err(format!(
                "{site}: expected {role}, got IR/map roles {} {}",
                signal["role"], meta["role"]
            ));
        }
        if signal["width"] != width || meta["msb"] != width - 1 || meta["lsb"] != 0 {
            return Err(format!(
                "{site}: expected width {width}, got IR {} map [{}:{}]",
                signal["width"], meta["msb"], meta["lsb"]
            ));
        }
        if signal["at"] != meta["source"] {
            return Err(format!("{site}: inconsistent source positions"));
        }
        let mut report = json!({"role":role,"width":width,"declaration":source});
        if let Some(field) = unit["interface_pins"].get(name) {
            report["field"] = json!({
                "path": field["path"], "role": field["role"],
                "declaration": location(unit, &field["field_at"])
            });
        }

        let mut scope = path.as_str();
        let mut driver = &signal[role];
        let mut binding = &meta["drivers"][role];
        let mut position = &binding["source"];
        let mut control = None;
        if child && matches!(role, "input" | "output" | "drive") {
            let (caller, instance) = path.rsplit_once('.').unwrap();
            let (parent, parent_map) = self.unit(caller)?;
            let inst = &parent["instances"][instance];
            let call = &parent_map["instances"][instance];
            let pin = &call["pins"][name];
            if pin["direction"] != signal["direction"] || call["definition"] != inst["definition"] {
                return Err(format!(
                    "{site}: expected {ir_role} pin in {}",
                    location(parent_map, &call["source"])
                ));
            }
            report["binding"] = Value::String(location(parent_map, &pin["source"]));
            if ir_role == "output" {
                let wire = format!("{instance}.{name}");
                if inst["outputs"][name] != wire || pin["wire"] != wire {
                    return Err(format!("{site}: expected {wire}"));
                }
            } else {
                scope = caller;
                driver = &inst["inputs"][name];
                control = inst["controls"][name].as_str();
                binding = pin;
                position = &pin["actual"];
            }
        }
        if let Some(want) = want {
            let (owner, _) = self.unit(scope)?;
            let expr = location(owner, position);
            let refs = if let Some(control) = control {
                if want != control || pending.is_some() {
                    return Err(format!(
                        "{site}, binding at {expr}: expected control {want}, got {control}"
                    ));
                }
                vec![control]
            } else {
                let index = driver
                    .as_u64()
                    .ok_or_else(|| format!("{site}: missing {role} driver"))?
                    as usize;
                if owner["nodes"][index]["at"] != *position {
                    return Err(format!("{site}: inconsistent expression position {expr}"));
                }
                self.compare(scope, index, want, &site, pending)?
            };
            if binding["references"] != json!(refs) {
                return Err(format!(
                    "{site}: expected references {refs:?}, got {} in RTL map",
                    binding["references"]
                ));
            }
            let refs = refs
                .into_iter()
                .map(|r| self.describe(scope, r))
                .collect::<Result<Vec<_>, _>>()?;
            report["expression"] = Value::String(expr);
            report["references"] = Value::from(refs);
        }
        Ok(report)
    }

    fn compare<'a, 'r>(
        &'a self,
        scope: &str,
        index: usize,
        want: &'r Value,
        site: &str,
        mut pending: Option<&mut VecDeque<Hop<'r>>>,
    ) -> Result<Vec<&'a str>, String> {
        let (unit, _) = self.unit(scope)?;
        let nodes = &unit["nodes"];
        let mut refs = Vec::new();
        let mut stack = vec![(index, want)];
        while let Some((index, want)) = stack.pop() {
            let node = &nodes[index];
            let here = location(unit, &node["at"]);
            let at = format!("{site}, expression at {here}");
            let op = node["op"].as_str().unwrap();
            let got = node["signal"].as_str();
            if let (Some(queue), Some(name)) = (pending.as_deref_mut(), got) {
                if op == "ref" && unit["signals"][name]["role"] == "wire" {
                    refs.push(name);
                    queue.push_back(Hop {
                        key: (scope.into(), name.into()),
                        want,
                        at: here,
                    });
                    continue;
                }
            }
            let args = node["args"].as_array().unwrap();
            let rule = want.as_array().map(Vec::as_slice).unwrap_or_default();
            if matches!(want[0].as_str(), Some("mask" | "field")) {
                let mask = want[0] == "mask";
                let key = want[1].as_str().unwrap_or_default();
                let field = self
                    .fields
                    .get(key)
                    .filter(|_| rule.len() == if mask { 2 } else { 3 })
                    .ok_or_else(|| format!("{at}: bad field reference {want}"))?;
                let from = format!("{at} from {key} ({})", field.origin);
                if mask {
                    if node["width"] != field.word_width {
                        return Err(format!(
                            "{from}: expected {}-bit mask, got width {}",
                            field.word_width, node["width"]
                        ));
                    }
                    let expected = field.mask().to_string();
                    if op != "const" {
                        return Err(format!("{from}: expected {expected}, got {op}"));
                    }
                    if node["value"].as_number().unwrap().as_str() != expected {
                        return Err(format!(
                            "{from}: expected {expected}, got {}",
                            node["value"]
                        ));
                    }
                } else {
                    let kind = if field.width == 1 { "bit_at" } else { "slice" };
                    if op != kind || node["low"] != field.low || node["width"] != field.width {
                        return Err(format!(
                            "{from}: expected {kind} [{}:{}], got {op} low {} width {}",
                            field.high(),
                            field.low,
                            node["low"],
                            node["width"]
                        ));
                    }
                    let child = args[0].as_u64().unwrap() as usize;
                    if nodes[child]["width"] != field.word_width {
                        return Err(format!(
                            "{from}: expected {}-bit field container, got {}",
                            field.word_width, nodes[child]["width"]
                        ));
                    }
                    stack.push((child, &rule[2]));
                }
                continue;
            }
            match op {
                "ref" => {
                    let got = got.unwrap();
                    let matches = if let Some(name) = want.as_str() {
                        self.endpoint(&format!("{scope}.{name}"))?
                            == self.endpoint(&format!("{scope}.{got}"))?
                    } else {
                        false
                    };
                    if !matches {
                        let expected = match want.as_str() {
                            Some(name) => self.describe(scope, name)?,
                            None => want.to_string(),
                        };
                        return Err(format!(
                            "{at}: expected {expected}, got {}",
                            self.describe(scope, got)?
                        ));
                    }
                    refs.push(got);
                }
                "const" => {
                    if *want != node["value"] {
                        return Err(format!("{at}: expected {want}, got {}", node["value"]));
                    }
                }
                _ => {
                    let mut head = vec![Value::from(op)];
                    if op == "slice" {
                        let high =
                            node["low"].as_u64().unwrap() + node["width"].as_u64().unwrap() - 1;
                        head.push(Value::from(high));
                    }
                    if op == "slice" || op == "bit_at" {
                        head.push(node["low"].clone());
                    }
                    if rule.len() != args.len() + head.len() || !rule.starts_with(&head) {
                        return Err(format!(
                            "{at}: expected {want}, got {} (arity {})",
                            Value::Array(head),
                            args.len()
                        ));
                    }
                    for (child, expr) in args.iter().zip(&rule[head.len()..]).rev() {
                        stack.push((child.as_u64().unwrap() as usize, expr));
                    }
                }
            }
        }
        Ok(refs)
    }
}

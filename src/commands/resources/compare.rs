//! Compare by source identity, never by flat cell name. Budgets belong to the
//! project: absence of a target, a baseline or an instance is not a zero.
use crate::read_source;
use serde::Deserialize;
use serde_json::{json, Map, Value};
use std::collections::BTreeSet;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Policy {
    rule: Vec<Rule>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Rule {
    metric: String,
    path: Option<String>,
    max: Option<i64>,
    max_delta: Option<i64>,
}

pub(super) fn rules(file: Option<&str>) -> Result<Vec<Rule>, String> {
    let Some(path) = file else {
        return Ok(vec![]);
    };
    let policy: Policy =
        toml::from_str(&read_source(path)?).map_err(|e| format!("{path}: E_BUDGET: {e}"))?;
    if policy.rule.is_empty() {
        return Err(format!("{path}: E_BUDGET: no rules"));
    }
    for rule in &policy.rule {
        if rule.max.is_none() && rule.max_delta.is_none() {
            return Err(format!(
                "{path}: E_BUDGET: {} needs max or max_delta",
                rule.metric
            ));
        }
    }
    Ok(policy.rule)
}

fn number(value: &Value) -> Option<i128> {
    value.as_number()?.as_i128()
}

impl Rule {
    fn read(&self, report: &Value) -> Option<i128> {
        let parts = self.metric.split('.').collect::<Vec<_>>();
        let field = match (&self.path, &parts[..]) {
            (None, ["estimate" | "metrics", key]) => &report[parts[0]][key],
            (None, [target, "raw" | "mapped", key]) => &report["generic"][target][parts[1]][key],
            (Some(path), ["estimate", key]) => {
                let symbol = report["paths"][path].as_str()?;
                &report["definitions"][symbol]["local"][key]
            }
            (Some(path), [target, "local", key]) => {
                let hierarchy = &report["generic"][target]["hierarchy"];
                let symbol = hierarchy["paths"][path].as_str()?;
                &hierarchy["definitions"][symbol][key]
            }
            _ => return None,
        };
        number(field)
    }

    fn evaluate(&self, prior: Option<&Value>, report: &Value) -> Value {
        let old = prior.and_then(|r| self.read(r));
        let actual = self.read(report);
        let delta = actual.zip(old).and_then(|(n, o)| n.checked_sub(o));
        let status = if actual.is_none() || self.max_delta.is_some() && delta.is_none() {
            "uncovered"
        } else if self.max.zip(actual).is_some_and(|(m, v)| v > i128::from(m))
            || self
                .max_delta
                .zip(delta)
                .is_some_and(|(m, v)| v > i128::from(m))
        {
            "exceeded"
        } else {
            "ok"
        };
        json!({"metric":self.metric,"path":self.path,"max":self.max,"max_delta":self.max_delta,
            "before":old,"actual":actual,"delta":delta,"status":status})
    }
}

fn keys(value: &Value) -> impl Iterator<Item = &String> {
    value.as_object().into_iter().flat_map(|o| o.keys())
}

fn union<'a>(old: &'a Value, new: &'a Value) -> BTreeSet<&'a String> {
    keys(old).chain(keys(new)).collect()
}

fn changed<'a>(old: &'a Value, new: &'a Value) -> BTreeSet<&'a String> {
    union(old, new)
        .into_iter()
        .filter(|k| old[*k] != new[*k])
        .collect()
}

fn timing(report: &Value) -> Value {
    let mut files = Map::new();
    for row in report["inputs"]["timing"].as_array().into_iter().flatten() {
        if let Some(name) = row["file"].as_str() {
            files.insert(name.into(), row["sha256"].clone());
        }
    }
    Value::Object(files)
}

fn objects(report: &Value, path: &str) -> Value {
    let Some(key) = report["paths"][path].as_str() else {
        return json!({});
    };
    let def = &report["definitions"][key];
    let mut items = def["items"].clone();
    if let Some(fields) = items.as_object_mut() {
        for item in fields.values_mut().filter(|v| v.is_object()) {
            item["source"] = def["source"].clone();
        }
    }
    items
}

fn delta(old: &Value, new: &Value) -> Result<Value, String> {
    let mut result = Map::new();
    for key in keys(new) {
        if let Some(n) = number(&new[key]) {
            let prior =
                number(&old[key]).ok_or_else(|| format!("E_STALE_REPORT: missing {key}"))?;
            result.insert(
                key.clone(),
                json!(n
                    .checked_sub(prior)
                    .ok_or("E_STALE_REPORT: invalid count")?),
            );
        }
    }
    Ok(Value::Object(result))
}

fn difference(old: &Value, new: &Value) -> Result<Value, String> {
    let mut inputs = json!({});
    for name in ["sources", "images", "image_files", "params", "libraries"] {
        inputs[name] = json!(changed(&old["inputs"][name], &new["inputs"][name]));
    }
    inputs["timing"] = json!(changed(&timing(old), &timing(new)));
    inputs["project_changed"] = json!(old["inputs"]["project_key"] != new["inputs"]["project_key"]);
    inputs["effective_params"] = json!(changed(&old["parameters"], &new["parameters"]));
    let params_changed = inputs["params"] != json!([]) || inputs["effective_params"] != json!([]);
    let mut moved = vec![];
    let mut edits = Map::new();
    let mut direct = BTreeSet::new();
    let mut affected = BTreeSet::new();
    for path in union(&old["paths"], &new["paths"]) {
        let a = objects(old, path);
        let b = objects(new, path);
        for name in changed(&a, &b) {
            let item = format!("{path}.{name}");
            let left = &a[name];
            let right = &b[name];
            if !left.is_null()
                && !right.is_null()
                && changed(left, right)
                    .iter()
                    .all(|k| matches!(k.as_str(), "at" | "source" | "read_at" | "write_at"))
            {
                moved.push(item);
            } else {
                edits.insert(item, json!({"before":left,"after":right}));
            }
        }
        let Some(symbol) = new["paths"][path].as_str() else {
            continue;
        };
        let def = &new["definitions"][symbol];
        if old["paths"][path] != symbol
            || inputs["sources"]
                .as_array()
                .unwrap()
                .contains(&def["source"])
            || (new["top"] == path.as_str() && params_changed)
            || def["items"].as_object().unwrap().values().any(|item| {
                inputs["images"]
                    .as_array()
                    .unwrap()
                    .contains(&item["image"])
            })
        {
            direct.insert(path);
            let mut parent = path.as_str();
            loop {
                affected.insert(parent);
                let Some((next, _)) = parent.rsplit_once('.') else {
                    break;
                };
                parent = next;
            }
        }
    }
    let mut generic = json!({});
    for target in keys(&new["generic"]) {
        for stage in ["mapped", "raw"] {
            generic[target][stage] = delta(
                &old["generic"][target][stage],
                &new["generic"][target][stage],
            )?;
        }
    }
    Ok(json!({"baseline":old["report_sha256"],"inputs":inputs,
        "outputs":changed(&old["outputs"],&new["outputs"]),"paths":changed(&old["paths"],&new["paths"]),
        "direct_paths":direct,"affected_paths":affected,"edits":edits,"moved":moved,
        "estimate":delta(&old["estimate"],&new["estimate"])?,
        "metrics":delta(&old["metrics"],&new["metrics"])?,"generic":generic}))
}

fn comparable(old: &Value, new: &Value) -> Result<(), String> {
    for key in ["top", "compiler", "yosys", "generic_not_run"] {
        if old[key] != new[key] {
            return Err(format!("different {key}"));
        }
    }
    for target in union(&old["generic"], &new["generic"]) {
        for key in ["command", "inspect_command", "hierarchy_command"] {
            if old["generic"][target][key] != new["generic"][target][key] {
                return Err(format!("different {target} {key}"));
            }
        }
    }
    Ok(())
}

pub(super) fn assess(old: Option<&Value>, new: &Value, rules: &[Rule]) -> Result<Value, String> {
    let mut result = json!({"status":"ok"});
    if let Some(before) = old {
        if let Err(message) = comparable(before, new) {
            return Ok(json!({"status":"incomparable","code":"E_INCOMPARABLE","message":message}));
        }
        result["comparison"] = difference(before, new)?;
    }
    if !rules.is_empty() {
        let rows: Vec<_> = rules.iter().map(|r| r.evaluate(old, new)).collect();
        for status in ["exceeded", "uncovered"] {
            if rows.iter().any(|row| row["status"] == status) {
                result["status"] = json!(status);
            }
        }
        result["budget"] = Value::Array(rows);
    }
    Ok(result)
}

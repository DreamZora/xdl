//! A view over the checked design. Never use the excerpt or the folded
//! changes for selection, budgets, wiring checks or snapshot identity.
use super::{context, invalid, Config, Graph, Inspection, Test};
use crate::commands::assist::{differences, Options};
use serde_json::{json, Value};
use std::collections::BTreeSet;

// The original need not implement the requested behavior. Its first failure
// is a starting point for editing, not an acceptance decision.
pub(super) fn baseline(
    cfg: &Config,
    graph: &Graph,
    base: &Inspection,
    tests: &[Test],
) -> Result<Value, Value> {
    for test in tests {
        let result = test.run(&base.build)?;
        if let Some(diagnostic) = result.get("diagnostic") {
            return view(cfg, graph, base, Some((test, diagnostic)));
        }
    }
    view(cfg, graph, base, None)
}

pub(super) fn view(
    cfg: &Config,
    graph: &Graph,
    design: &Inspection,
    failure: Option<(&Test, &Value)>,
) -> Result<Value, Value> {
    let mut first = Value::Null;
    let mut blocked = None;
    let mut history = Value::Null;
    if let Some((test, diagnostic)) = failure {
        if diagnostic["code"] == "E_MISMATCH" {
            first = diagnostic["event"].clone();
            first["test"] = json!(test.name);
            first["bits"] =
                json!(differences::mask(&first["expected"], &first["actual"])
                    .map(|b| format!("{b:#x}")));
            history = trace(cfg, design, test, &first)?;
        } else {
            blocked = Some(json!({"test":test.name,"diagnostic":diagnostic}));
        }
    }

    let path = cfg.path.as_deref().or_else(|| first["signal"].as_str());
    let mut out = context::excerpt(graph, design, path, cfg)?;
    out["format"] = json!("xumi-context-compact-v1");
    out["first"] = first;
    out["history"] = history;
    if let Some(error) = blocked {
        out["blocked"] = error;
    }
    Ok(out)
}

pub(super) fn signal(graph: &Graph, name: &str, visible: &BTreeSet<&str>) -> Value {
    let info = &graph.info[name];
    let mut point = json!({"role":info["role"],"width":info["width"]});
    let mut data = BTreeSet::new();
    let mut controls = BTreeSet::new();
    for (pin, control) in graph.sources(name) {
        if !visible.contains(pin) {
            point["truncated"] = json!(true);
        } else if control {
            controls.insert(pin);
        } else {
            data.insert(pin);
        }
    }
    if !controls.is_empty() {
        point["control"] = json!(controls);
    }
    if !data.is_empty() {
        point["data"] = json!(data);
    }
    point
}

fn trace(cfg: &Config, design: &Inspection, test: &Test, first: &Value) -> Result<Value, Value> {
    let index = first["index"].as_u64().unwrap() as usize;
    let phase = first["phase"].as_str().unwrap();
    let signal = first["signal"].as_str().unwrap();
    let path = cfg.path.as_deref().unwrap_or(signal);
    // Only a validated prefix up to the first observation is needed. Do not
    // interpret subsequent events after a failure as past clock edges.
    let levels = if test.events {
        Some(
            test.text
                .lines()
                .take(index)
                .map(|line| serde_json::from_str(line).map_err(invalid))
                .collect::<Result<Vec<Value>, _>>()?,
        )
    } else {
        None
    };
    let graph = Graph::new(&design.ir, None, levels.as_deref()).map_err(invalid)?;
    let focus = path == signal
        || path
            .strip_prefix(&graph.top)
            .and_then(|p| p.strip_prefix('.'))
            == Some(signal);
    let chain = graph
        .trace(
            path,
            index,
            phase,
            Options {
                expected: focus.then_some(&first["expected"]),
                actual: focus.then_some(&first["actual"]),
                ..cfg.query()
            },
        )
        .map_err(invalid)?;
    let rows = chain["rows"]
        .as_array()
        .unwrap()
        .iter()
        .map(|row| {
            json!([
                row["path"],
                row["sample"],
                row["phase"],
                row["bits"],
                row["parent"],
                row["via"],
                row["update"]
            ])
        })
        .collect::<Vec<_>>();
    Ok(json!({
        "scope":chain["scope"],"stopped":chain["stopped"],
        "columns":["path","index","phase","bits","parent","via","update"],
        "rows":rows
    }))
}

// Fold only consecutive identical entries to preserve both the diff order
// and every non-path field, including first differences in truncated terms.
pub(super) fn fold(diff: &mut Value) {
    let changes = diff["changes"].as_array_mut().unwrap();
    let mut groups: Vec<(Value, Vec<Value>)> = Vec::new();
    for mut entry in changes.drain(..) {
        let path = entry.as_object_mut().unwrap().remove("path").unwrap();
        match groups.last_mut() {
            Some((previous, paths)) if previous == &entry => paths.push(path),
            _ => groups.push((entry, vec![path])),
        }
    }
    for (mut entry, paths) in groups {
        entry["paths"] = Value::Array(paths);
        changes.push(entry);
    }
    diff["format"] = json!("xumi-diff-compact-v1");
}

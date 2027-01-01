//! First-draft information from the exact inspection used to review the draft.
//! Display limits must not change the scope of the audit or its static fanout.
use super::{context, invalid, Config, Graph, Inspection, Plan};
use crate::commands::{assist::lookup::unit, explain};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

const SMALL: usize = 4_096;
const SOURCE_BUDGET: usize = 32 * 1024;

pub(in crate::commands::assist) fn standalone(
    cfg: &Config,
    inspection: &Inspection,
) -> Result<Value, Value> {
    let graph = Graph::dependencies(&inspection.ir).map_err(invalid)?;
    let mut selected = context::excerpt(&graph, inspection, cfg.path.as_deref(), cfg)?;
    describe(cfg, &graph, inspection, &mut selected, None)
}

// The same module can have several specializations, and the same source call
// can be reached through several instances. Neither is a per-instance edit.
fn scope(graph: &Graph, root: &str) -> Value {
    let declaration = &graph.info[root]["declaration"];
    let pin = root.rsplit_once('.').unwrap().1;
    let peers: Vec<_> = graph
        .info
        .iter()
        .filter(|(name, info)| {
            info["declaration"] == *declaration && name.rsplit_once('.').unwrap().1 == pin
        })
        .map(|(name, _)| name.as_str())
        .collect();
    let crosses_memory = graph.info.values().any(|row| row["role"] == "read_port");
    json!({
        "signal":root, "shared_signals":peers,
        "instance_outputs":context::fanout(graph,[root]),
        "shared_outputs":context::fanout(graph,peers.iter().copied()),
        "basis":if crosses_memory {"static_memory_incomplete"} else {"static"}
    })
}

pub(super) fn signal(graph: &Graph, design: &Inspection, name: &str) -> Value {
    let info = &graph.info[name];
    let pin = name.rsplit_once('.').unwrap().1;
    let unit = unit(&design.ir, info["definition"].as_str().unwrap());
    let signal = unit["signals"]
        .get(pin)
        .unwrap_or(&unit["array_views"]["signals"][pin]);
    let mut point = info.clone();
    for key in ["type", "domain", "layout", "port_role"] {
        if let Some(value) = signal.get(key) {
            point[key] = value.clone();
        }
    }
    if let Some(port) = unit["interface_pins"].get(pin) {
        point["interface"] = port.clone();
    }
    let mut data = BTreeSet::new();
    let mut control = BTreeSet::new();
    for (path, is_control) in graph.sources(name) {
        if is_control {
            control.insert(path);
        } else {
            data.insert(path);
        }
    }
    point["data"] = json!(data);
    point["control"] = json!(control);
    point
}

fn instances(design: &Inspection, paths: &BTreeSet<&str>) -> Vec<Value> {
    let build = &design.build;
    let mut rows = Vec::new();
    for &path in paths {
        let mut symbol = &build.top;
        let mut site = Value::Null;
        for alias in path.split('.').skip(1) {
            let parent = &build.definitions[symbol].design;
            let call = parent
                .instances
                .iter()
                .find(|call| call.name == alias)
                .unwrap();
            site = json!({"file":parent.source,"line":call.at.line,"column":call.at.column,
                "end_column":call.at.end_column, "domains":call.domains, "controls":call.controls});
            symbol = &call.definition;
        }
        let unit = unit(&design.ir, symbol);
        let mut row = json!({"path":path,"module":unit["module"],"definition":symbol,
            "source":unit["source"],"call":site,"parameters":unit["parameters"],
            "domains":unit["domains"]});
        if let Some(args) = unit.get("type_parameters") {
            row["type_parameters"] = args.clone();
        }
        rows.push(row);
    }
    rows
}

fn files(design: &Inspection, selected: &Value, instances: &[Value]) -> (Vec<Value>, usize) {
    let mut sites = BTreeMap::<&str, BTreeSet<u64>>::new();
    for (file, lines) in selected["lines"].as_object().unwrap() {
        sites.entry(file).or_default().extend(
            lines
                .as_array()
                .unwrap()
                .iter()
                .map(|row| row.as_u64().unwrap()),
        );
    }
    for row in instances {
        sites.entry(row["source"].as_str().unwrap()).or_default();
        let call = &row["call"];
        if let Some(file) = call["file"].as_str() {
            sites
                .entry(file)
                .or_default()
                .insert(call["line"].as_u64().unwrap());
        }
    }
    let mut files = Vec::new();
    let mut bytes = 0;
    for (file, text) in design.build.source_files() {
        let Some(lines) = sites.get(file) else {
            continue;
        };
        if text.len() <= SMALL && bytes + text.len() <= SOURCE_BUDGET {
            bytes += text.len();
            files.push(json!({"file":file, "text":text, "complete":true, "bytes":text.len()}));
        } else {
            let mut excerpt = Vec::new();
            for (offset, line) in text.lines().enumerate() {
                let number = (offset + 1) as u64;
                if lines.contains(&number) && bytes + line.len() <= SOURCE_BUDGET {
                    excerpt.push((number, line));
                    bytes += line.len();
                }
            }
            files.push(json!({"file":file, "lines":excerpt, "complete":false, "bytes":text.len()}));
        }
    }
    (files, bytes)
}

fn criteria(plan: &Plan) -> Value {
    let tests: Vec<_> = plan
        .tests
        .iter()
        .map(|t| {
            json!({
                "name":t.name,"file":t.path,"mode":if t.events {"events"} else {"sim"},
                "outputs":t.outputs
            })
        })
        .collect();
    json!({
        "tests":tests, "intent":plan.intent.as_ref().map(|p|p.requirements()),
        "limits":plan.limits,
        "wiring":plan.wiring.as_ref().map(|(path,_)|path)
    })
}

pub(super) fn describe(
    cfg: &Config,
    graph: &Graph,
    design: &Inspection,
    selected: &mut Value,
    plan: Option<&Plan>,
) -> Result<Value, Value> {
    let signals = selected["signals"].take();
    let focus = cfg
        .path
        .as_deref()
        .or_else(|| selected["first"]["signal"].as_str());
    let impact = if focus.is_some() {
        scope(graph, selected["roots"][0].as_str().unwrap())
    } else {
        Value::Null
    };
    let peers = impact["shared_signals"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .take(cfg.limit);
    let mut paths = BTreeSet::from([graph.top.as_str()]);
    for name in signals
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .chain(peers)
    {
        let mut current = name.rsplit_once('.').unwrap().0;
        while paths.insert(current) {
            let Some((parent, _)) = current.rsplit_once('.') else {
                break;
            };
            current = parent;
        }
    }
    let total: BTreeSet<_> = graph
        .info
        .keys()
        .map(|name| name.rsplit_once('.').unwrap().0)
        .collect();
    if total.len() <= cfg.limit {
        paths.extend(total.iter().copied());
    }
    let calls = instances(design, &paths);
    let (files, source_bytes) = files(design, selected, &calls);
    let automatic = if signals
        .as_object()
        .unwrap()
        .values()
        .any(|s| s["role"] == "read_port")
    {
        "ram"
    } else if calls
        .iter()
        .any(|c| c["domains"].as_object().is_some_and(|d| !d.is_empty()))
    {
        "sync"
    } else if calls
        .iter()
        .any(|c| c["parameters"].as_object().is_some_and(|p| !p.is_empty()))
    {
        "parameters"
    } else {
        "syntax"
    };
    let (topic, source) =
        explain::checked(cfg.example.as_deref().unwrap_or(automatic)).map_err(invalid)?;
    let mut result = json!({
        "format":"xumi-edit-context-v1", "top":graph.top,
        "view":if cfg.changes.is_empty() {"baseline"} else {"draft"},
        "roots":selected["roots"], "truncated":selected["truncated"],
        "instance_count":total.len(),"source_bytes":source_bytes,
        "example":{"topic":topic,"source":source}, "criteria":plan.map(criteria),
        "impact":impact
    });
    result["signals"] = signals;
    result["instances"] = Value::Array(calls);
    result["files"] = Value::Array(files);
    if plan.is_some() {
        // Return the replay witness once; source and graph rows live in
        // the richer top-level context rather than in a second excerpt.
        selected
            .as_object_mut()
            .unwrap()
            .retain(|key, _| matches!(key.as_str(), "first" | "history" | "blocked"));
    }
    Ok(result)
}

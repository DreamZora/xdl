//! Use the union of both static fanouts. A driver removed in the edit
//! may still have influenced the old outputs. Keep display limits out of
//! this computation: the excerpt is never the test-selection boundary.
use super::{compact, invalid, Config, Graph, Inspection};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

pub(super) fn outputs(g: &Graph) -> BTreeSet<String> {
    g.info
        .iter()
        .filter(|(_, s)| s["role"] == "output")
        .filter_map(|(path, _)| {
            let (scope, pin) = path.rsplit_once('.')?;
            (scope == g.top).then(|| pin.to_owned())
        })
        .collect()
}

pub(super) fn affected(old: &Graph, new: &Graph, diff: &Value) -> Option<BTreeSet<String>> {
    // RAM read addresses and masked writes are timing-dependent boundaries,
    // not ordinary expression arcs. Never prune on an incomplete cone.
    if old
        .info
        .values()
        .chain(new.info.values())
        .any(|info| info["role"] == "read_port")
    {
        return None;
    }
    let mut changed = Vec::new();
    for item in diff["changes"].as_array()? {
        match item["kind"].as_str()? {
            "driver" | "register" | "connection" | "latency" | "depth" => {
                let path = item["path"].as_str()?;
                if !old.info.contains_key(path) && !new.info.contains_key(path) {
                    return None;
                }
                changed.push(path);
            }
            _ => return None,
        }
    }
    let mut pins = BTreeSet::new();
    for graph in [old, new] {
        let mut pending: Vec<_> = changed
            .iter()
            .copied()
            .filter(|p| graph.info.contains_key(*p))
            .collect();
        let mut visited = BTreeSet::new();
        while let Some(path) = pending.pop() {
            if !visited.insert(path) {
                continue;
            }
            let (scope, pin) = path.rsplit_once('.')?;
            if scope == graph.top && graph.info[path]["role"] == "output" {
                pins.insert(pin.to_owned());
            }
            pending.extend(graph.neighbors(path, true));
        }
    }
    (!pins.is_empty()).then_some(pins)
}

pub(super) fn excerpt(
    graph: &Graph,
    base: &Inspection,
    focus: Option<&str>,
    cfg: &Config,
) -> Result<Value, Value> {
    let full_path = focus.map(|p| {
        if p.contains('.') {
            p.to_owned()
        } else {
            format!("{}.{p}", graph.top)
        }
    });
    let roots = if let Some(path) = full_path.as_deref() {
        if !graph.info.contains_key(path) {
            return Err(invalid(format!("unknown signal {path}")));
        }
        vec![path]
    } else {
        graph
            .info
            .iter()
            .filter(|(path, info)| {
                info["role"] == "output"
                    && path.rsplit_once('.').is_some_and(|(p, _)| p == graph.top)
            })
            .map(|(path, _)| path.as_str())
            .collect()
    };
    let mut seen = BTreeSet::new();
    let mut visible = BTreeSet::new();
    let mut pending = VecDeque::new();
    for root in &roots {
        pending.push_back((*root, false));
        pending.push_back((*root, true));
    }
    let mut truncated = false;
    while let Some((path, forward)) = pending.pop_front() {
        if !seen.insert((path, forward)) {
            continue;
        }
        if !visible.contains(path) && visible.len() >= cfg.limit {
            truncated = true;
            break;
        }
        visible.insert(path);
        pending.extend(graph.neighbors(path, forward).map(|next| (next, forward)));
    }
    let mut sites = BTreeSet::new();
    let mut signals = BTreeMap::new();
    for &path in &visible {
        let info = &graph.info[path];
        for field in ["declaration", "driver"] {
            let span = &info[field];
            if let (Some(file), Some(line)) = (span["file"].as_str(), span["line"].as_u64()) {
                sites.insert((file, line));
            }
        }
        if let Some(file) = info["driver"]["file"].as_str() {
            let expression = crate::commands::assist::lookup::driver_lines(&base.ir, path, info);
            for line in expression.as_array().unwrap() {
                sites.insert((file, line.as_u64().unwrap()));
            }
        }
        if cfg.compact {
            signals.insert(path, compact::signal(graph, path, &visible));
            continue;
        }
        let mut point = info.clone();
        if let Some(d) = info["definition"].as_str() {
            let unit = base.ir.get("definitions").map_or(&base.ir, |defs| &defs[d]);
            point["parameters"] = unit["parameters"].clone();
        }
        signals.insert(path, point);
    }
    let mut lines = Vec::new();
    let mut files = BTreeMap::<_, Vec<_>>::new();
    let mut bytes = 0;
    for (path, text) in base.build.source_files() {
        for (i, s) in text.lines().enumerate() {
            if sites.contains(&(path, (i + 1) as u64)) {
                if cfg.compact {
                    files.entry(path).or_default().push((i + 1, s));
                } else {
                    lines.push(json!({"file":path,"line":i+1,"text":s}));
                }
                bytes += s.len();
            }
        }
    }
    let lines = if cfg.compact {
        json!(files)
    } else {
        Value::Array(lines)
    };
    Ok(
        json!({"roots":roots,"signals":signals,"lines":lines,"source_bytes":bytes,"truncated":truncated}),
    )
}

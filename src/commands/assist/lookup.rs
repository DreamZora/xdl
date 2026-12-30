use super::{Config, Graph, Options};
use crate::session::v1::Inspection;
use serde_json::{json, Value};
use std::collections::BTreeSet;

fn unit<'a>(ir: &'a Value, name: &str) -> &'a Value {
    ir.get("definitions").map_or(ir, |table| &table[name])
}

pub(super) fn signal(
    cfg: &Config,
    inspection: &Inspection,
    graph: &Graph,
    path: &str,
) -> Result<Value, String> {
    let query = |direction| {
        graph.trace(
            path,
            cfg.sample,
            &cfg.phase,
            Options {
                bit: cfg.bit,
                direction,
                ..cfg.query()
            },
        )
    };
    let mut upstream = query("upstream")?;
    if cfg.events {
        for row in upstream["rows"].as_array_mut().unwrap() {
            if let Some(init) = row["boundary"].get("init_at").cloned() {
                row["boundary"]["init"] = init;
            }
        }
        return Ok(upstream);
    }
    let downstream = query("downstream")?;
    let path = upstream["query"]["path"].as_str().unwrap();
    let symbol = &graph.info[path];
    let ir = &inspection.ir;
    let module = unit(ir, symbol["definition"].as_str().unwrap());
    let source = |file: &Value| {
        inspection.sources["files"]
            .as_array()
            .unwrap()
            .iter()
            .find(|row| row["path"] == *file)
            .ok_or_else(|| format!("missing source {file}"))
    };
    let peers: Vec<_> = graph
        .info
        .iter()
        .filter(|(k, v)| k.as_str() != path && v["declaration"] == symbol["declaration"])
        .map(|(k, _)| k)
        .collect();
    let mut caller = unit(ir, &graph.top);
    let mut files = vec![&caller["source"]];
    let mut imports = Vec::new();
    for alias in path.rsplit_once('.').unwrap().0.split('.').skip(1) {
        let target = caller["instances"][alias]["definition"]
            .as_str()
            .ok_or_else(|| format!("unknown instance {alias}"))?;
        let callee = unit(ir, target);
        let file = &callee["source"];
        let library = &source(file)?["library"];
        if let Some(bindings) = inspection.sources["bindings"].as_array() {
            imports.extend(
                bindings
                    .iter()
                    .filter(|b| b["source"] == caller["source"] && b["library"] == *library),
            );
        }
        files.push(file);
        caller = callee;
    }
    let outputs: Vec<_> = downstream["rows"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|r| r["role"] == "output" && r["path"].as_str().unwrap().split('.').count() == 2)
        .map(|r| json!({"path":r["path"],"bits":r["bits"],"sample":r["sample"],"phase":r["phase"]}))
        .collect();
    Ok(
        json!({"path":path,"symbol":symbol,"parameters":module["parameters"],"source":source(&module["source"])?,
        "instance_sources":files,"matching_imports":imports,"other_instances":peers,"upstream":upstream,
        "downstream":downstream,"possible_outputs":outputs}),
    )
}

/// The complete expression can span several lines, only some of which
/// contribute to a selected output bit.
pub(super) fn expression_lines(ir: &Value, row: &Value) -> Value {
    let driver = &row["driver"];
    let kind = driver["kind"].as_str().unwrap();
    if !matches!(kind, "drive" | "bind" | "next") {
        return json!([driver["line"]]);
    }
    let module = unit(ir, row["definition"].as_str().unwrap());
    let pin = row["path"].as_str().unwrap().rsplit('.').next().unwrap();
    // The dumper appends observation-only array expressions after the
    // physical nodes; their inputs can refer to either part of that space.
    let view = &module["array_views"];
    let signal = module["signals"].get(pin).unwrap_or(&view["signals"][pin]);
    let nodes = module["nodes"].as_array().unwrap();
    let mut pending = vec![signal[kind].as_u64().unwrap()];
    let mut seen = BTreeSet::new();
    let mut lines = BTreeSet::new();
    while let Some(index) = pending.pop() {
        if seen.insert(index) {
            let node = nodes
                .get(index as usize)
                .unwrap_or_else(|| &view["nodes"][index as usize - nodes.len()]);
            lines.insert(node["at"]["line"].as_u64().unwrap());
            pending.extend(
                node["args"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|arg| arg.as_u64().unwrap()),
            );
        }
    }
    json!(lines)
}

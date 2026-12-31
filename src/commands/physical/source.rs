//! Locate critical endpoints without interpreting generated cell names. Join
//! net IDs only within a module; cross implementation steps via checked port
//! bits or the signal name, width and exact Xumi source span.
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(in crate::commands) struct Layout {
    logic: String,
    registered: String,
    inputs: Vec<String>,
    output: String,
    io: String,
    pad: String,
    input_data: String,
    output_data: String,
}

fn wire(bits: &Value) -> Option<u64> {
    match bits.as_array()?.as_slice() {
        [n] => n.as_u64(),
        _ => None,
    }
}

fn has_span(item: &Value, span: &str) -> bool {
    item["attributes"]["src"]
        .as_str()
        .is_some_and(|s| s.split('|').any(|part| part == span))
}

struct Origin {
    span: String,
    site: Value,
}

#[derive(Default)]
struct Index {
    // Route wire -> declaration -> logical bits
    sites: BTreeMap<u64, BTreeMap<String, BTreeSet<usize>>>,
    origins: BTreeMap<String, Origin>,
    // Only data connections through explicitly unregistered cells.
    fanout: BTreeMap<u64, Vec<u64>>,
}

impl Index {
    fn new(cfg: &Layout, map: &Value, mapped: &Value, routed: &Value) -> Result<Self, String> {
        let mut index = Index::default();
        let top = map["top"].as_str().ok_or("missing map top")?;
        let cwd = std::env::current_dir().map_err(|e| e.to_string())?;
        let mut aliases = BTreeMap::<u64, Vec<(String, usize)>>::new();
        for (path, key) in map["paths"].as_object().ok_or("missing map paths")? {
            let unit = &map["definitions"][key.as_str().ok_or("missing definition")?];
            let file = unit["source"].as_str().ok_or("missing source file")?;
            // The RTLIL emitter relativizes paths inside the current directory.
            let prefix = std::path::Path::new(file)
                .strip_prefix(&cwd)
                .ok()
                .and_then(|p| p.to_str())
                .unwrap_or(file);
            let stem = path
                .strip_prefix(top)
                .ok_or("invalid instance path")?
                .trim_start_matches('.');
            for (name, signal) in unit["signals"].as_object().ok_or("missing signals")? {
                // RTLIL names instance outputs with '$' between instance and port.
                let rtl = name.replace('.', "$");
                let flat = if stem.is_empty() {
                    rtl
                } else {
                    format!("{stem}.{rtl}")
                };
                let net = &mapped["netnames"][&flat];
                let Some(bits) = net["bits"].as_array() else {
                    continue;
                };
                let loc = &signal["source"];
                // Extension tasks emit the design from a staging directory.
                // Accept the exact absolute spelling recorded in the map as
                // well as a path relativized by the ordinary RTLIL emitter.
                let Some(span) = [prefix, file]
                    .into_iter()
                    .map(|path| {
                        format!(
                            "{path}:{}.{}-{}.{}",
                            loc["line"], loc["column"], loc["line"], loc["end_column"]
                        )
                    })
                    .find(|s| has_span(net, s))
                else {
                    continue;
                };
                if signal["lsb"] != 0 || signal["msb"] != bits.len().saturating_sub(1) {
                    continue;
                }
                let full = format!("{path}.{name}");
                let mut site = loc.clone();
                site["path"] = json!(full);
                site["source"] = json!(file);
                site["role"] = signal["role"].clone();
                for driver in ["next", "drive"] {
                    if let Some(at) = signal["drivers"][driver].get("source") {
                        site[driver] = at.clone();
                    }
                }
                if let Some(memory) = signal["memory"].as_str() {
                    let mut at = unit["memories"][memory]["source"].clone();
                    at["path"] = json!(format!("{path}.{memory}"));
                    site["memory"] = at;
                }
                for (i, bit) in bits.iter().enumerate() {
                    let Some(id) = bit.as_u64() else { continue };
                    aliases.entry(id).or_default().push((full.clone(), i));
                    let part = if bits.len() == 1 {
                        flat.clone()
                    } else {
                        format!("{flat}[{i}]")
                    };
                    let route = &routed["netnames"][part];
                    if let Some(w) = wire(&route["bits"]).filter(|_| has_span(route, &span)) {
                        index.anchor(w, &full, i);
                    }
                }
                // A synchronizer's first register has a private net name
                // but shares the declaration span with its visible stage.
                if let Some(meta) = signal["synchronizer"]["stages"][0].as_str() {
                    let key = if stem.is_empty() {
                        meta.to_owned()
                    } else {
                        format!("{stem}.{meta}")
                    };
                    let route = &routed["netnames"][&key];
                    let mapped_meta = &mapped["netnames"][&key];
                    if has_span(route, &span) && has_span(mapped_meta, &span) {
                        if let Some(w) = wire(&route["bits"]) {
                            let path = format!("{path}.{meta}");
                            let mut first = site.clone();
                            first["path"] = json!(path);
                            first["stage"] = json!(1);
                            index.anchor(w, &path, 0);
                            index.origins.insert(
                                path,
                                Origin {
                                    span: span.clone(),
                                    site: first,
                                },
                            );
                        }
                    }
                }
                index.origins.insert(full, Origin { span, site });
            }
        }

        let mut pads = BTreeMap::new();
        for (name, pin) in routed["ports"].as_object().ok_or("missing routed ports")? {
            let old = &mapped["ports"][name];
            let bits = pin["bits"].as_array().ok_or("missing port bits")?;
            if old["direction"] != pin["direction"]
                || old["bits"].as_array().map(Vec::len) != Some(bits.len())
            {
                return Err(format!("routed port {name} differs from mapping"));
            }
            for (i, bit) in bits.iter().enumerate() {
                let id = bit.as_u64().ok_or("invalid pad net")?;
                pads.insert(
                    id,
                    (name, old["bits"][i].as_u64(), pin["direction"] == "input"),
                );
            }
        }
        for cell in routed["cells"]
            .as_object()
            .ok_or("missing routed cells")?
            .values()
        {
            let pins = &cell["connections"];
            if cell["type"] == cfg.io {
                let Some(pad) = wire(&pins[&cfg.pad]) else {
                    continue;
                };
                let Some(&(name, Some(mapped_id), input)) = pads.get(&pad) else {
                    continue;
                };
                let inner = wire(
                    &pins[if input {
                        &cfg.input_data
                    } else {
                        &cfg.output_data
                    }],
                );
                for (path, bit) in aliases.get(&mapped_id).into_iter().flatten() {
                    if path == &format!("{top}.{name}") {
                        index.anchor(pad, path, *bit);
                    }
                    // The net inside a pad can be an aliased register or read port.
                    if let Some(w) = inner.filter(|_| has_span(cell, &index.origins[path].span)) {
                        index.anchor(w, path, *bit);
                    }
                }
            } else if cell["type"] == cfg.logic && cell["parameters"][&cfg.registered] == "0" {
                if let Some(output) = wire(&pins[&cfg.output]) {
                    for input in cfg.inputs.iter().filter_map(|p| wire(&pins[p])) {
                        index.fanout.entry(input).or_default().push(output);
                    }
                }
            }
        }
        Ok(index)
    }

    fn anchor(&mut self, wire: u64, path: &str, bit: usize) {
        self.sites
            .entry(wire)
            .or_default()
            .entry(path.to_string())
            .or_default()
            .insert(bit);
    }

    fn endpoint(
        &self,
        cfg: &Layout,
        routed: &Value,
        pin: &Value,
        start: bool,
    ) -> Result<Value, String> {
        let name = pin["cell"].as_str().ok_or("missing critical cell")?;
        let port = pin["port"].as_str().ok_or("missing critical port")?;
        let cell = &routed["cells"][name];
        let pins = &cell["connections"];
        let pad = cell["type"] == cfg.io;
        let logic = cell["type"] == cfg.logic;
        let mut sources = BTreeMap::<&str, BTreeSet<usize>>::new();
        let mut status = "direct";
        let output = wire(&pins[if pad { &cfg.pad } else { &cfg.output }]);
        if let Some(w) = output.filter(|_| pad || logic) {
            for (path, bits) in self.sites.get(&w).into_iter().flatten() {
                if pad || has_span(cell, &self.origins[path].span) {
                    sources.insert(path, bits.clone());
                }
            }
        }

        if !pad && sources.is_empty() {
            // Inferred state often lacks a source attribute. Report adjacent
            // declarations as a cone, never as a one-to-one register match.
            status = "cone";
            let mut todo = Vec::new();
            if logic {
                if start {
                    todo.extend(
                        cfg.inputs
                            .iter()
                            .filter_map(|p| wire(&pins[p]))
                            .filter(|w| self.sites.contains_key(w)),
                    );
                }
                todo.extend(output);
            } else if start {
                todo.extend(wire(&pins[port]));
            }
            let mut visited = BTreeSet::new();
            while let Some(w) = todo.pop() {
                if !visited.insert(w) {
                    continue;
                }
                if let Some(anchors) = self.sites.get(&w) {
                    for (path, bits) in anchors {
                        sources.entry(path).or_default().extend(bits);
                    }
                } else if let Some(next) = self.fanout.get(&w) {
                    todo.extend(next);
                }
            }
        }

        if sources.is_empty() {
            status = "unresolved";
        }
        let locations: Vec<_> = sources
            .into_iter()
            .map(|(path, bits)| {
                let mut loc = self.origins[path].site.clone();
                loc["bits"] = json!(bits);
                loc
            })
            .collect();
        Ok(json!({"cell":name, "port":port, "status":status, "sources":locations}))
    }
}

fn check_path<'a>(routed: &Value, path: &'a Value) -> Result<(&'a Value, &'a Value), String> {
    let arcs = path["path"].as_array().ok_or("missing critical path")?;
    let start = &arcs.first().ok_or("empty critical path")?["from"];
    let mut previous = start;
    for arc in arcs {
        if &arc["from"] != previous {
            return Err("disconnected critical path".into());
        }
        previous = &arc["to"];
        for pin in [&arc["from"], previous] {
            let cell = pin["cell"].as_str().ok_or("missing critical cell")?;
            let port = pin["port"].as_str().ok_or("missing critical port")?;
            let bits = &routed["cells"][cell]["connections"][port];
            if wire(bits).is_none() {
                return Err(format!("missing critical pin {cell}/{port}"));
            }
            if arc["type"] == "routing" {
                let net = arc["net"].as_str().ok_or("missing critical net")?;
                if bits != &routed["netnames"][net]["bits"] {
                    return Err(format!("critical net {net} does not connect {cell}/{port}"));
                }
            }
        }
    }
    Ok((start, previous))
}

pub(in crate::commands) fn trace(
    cfg: &Layout,
    map: &Value,
    mapped: &Value,
    routed: &Value,
    path: &Value,
) -> Result<Value, String> {
    let routed = &routed["modules"]["top"];
    let (start, end) = check_path(routed, path)?;
    let mapped = &mapped["modules"][map["top"].as_str().ok_or("missing map top")?];
    let index = Index::new(cfg, map, mapped, routed)?;
    Ok(json!({
        "start":index.endpoint(cfg,routed,start,true)?,
        "end":index.endpoint(cfg,routed,end,false)?,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stop_at_a_packed_register_even_if_the_name_looks_like_the_source() {
        let cfg = Layout {
            logic: "slice".into(),
            registered: "ff".into(),
            inputs: vec!["a".into()],
            output: "z".into(),
            io: "io".into(),
            pad: "pad".into(),
            input_data: "in".into(),
            output_data: "out".into(),
        };
        let map = json!({"top":"design","paths":{"design":"design"},
        "definitions":{"design":{"source":"top.xum","signals":{
            "data":{"source":{"line":1,"column":2,"end_column":6},"lsb":0,"msb":0}
        }}}});
        let mapped =
            json!({"netnames":{"data":{"attributes":{"src":"top.xum:1.2-1.6"},"bits":[1]}}});
        let mut routed = json!({"ports":{},
            "netnames":{"data":{"attributes":{"src":"top.xum:1.2-1.6"},"bits":[3]}},
            "cells":{"data":{"type":"block","connections":{"q":[2]}},
                     "other":{"type":"slice","parameters":{"ff":"0"},"connections":{"a":[2],"z":[3]}}}});
        let pin = json!({"cell":"data","port":"q"});
        let status = |r: &Value| {
            Index::new(&cfg, &map, &mapped, r)
                .unwrap()
                .endpoint(&cfg, r, &pin, true)
                .unwrap()["status"]
                .clone()
        };
        assert_eq!(status(&routed), "cone");
        routed["cells"]["other"]["parameters"]["ff"] = json!("1");
        assert_eq!(status(&routed), "unresolved");
    }

    #[test]
    fn reject_stale_route_even_if_the_cell_names_match() {
        let mut routed = json!({"cells":{
            "a":{"connections":{"q":[11]}},
            "b":{"connections":{"d":[11]}}},
            "netnames":{"n":{"bits":[11]}}});
        let path = json!({"path":[{"type":"routing","net":"n",
            "from":{"cell":"a","port":"q"},"to":{"cell":"b","port":"d"}}]});
        assert!(check_path(&routed, &path).is_ok());
        routed["cells"]["b"]["connections"]["d"] = json!([12]);
        assert!(check_path(&routed, &path).unwrap_err().contains("b/d"));
    }
}

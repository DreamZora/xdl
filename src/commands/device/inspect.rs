//! Read-only device queries. Use the checked declaration, not a second parser.
pub(super) mod report;

use super::{load, receipt, Description, HELP};
use serde_json::{json, Value};
use std::{collections::BTreeMap, fs, path::Path};
use xumi::fabric::{
    encode::{decode, Readback},
    Wire, Write,
};

pub(super) fn entries(value: &Value) -> &[Value] {
    value.as_array().map_or(&[], Vec::as_slice)
}

fn satisfied(image: &Readback, write: Write) -> bool {
    image
        .bit(write >> 1)
        .expect("checked configuration address")
        == (write & 1 != 0)
}

fn site(desc: &Description, name: &str, image: Option<&Readback>) -> Result<Value, String> {
    let (id, site) = desc
        .device
        .sites
        .iter()
        .enumerate()
        .find(|(_, site)| site.name == name)
        .ok_or_else(|| format!("unknown site {name:?}"))?;
    let bindings = &desc.bindings;
    let source = &bindings["sites"][id];
    let mode = &bindings["modes"][source["mode"].as_str().unwrap_or_default()];
    let mut ports = BTreeMap::new();
    for (role, &wire) in &site.pins {
        ports.insert(
            role,
            json!({
                "pin":mode["ports"][role], "wire":bindings["wires"][wire as usize], "wire_id":wire
            }),
        );
    }
    let fixed: Vec<_> = site
        .writes
        .iter()
        .map(|&w| json!({"bit":w>>1,"value":w&1!=0}))
        .collect();
    let mut result = json!({
        "site":name,"site_id":id,"kind":site.kind,"line":source["line"],
        "mode":source["mode"],"mode_line":mode["line"],"function":mode["declaration"],
        "ports":ports,"pad":site.pad,"x":site.x,"y":site.y,"region":source["region"],
        "resources":source["resources"],"claims":source["claims"],"share":source["share"],
        "base":source["base"],"parameters":site.params.len(),"writes":fixed
    });
    if bindings.is_null() {
        result["resources"] = json!(site.resources);
    }
    if let Some(image) = image {
        result["compatible"] = json!(site.writes.iter().all(|&w| satisfied(image, w)));
        // The fields encode a logical one, possibly at opposite polarities.
        // An unused mode can disagree with itself; don't infer a value then.
        let values: Vec<_> = site
            .params
            .iter()
            .map(|fields| {
                let (&first, rest) = fields.split_first()?;
                let value = satisfied(image, first);
                rest.iter()
                    .all(|&w| satisfied(image, w) == value)
                    .then_some(value)
            })
            .collect();
        result["values"] = values.into();
    }
    Ok(result)
}

fn switch(desc: &Description, name: &str, image: Option<&Readback>) -> Result<Value, String> {
    let bindings = &desc.bindings;
    if bindings.is_null() {
        return Err("compact switches have no names; query a configuration bit instead".into());
    }
    let edge = entries(&bindings["switches"])
        .iter()
        .find(|s| s["name"] == name)
        .ok_or_else(|| format!("unknown switch {name:?}"))?;
    let wire = |id: &Value| &bindings["wires"][id.as_u64().expect("compiled wire") as usize];
    let mut corners = BTreeMap::new();
    if let Some(tables) = bindings["scenarios"]["corners"].as_object() {
        for (corner, table) in tables {
            let conditions: Vec<_> = entries(&table["clock_edges"])
                .iter()
                .filter(|e| e["switch"] == name)
                .collect();
            corners.insert(
                corner,
                json!({
                    "delay_ps":table["switches"][name],"clock_edges":conditions
                }),
            );
        }
    }
    let mut result = json!({
        "switch":name, "line":edge["line"], "from":wire(&edge["from"]), "to":wire(&edge["to"]),
        "from_id":edge["from"],"index":edge["index"],"to_id":edge["to"],
        "invert":edge["invert"],"delay_ps":edge["delay_ps"],"writes":edge["writes"],
        "claims":edge["claims"],"share":edge["share"],"corners":corners
    });
    if let Some(image) = image {
        let from = edge["from"].as_u64().expect("compiled wire") as usize;
        let index = edge["index"].as_u64().expect("compiled switch") as usize;
        let writes = desc.graph.settings(desc.graph.edges[from][index]);
        result["compatible"] = json!(writes.iter().all(|&w| satisfied(image, w)));
    }
    Ok(result)
}

// A bit can have multiple possible owners, including mutually exclusive ones.
// Walk the checked fields and edges once for all requested addresses. This is
// not the set of writes selected by a particular placement.
fn owners(desc: &Description, bits: &mut BTreeMap<u32, Vec<Value>>) {
    let bindings = &desc.bindings;
    for (id, site) in desc.device.sites.iter().enumerate() {
        let source = &bindings["sites"][id];
        for &write in &site.writes {
            if let Some(found) = bits.get_mut(&(write >> 1)) {
                found.push(json!({"site":site.name,"line":source["line"],"value":write&1!=0}));
            }
        }
        for (row, fields) in site.params.iter().enumerate() {
            for &write in fields {
                if let Some(found) = bits.get_mut(&(write >> 1)) {
                    found.push(json!({
                        "site":site.name,"line":source["line"],"mode":source["mode"],
                        "parameter":row,"value_if_one":write&1!=0
                    }));
                }
            }
        }
    }
    for group in entries(&bindings["groups"]) {
        for member in entries(&group["members"]) {
            let bit = member["bit"].as_u64().expect("compiled group bit") as u32;
            if let Some(found) = bits.get_mut(&bit) {
                let mut owner = json!({
                    "group":group["name"],"triggers":group["triggers"],
                    "value":member["value"]
                });
                if let Some(resource) = member.get("resource") {
                    owner["resource"] = resource.clone();
                } else {
                    owner["member"] = member["site"].clone();
                }
                found.push(owner);
            }
        }
    }
}

// Key by the actual destination and keep parallel edges distinct. For a
// one-shot query retain just the requested rows, not a graph-sized index.
fn switches(
    desc: &Description,
    image: Option<&Readback>,
    bits: &mut BTreeMap<u32, Vec<Value>>,
    wires: &mut BTreeMap<Wire, Vec<Value>>,
) {
    let bindings = &desc.bindings;
    let mut visit = |from: usize, index: usize, record: &Value| {
        let edge = desc.graph.edges[from][index];
        if !bits.is_empty() {
            for &write in desc.graph.settings(edge) {
                if let Some(found) = bits.get_mut(&(write >> 1)) {
                    found.push(json!({
                        "switch":record["name"],"line":record["line"],"from_id":from,"index":index,
                        "to_id":edge.to,"value":write&1!=0
                    }));
                }
            }
        }
        if let Some(incoming) = wires.get_mut(&edge.to) {
            let mut row = json!({
                "switch":record["name"],"line":record["line"],"from_id":from,
                "from":bindings["wires"][from],"index":index,"invert":edge.invert
            });
            if let Some(image) = image {
                let conflict = desc
                    .graph
                    .settings(edge)
                    .iter()
                    .find(|&&w| !satisfied(image, w));
                row["compatible"] = json!(conflict.is_none());
                row["conflict"] = json!(conflict.map(|&write| {
                    let bit = write >> 1;
                    json!({"bit":bit,"expected":write & 1 != 0,
                           "actual":image.bit(bit),"sent":image.sent(bit)})
                }));
            }
            incoming.push(row);
        }
    };
    if bindings.is_null() {
        for (from, row) in desc.graph.edges.iter().enumerate() {
            for index in 0..row.len() {
                visit(from, index, &Value::Null);
            }
        }
    } else {
        for edge in entries(&bindings["switches"]) {
            visit(
                edge["from"].as_u64().expect("compiled wire") as usize,
                edge["index"].as_u64().expect("compiled edge") as usize,
                edge,
            );
        }
    }
    for incoming in wires.values_mut() {
        incoming.sort_unstable_by_key(|row| (row["from_id"].as_u64(), row["index"].as_u64()));
    }
}

fn inspect(dir: &Path, selectors: &[[String; 2]]) -> Result<Value, String> {
    let (desc, data, id) = load(dir).map_err(|e| format!("E_DEVICE_DATA: {e}"))?;
    let mut result = receipt(&desc, data, id);
    let (image, selectors) = match selectors {
        [[flag, file], rest @ ..] if flag == "--image" => {
            let bytes = fs::read(file).map_err(|e| format!("{file}: {e}"))?;
            let readback = decode(&desc.device, &bytes).map_err(|e| format!("{file}: {e}"))?;
            result["image"] = json!({
                "bytes":bytes.len(), "packets":readback.packets,
                "skipped":readback.skipped, "trimmed_bytes":readback.trimmed_bytes
            });
            (Some(readback), rest)
        }
        _ => (None, selectors),
    };
    let mut bits = BTreeMap::new();
    let mut wires = BTreeMap::new();
    let mut names: BTreeMap<_, _> = selectors
        .iter()
        .filter(|[kind, _]| kind == "--wire")
        .map(|[_, name]| (name.as_str(), None))
        .collect();
    if !names.is_empty() {
        for (id, name) in entries(&desc.bindings["wires"]).iter().enumerate() {
            if let Some(slot) = names.get_mut(name.as_str().expect("compiled wire")) {
                *slot = Some(id as Wire);
            }
        }
    }
    let mut matches = Vec::new();
    for [kind, value] in selectors {
        matches.push(match kind.as_str() {
            "--site" => site(&desc, value, image.as_ref())?,
            "--switch" => switch(&desc, value, image.as_ref())?,
            "--wire" | "--wire-id" => {
                let id = if kind == "--wire" {
                    if desc.bindings.is_null() {
                        return Err("compact wires have no names; use --wire-id instead".into());
                    }
                    names[value.as_str()].ok_or_else(|| format!("unknown wire {value:?}"))?
                } else {
                    value
                        .parse::<Wire>()
                        .map_err(|_| format!("invalid wire id {value:?}"))?
                };
                if id >= desc.device.wires {
                    return Err(format!("wire {id} outside 0..{}", desc.device.wires));
                }
                wires.entry(id).or_default();
                json!({"wire":desc.bindings["wires"][id as usize],"wire_id":id})
            }
            "--bit" => {
                let bit = value
                    .parse::<u32>()
                    .map_err(|_| format!("invalid bit {value:?}"))?;
                if bit >= desc.device.bits {
                    return Err(format!("bit {bit} outside 0..{}", desc.device.bits));
                }
                bits.entry(bit).or_default();
                json!({"bit":bit, "default":desc.device.ones.contains(&bit)})
            }
            _ => return Err(format!("unexpected {kind}\n{HELP}")),
        });
    }
    if !bits.is_empty() {
        owners(&desc, &mut bits);
    }
    if !bits.is_empty() || !wires.is_empty() {
        switches(&desc, image.as_ref(), &mut bits, &mut wires);
        for item in &mut matches {
            if let Some(bit) = item["bit"].as_u64() {
                let bit = bit as u32;
                item["owners"] = json!(bits[&bit]);
                if let Some(image) = &image {
                    item["value"] = json!(image.bit(bit));
                    item["sent"] = json!(image.sent(bit));
                }
            } else if let Some(id) = item["wire_id"].as_u64() {
                let incoming = &wires[&(id as Wire)];
                if image.is_some() {
                    item["compatible_count"] =
                        json!(incoming.iter().filter(|e| e["compatible"] == true).count());
                }
                item["incoming"] = json!(incoming);
            }
        }
    }
    if selectors.is_empty() {
        let mut modes = BTreeMap::new();
        if let Some(records) = desc.bindings["modes"].as_object() {
            for (name, mode) in records {
                modes.insert(
                    name,
                    json!({"line":mode["line"],"role":mode["declaration"]["role"]}),
                );
            }
        }
        result["modes"] = json!(modes);
        result["pools"] = desc.bindings["pools"].clone();
        result["requires"] = desc.bindings["requires"].clone();
    }
    result["matches"] = matches.into();
    Ok(result)
}

pub(super) fn run(args: &[String]) -> Result<Value, String> {
    match args {
        [flag, path] if flag == "--report" => {
            report::read(Path::new(path)).map_err(|e| format!("E_DEVICE_REPORT: {path}: {e}"))
        }
        [dir, rest @ ..] if dir != "--report" && rest.len().is_multiple_of(2) => {
            inspect(Path::new(dir), rest.as_chunks::<2>().0)
                .map_err(|e| format!("E_DEVICE_INSPECT: {e}"))
        }
        _ => Err(format!("E_DEVICE_INSPECT: invalid arguments\n{HELP}")),
    }
}

//! Read generic Yosys JSON. Cell names are local to a netlist; only declared
//! object names and mapped instance paths cross measurement boundaries.
use serde::Deserialize;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashMap};

#[derive(Deserialize)]
pub(super) struct Netlist {
    modules: BTreeMap<String, Module>,
}

#[derive(Deserialize)]
pub(super) struct Module {
    cells: BTreeMap<String, Cell>,
}

#[derive(Deserialize)]
struct Cell {
    #[serde(rename = "type")]
    kind: String,
    parameters: Value,
    connections: BTreeMap<String, Vec<Value>>,
    port_directions: BTreeMap<String, String>,
}

impl Netlist {
    pub(super) fn flat(&self, top: &str) -> Result<&Module, String> {
        if self.modules.len() != 1 {
            return Err(format!("expected one flattened {top}"));
        }
        self.modules
            .get(top)
            .ok_or_else(|| format!("missing flattened {top}"))
    }
}

impl Module {
    pub(super) fn raw(&self, report: &Value, target: &str) -> Result<Value, String> {
        let mut multipliers = 0usize;
        let mut banks = Map::new();
        let mut bits = 0u128;
        let mut reads = 0u128;
        let mut writes = 0u128;
        for (id, cell) in &self.cells {
            if cell.kind == "$mul" {
                multipliers += 1;
            }
            if cell.kind.starts_with("$mem") && cell.kind != "$mem_v2" {
                return Err(format!("{id}: unsupported memory cell {}", cell.kind));
            }
            if cell.kind != "$mem_v2" {
                continue;
            }
            let p = &cell.parameters;
            let name = p["MEMID"]
                .as_str()
                .ok_or("missing MEMID")?
                .trim_start_matches('\\');
            let number = |field: &str| {
                p[field]
                    .as_str()
                    .and_then(|s| u64::from_str_radix(s, 2).ok())
                    .ok_or_else(|| format!("{id}: invalid {field}"))
            };
            let width = number("WIDTH")?;
            let depth = number("SIZE")?;
            let read = number("RD_PORTS")?;
            let write = number("WR_PORTS")?;
            let info = json!({"width":width,"depth":depth,"read_ports":read,"write_ports":write});
            if banks.insert(name.to_owned(), info).is_some() {
                return Err(format!("duplicate bank {name}"));
            }
            bits += u128::from(depth) * u128::from(width);
            reads += u128::from(read);
            writes += u128::from(write);
        }
        let mut expected = Map::new();
        if target != "gates" {
            for (path, key) in report["paths"].as_object().unwrap() {
                let def = &report["definitions"][key.as_str().unwrap()];
                for (name, item) in def["items"].as_object().unwrap() {
                    if matches!(item["kind"].as_str(), Some("ram" | "rom")) {
                        let local = path
                            .split_once('.')
                            .map_or_else(|| name.clone(), |(_, suffix)| format!("{suffix}.{name}"));
                        expected.insert(
                            local,
                            json!({"width":item["width"],"depth":item["depth"],
                            "read_ports":1,"write_ports":usize::from(item["writable"]==true)}),
                        );
                    }
                }
            }
        }
        let mut mismatches = Map::new();
        for name in expected.keys().chain(banks.keys()) {
            if expected.get(name) != banks.get(name) {
                mismatches.insert(
                    name.clone(),
                    json!({"expected":expected.get(name),"observed":banks.get(name)}),
                );
            }
        }
        let check = if !mismatches.is_empty() {
            "different"
        } else if target == "gates" {
            "expanded"
        } else {
            "matched"
        };
        Ok(
            json!({"multipliers":multipliers,"banks":banks,"storage_bits":bits,
            "read_ports":reads,"write_ports":writes,"bank_check":check,
            "bank_mismatch_count":mismatches.len(),"bank_mismatches":mismatches}),
        )
    }

    fn counts(&self, modules: Option<&Netlist>) -> Result<Value, String> {
        let (mut flops, mut latches) = (0usize, 0usize);
        let mut logic = Vec::new();
        let mut histogram = BTreeMap::<_, usize>::new();
        for (id, cell) in &self.cells {
            let kind = cell.kind.as_str();
            if kind == "$scopeinfo" || modules.is_some_and(|m| m.modules.contains_key(kind)) {
                continue;
            }
            if !kind.starts_with("$_") || cell.connections.values().any(|bits| bits.len() != 1) {
                return Err(format!("{id}: unexpected generic cell {kind}"));
            }
            *histogram.entry(kind).or_default() += 1;
            if kind.contains("DFF") {
                flops += 1;
            } else if kind.contains("LATCH") {
                latches += 1;
            } else {
                logic.push(cell);
            }
        }
        Ok(
            json!({"flops":flops,"latches":latches,"comb_cells":logic.len(),
            "area_cells":flops+latches+logic.len(),
            "comb_levels":depth(&logic)?,"histogram":histogram}),
        )
    }

    pub(super) fn mapped(&self, estimate: &Value) -> Result<Value, String> {
        let mut counts = self.counts(None)?;
        let bits = counts["flops"].as_u64().unwrap() + counts["latches"].as_u64().unwrap();
        let declared = estimate["state_bits"]
            .as_number()
            .unwrap()
            .as_i128()
            .unwrap();
        counts["state_minus_estimate"] = json!(i128::from(bits) - declared);
        Ok(counts)
    }
}

// Treat primary inputs and outputs of all state elements as boundaries. A
// repeated fan-in is also repeated in the consumer list, so each pin pays
// exactly once. This stays iterative for long combinational chains.
fn depth(logic: &[&Cell]) -> Result<usize, String> {
    let mut drivers = HashMap::new();
    let mut inputs = vec![vec![]; logic.len()];
    for (idx, cell) in logic.iter().enumerate() {
        for (pin, bits) in &cell.connections {
            let Some(net) = bits[0].as_u64() else {
                continue;
            };
            match cell.port_directions.get(pin).map(String::as_str) {
                Some("input") => inputs[idx].push(net),
                Some("output") => {
                    if drivers.insert(net, idx).is_some() {
                        return Err(format!("multiple drivers on wire {net}"));
                    }
                }
                _ => return Err(format!("unsupported pin direction for {}.{pin}", cell.kind)),
            }
        }
    }
    let mut users = vec![vec![]; logic.len()];
    let mut pending = vec![0usize; logic.len()];
    let mut ready = Vec::new();
    for (idx, pins) in inputs.iter().enumerate() {
        for net in pins {
            if let Some(&driver) = drivers.get(net) {
                users[driver].push(idx);
                pending[idx] += 1;
            }
        }
        if pending[idx] == 0 {
            ready.push(idx);
        }
    }
    let mut levels = vec![1usize; logic.len()];
    while let Some(id) = ready.pop() {
        for &user in &users[id] {
            levels[user] = levels[user].max(levels[id] + 1);
            pending[user] -= 1;
            if pending[user] == 0 {
                ready.push(user);
            }
        }
    }
    if pending.iter().any(|n| *n != 0) {
        return Err("combinational loop in Yosys JSON".into());
    }
    Ok(levels.into_iter().max().unwrap_or(0))
}

fn name<'a>(object: &'a Value, target: &str) -> &'a str {
    object[target]["name"]
        .as_str()
        .unwrap()
        .trim()
        .trim_start_matches('\\')
}

// A second synthesis without flattening provides measured, definition-local
// costs. It cannot explain away merging in the independent flattened run.
pub(super) fn hierarchy(netlist: &Netlist, map: &Value, target: &str) -> Result<Value, String> {
    let defs = &map["definitions"];
    let mut local = Map::new();
    let mut paths = Map::new();
    let root = map["top"].as_str().unwrap();
    let mut pending = vec![(root.to_string(), root)];
    while let Some((path, key)) = pending.pop() {
        let def = &defs[key];
        let symbol = name(def, target);
        let module = netlist
            .modules
            .get(symbol)
            .ok_or_else(|| format!("missing {symbol}"))?;
        if !local.contains_key(key) {
            local.insert(key.into(), module.counts(Some(netlist))?);
        }
        for (child, inst) in def["instances"].as_object().unwrap() {
            let callee = inst["definition"].as_str().unwrap();
            if let Some(cell) = module.cells.get(name(inst, target)) {
                if cell.kind != name(&defs[callee], target) {
                    return Err(format!("{path}.{child}: wrong module {}", cell.kind));
                }
                pending.push((format!("{path}.{child}"), callee));
            }
        }
        paths.insert(path, json!(key));
    }
    Ok(json!({"paths":paths,"definitions":local}))
}

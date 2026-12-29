//! Cut the mapped graph at actual sequential pins before consulting any STA result.
use super::*;
use constraints::{control, label};
use inputs::Register;

pub(super) const MAP: &str = "synth -top TOP -flatten -noabc
check -assert
scc -expect 0
dfflibmap -liberty map.lib
abc -exe ./abc -liberty map.lib
clean
rename -enumerate -pattern g%
write_verilog -noattr -simple-lhs mapped.v
read_liberty -lib -ignore_miss_func map.lib
hierarchy -check -top TOP
write_json cells.json
";

pub(super) struct Inventory {
    pub pairs: Vec<(String, String)>,
    pub owners: BTreeMap<String, String>,
    pub resources: Value,
    pub endpoints: Value,
}

fn net(value: &Value) -> Result<u64> {
    value
        .as_u64()
        .ok_or_else(|| format!("E_PIN: expected driven net, got {value}"))
}
fn pin<'a>(cell: &'a Value, key: &str) -> Result<&'a Value> {
    let bits = &cell["connections"][key];
    ensure!(
        bits.as_array().is_some_and(|b| b.len() == 1),
        "E_PIN: expected scalar {key}, got {bits}"
    );
    Ok(&bits[0])
}

#[derive(Default)]
struct Circuit<'a> {
    clock_bits: BTreeMap<u64, String>,
    owners: BTreeMap<String, String>,
    starts: BTreeMap<u64, String>,
    ends: BTreeMap<String, Value>,
    drivers: BTreeMap<u64, Vec<Value>>,
    gates: BTreeMap<u64, &'a Value>,
    buffers: BTreeMap<u64, (u64, bool)>,
    q: BTreeMap<u64, String>,
    counts: BTreeMap<String, usize>,
}

impl<'a> Circuit<'a> {
    fn follow(&self, mut bit: u64) -> Result<(u64, bool)> {
        let mut seen = BTreeSet::new();
        let mut inv = false;
        while let Some(&(source, negative)) = self.buffers.get(&bit) {
            ensure!(seen.insert(bit), "E_PATH: cycle at {bit}");
            bit = source;
            inv ^= negative;
        }
        Ok((bit, inv))
    }

    fn cells(
        &mut self,
        module: &'a Value,
        models: &Value,
        r: &Register,
        crossing: bool,
    ) -> Result<()> {
        for (cell, info) in object(&module["cells"])? {
            let kind = string(&info["type"])?;
            let pins = object(&info["connections"])?;
            if kind == "$scopeinfo" && pins.is_empty() {
                continue;
            }
            id(cell)?;
            let directions = object(&info["port_directions"])?;
            let model = object(&models[kind]["ports"])?;
            ensure!(
                model.keys().eq(pins.keys()) && pins.keys().eq(directions.keys()),
                "E_MODEL: {cell}: pin inventory differs from Liberty for {kind}"
            );
            let mut inputs = Vec::new();
            let mut outputs = Vec::new();
            for (key, direction) in directions {
                let value = pin(info, key)?;
                ensure!(
                    model[key]["direction"] == *direction,
                    "E_MODEL: {cell}/{key}: wrong direction"
                );
                match string(direction)? {
                    "input" => inputs.push(value.clone()),
                    "output" => outputs.push(net(value)?),
                    _ => return Err(format!("E_MODEL: {cell}/{key}: not a data pin")),
                }
            }
            ensure!(
                outputs.len() == 1,
                "E_MODEL: {cell}: expected single output"
            );
            let bit = outputs[0];
            ensure!(
                !self.starts.contains_key(&bit)
                    && !self.clock_bits.contains_key(&bit)
                    && !self.drivers.contains_key(&bit),
                "E_PIN: {cell}: multiply driven net {bit}"
            );
            *self.counts.entry(kind.into()).or_default() += 1;
            if kind == r.cell {
                ensure!(
                    info["port_directions"][&r.output] == "output"
                        && info["port_directions"][&r.data] == "input"
                        && info["port_directions"][&r.clock] == "input"
                        && pins.len() == 3 + r.inactive.len(),
                    "E_MODEL: {cell}: incorrect register pinout"
                );
                let clock = net(pin(info, &r.clock)?)?;
                if !crossing {
                    let owner = self
                        .clock_bits
                        .get(&clock)
                        .ok_or_else(|| format!("E_CLOCK: {cell}: not a primary clock"))?;
                    for (key, level) in &r.inactive {
                        ensure!(
                            pin(info, key)? == level,
                            "E_PIN: {cell}/{key}: expected inactive {level}"
                        );
                    }
                    self.owners.insert(cell.clone(), owner.clone());
                }
                self.q.insert(bit, cell.clone());
                self.starts.insert(bit, format!("{cell}/{}", r.output));
                self.ends
                    .insert(format!("{cell}/{}", r.data), pin(info, &r.data)?.clone());
            } else {
                for (gate, inverted) in [(&r.buffer, false), (&r.inverter, true)] {
                    if let Some(gate) = gate.as_ref().filter(|g| g.cell == kind) {
                        ensure!(
                            inputs.len() == 1 && net(pin(info, &gate.output)?)? == bit,
                            "E_MODEL: {cell}: not unary"
                        );
                        if let Some(source) = pin(info, &gate.input)?.as_u64() {
                            self.buffers.insert(bit, (source, inverted));
                        }
                    }
                }
                self.gates.insert(bit, info);
                self.drivers.insert(bit, inputs);
            }
        }
        ensure!(!self.q.is_empty(), "E_MODEL: no mapped registers");
        Ok(())
    }

    fn pairs(&self) -> Result<Vec<(String, String)>> {
        let mut result = BTreeSet::new();
        let mut used = BTreeSet::new();
        for (sink, bit) in &self.ends {
            let mut visited = BTreeSet::new();
            let mut pending = vec![bit];
            let mut found = false;
            while let Some(value) = pending.pop() {
                if value == "0" || value == "1" {
                    continue;
                }
                let bit = net(value)?;
                if !visited.insert(bit) {
                    continue;
                }
                if let Some(start) = self.starts.get(&bit) {
                    result.insert((start.clone(), sink.clone()));
                    used.insert(start);
                    found = true;
                } else {
                    let drivers = self
                        .drivers
                        .get(&bit)
                        .ok_or_else(|| format!("E_PATH: {sink}: unmodelled net {bit}"))?;
                    pending.extend(drivers);
                }
            }
            ensure!(found, "E_PATH: {sink}: no timed launch");
        }
        for start in self.starts.values() {
            ensure!(used.contains(start), "E_PATH: {start}: no timed capture");
        }
        Ok(result.into_iter().collect())
    }

    fn chains(
        &self,
        module: &Value,
        r: &Register,
        intent: &mut Intent,
        resets: &BTreeMap<String, (String, bool)>,
    ) -> Result<Vec<(String, String)>> {
        let mut sinks = BTreeSet::new();
        let mut pairs = Vec::new();
        for chain in &mut intent.chains {
            let mut previous = 0;
            for (i, signal) in chain.signals.iter().enumerate() {
                let name = flatten(&chain.instance, signal);
                let wire = &module["netnames"][&name];
                ensure!(
                    array(&wire["bits"])?.len() == 1,
                    "E_CHAIN: {name}: missing unique stage"
                );
                let (q, inv) = self.follow(net(&wire["bits"][0])?)?;
                let cell = self
                    .q
                    .get(&q)
                    .ok_or_else(|| format!("E_CHAIN: {name}: missing Q"))?;
                let info = &module["cells"][cell];
                let clock = &chain.clocks[i];
                let actual = self.follow(net(pin(info, &r.clock)?)?)?;
                ensure!(
                    !inv && actual
                        == (
                            net(&module["ports"][clock]["bits"][0])?,
                            chain.edges[i] == "falling"
                        ),
                    "E_EDGE: {name}: expected {}({clock})",
                    chain.edges[i]
                );
                if i > 0 {
                    ensure!(
                        wire["attributes"]["ASYNC_REG"] == "TRUE" && sinks.insert(cell),
                        "E_MARKER: {name}: shared or unmarked stage"
                    );
                    let d = net(pin(info, &r.data)?)?;
                    if let Some((reset, high)) = resets.get(cell) {
                        let rst = net(&module["ports"][reset]["bits"][0])?;
                        let gates = if *high { &r.high_clear } else { &r.low_clear };
                        let gate = self
                            .gates
                            .get(&d)
                            .ok_or_else(|| format!("E_CHAIN: {name}: missing synchronous clear"))?;
                        let matches = gates.iter().any(|g| {
                            let p = &gate["connections"];
                            gate["type"] == g.cell
                                && p[&g.output][0] == d
                                && ((p[&g.reset][0] == rst && p[&g.data][0] == previous)
                                    || (!*high
                                        && p[&g.reset][0] == previous
                                        && p[&g.data][0] == rst))
                        });
                        ensure!(
                            matches,
                            "E_CHAIN: {name}: wrong predecessor or {reset} clear gate"
                        );
                    } else {
                        ensure!(
                            self.follow(d)? == (previous, false),
                            "E_CHAIN: {name}: D does not follow previous Q"
                        );
                    }
                    let prefix = if intent.crossing { "dut/" } else { "" };
                    pairs.push((
                        format!("{prefix}{}/{}", chain.cells[i - 1], r.output),
                        format!("{prefix}{cell}/{}", r.data),
                    ));
                }
                chain.cells[i] = cell.clone();
                previous = q;
            }
            ensure!(
                chain.cells.iter().collect::<BTreeSet<_>>().len() == 3,
                "E_CHAIN: {}: aliased state",
                chain.key
            );
        }
        Ok(pairs)
    }
}

fn flatten(path: &str, name: &str) -> String {
    match path.split_once('.') {
        Some((_, prefix)) => format!("{prefix}.{name}"),
        None => name.into(),
    }
}

fn memory(mem: &Value, raw: &Value, unit: &Value, key: &str, name: &str) -> Result<()> {
    let cell = &raw["cells"][string(&mem["rtlil"]["name"])?];
    let params = &cell["parameters"];
    let width = usize_value(&mem["width"])?;
    let depth = usize_value(&mem["depth"])?;
    let clock = string(&unit["domains"][string(&mem["domain"])?]["clock"])?;
    ensure!(
        mem["kind"] == "ram"
            && mem["image"].is_null()
            && cell["type"] == "$mem_v2"
            && params["MEMID"] == format!("\\{name}")
            && params["INIT"] == "x".repeat(width * depth)
            && cell["connections"]["WR_CLK"] == raw["ports"][clock]["bits"],
        "E_MEMORY: {key}: expected uninitialized rising RAM"
    );
    for (field, expected) in [
        ("SIZE", depth),
        ("WIDTH", width),
        ("RD_PORTS", 1),
        ("WR_PORTS", 1),
        ("RD_CLK_ENABLE", 0),
        ("WR_CLK_ENABLE", 1),
        ("WR_CLK_POLARITY", 1),
        ("RD_TRANSPARENCY_MASK", 0),
        ("RD_COLLISION_X_MASK", 0),
    ] {
        ensure!(
            usize::from_str_radix(string(&params[field])?, 2) == Ok(expected),
            "E_MEMORY: {key}: unexpected {field}"
        );
    }
    Ok(())
}

#[derive(Default)]
struct Origins {
    aliases: BTreeMap<String, Vec<Value>>,
    resets: BTreeMap<String, (String, bool)>,
    memories: BTreeMap<String, Value>,
}
fn origins(
    m: &Value,
    raw: &Value,
    meta: &Value,
    graph: &Value,
    c: &Circuit,
    dual: bool,
    endpoints: &Value,
) -> Result<Origins> {
    let mut result = Origins::default();
    for (path, definition) in object(&meta["paths"])? {
        let key = string(definition)?;
        let unit = &graph["definitions"][key];
        let decl = &meta["definitions"][key];
        for (name, row) in object(&unit["signals"])? {
            if row["role"] != "register" && decl["signals"][name]["role"] != "read_port" {
                continue;
            }
            let bits = &m["netnames"][flatten(path, name)]["bits"];
            if dual {
                ensure!(
                    bits.as_array()
                        .is_some_and(|b| b.len() as u64 == row["width"].as_u64().unwrap_or(0)),
                    "E_STATE: missing state {path}.{name}"
                );
            }
            for (i, bit) in bits.as_array().into_iter().flatten().enumerate() {
                let label = format!("{path}.{name}[{i}]");
                if !endpoints["removed_registers"][&label].is_null() {
                    continue;
                }
                if let Some(cell) = bit.as_u64().and_then(|q| c.q.get(&q)) {
                    let domain = &unit["domains"][string(&row["domain"])?];
                    let clock = control(path, string(&domain["clock"])?, meta, graph)?;
                    ensure!(
                        c.owners[cell] == clock && (!dual || !result.aliases.contains_key(cell)),
                        "E_STATE: {label}: shared or wrong clock for {cell}"
                    );
                    let mut alias = row["at"].clone();
                    alias["signal"] = json!(label);
                    alias["file"] = unit["source"].clone();
                    result.aliases.entry(cell.clone()).or_default().push(alias);
                    if !domain["reset"].is_null() {
                        let reset =
                            control(path, string(&domain["reset"]["signal"])?, meta, graph)?;
                        result.resets.insert(
                            cell.clone(),
                            (reset.into(), domain["reset"]["active_high"] == true),
                        );
                    }
                } else if dual {
                    return Err(format!("E_STATE: {label}: missing Q"));
                }
            }
        }
        for (name, mem) in entries(&decl["memories"]) {
            let full = format!("{path}.{name}");
            memory(mem, &raw["modules"][key], decl, &full, name)?;
            let mut cells = BTreeSet::new();
            for slot in 0..usize_value(&mem["depth"])? {
                let word = format!("{name}[{slot}]");
                let bits = &m["netnames"][flatten(path, &word)]["bits"];
                for (i, bit) in bits.as_array().into_iter().flatten().enumerate() {
                    if let Some(cell) = bit.as_u64().and_then(|b| c.q.get(&b)) {
                        cells.insert(cell);
                        let mut alias = mem["source"].clone();
                        alias["signal"] = json!(format!("{path}.{word}[{i}]"));
                        alias["file"] = decl["source"].clone();
                        result.aliases.entry(cell.clone()).or_default().push(alias);
                    }
                }
            }
            result.memories.insert(full,json!({"width":mem["width"],"depth":mem["depth"],"read":mem["read"]["mode"],
                "latency":mem["read"]["latency"],"masked":!mem["write"]["mask"].is_null(),
                "read_ports":1,"write_ports":1,"distinct_word_registers":cells.len(),"file":decl["source"],"source":mem["source"]}));
        }
    }
    ensure!(
        !dual || result.aliases.keys().eq(c.owners.keys()),
        "E_STATE: unattributed physical registers"
    );
    Ok(result)
}

pub(super) fn inspect(
    work: &Path,
    meta: &Value,
    graph: &Value,
    intent: &mut Intent,
    p: &Profile,
) -> Result<Inventory> {
    let cells = json_file(&work.join("cells.json"))?;
    let m = &cells["modules"][&intent.top];
    let unit = &graph["definitions"][&intent.top];
    let dual = !intent.spec.is_null() && !intent.crossing;
    let mut c = Circuit::default();
    let endpoints =
        super::endpoints::classify(m, unit, intent, dual && p.device.classify_inactive_ports)?;
    let physical = object(&m["ports"])?;
    ensure!(
        physical.len()
            == entries(&unit["signals"])
                .filter(|(_, s)| !s["direction"].is_null())
                .count(),
        "E_PORT: wrong port count"
    );
    for (name, port) in physical {
        id(name)?;
        let bits = array(&port["bits"])?;
        let signal = &unit["signals"][name];
        ensure!(
            signal["direction"] == port["direction"] && signal["width"] == bits.len(),
            "E_PORT: wrong {name}"
        );
        if intent.clocks.contains_key(name) {
            ensure!(
                c.clock_bits.insert(net(&bits[0])?, name.clone()).is_none(),
                "E_CLOCK: aliased clock {name}"
            );
        } else if !intent.crossing {
            for (i, bit) in bits.iter().enumerate() {
                let label = label(name, bits.len(), i);
                if endpoints["ports"][&label]["status"] != "timed" {
                    continue;
                }
                if port["direction"] == "input" {
                    ensure!(
                        c.starts.insert(net(bit)?, label.clone()).is_none(),
                        "E_PORT: {label}: aliased input"
                    );
                } else {
                    c.ends.insert(label, bit.clone());
                }
            }
        }
    }
    let r = &p.primitive;
    c.cells(m, &cells["modules"], r, intent.crossing)?;
    let mut origins = if intent.crossing {
        Origins::default()
    } else {
        let raw = json_file(&work.join("raw.json"))?;
        origins(m, &raw, meta, graph, &c, dual, &endpoints)?
    };
    let chain_pairs = c.chains(m, r, intent, &origins.resets)?;
    let pairs = if intent.crossing {
        for chain in &intent.chains {
            let unit = &graph["definitions"][string(&meta["paths"][&chain.instance])?];
            for (i, cell) in chain.cells.iter().enumerate() {
                c.owners.insert(cell.clone(), chain.clocks[i].clone());
                let signal = &chain.signals[i];
                let mut alias = unit["signals"][signal]["at"].clone();
                alias["signal"] = json!(format!("{}.{signal}[0]", chain.instance));
                alias["file"] = unit["source"].clone();
                origins.aliases.insert(cell.clone(), vec![alias]);
            }
        }
        super::board::build(work, m, intent, r)?;
        chain_pairs
    } else {
        let pairs = c.pairs()?;
        if dual {
            for budget in array(&meta["timing"]["io_budgets"])? {
                if budget["reset"] == true {
                    let reset = string(&budget["port"])?;
                    let loads = origins
                        .resets
                        .values()
                        .filter(|(pin, _)| pin == reset)
                        .count()
                        + entries(&endpoints["removed_registers"])
                            .filter(|(_, v)| v["reset"] == reset)
                            .count();
                    ensure!(
                        budget["register_bits"] == loads && budget["clocked_memories"] == 0,
                        "E_RESET: {reset}: expected {} reset bits, found {loads}",
                        budget["register_bits"]
                    );
                }
            }
            let expected: BTreeSet<_> = chain_pairs.iter().step_by(2).collect();
            let clock = |name: &str| match name.split_once('/') {
                Some((cell, _)) => &c.owners[cell],
                None => &intent.ports[name].clock,
            };
            let actual: BTreeSet<_> = pairs.iter().filter(|(a, b)| clock(a) != clock(b)).collect();
            ensure!(
                actual == expected,
                "E_CROSSING: expected {expected:?}, got {actual:?}"
            );
            for (a, b) in chain_pairs.iter().skip(1).step_by(2) {
                ensure!(
                    pairs
                        .iter()
                        .filter(|(start, _)| start == a)
                        .map(|(_, end)| end)
                        .eq([b]),
                    "E_CHAIN: wrong {a} fanout"
                );
            }
            for (cell, (reset, _)) in &origins.resets {
                ensure!(
                    pairs
                        .binary_search(&(reset.clone(), format!("{cell}/{}", r.data)))
                        .is_ok(),
                    "E_RESET: {cell}: missing {reset} launch"
                );
            }
        }
        pairs
    };
    let resources = json!({"cells":c.counts,"aliases":origins.aliases,"registers":c.q.len(),"register_clocks":c.owners,
        "pairs":pairs,"sync_controls":origins.resets,"memories":origins.memories});
    Ok(Inventory {
        pairs,
        owners: c.owners,
        resources,
        endpoints,
    })
}

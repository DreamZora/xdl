//! A missing timing path is not evidence for a constant or unused port.
use super::*;
use constraints::label;

fn trace(unit: &Value, mut node: usize, mut bit: usize, removed: &Value) -> Result<Option<Value>> {
    let mut path = vec![];
    let nodes = &unit["nodes"];
    loop {
        let n = &nodes[node];
        path.push([node, bit]);
        let args = &n["args"];
        match string(&n["op"])? {
            "const" => {
                let value = n["value"]
                    .to_string()
                    .parse::<num_bigint::BigUint>()
                    .map_err(|e| format!("E_IR: {e}"))?;
                return Ok(Some(
                    json!({"value":u8::from(value.bit(bit as u64)),"nodes":path,"valid_from":"always"}),
                ));
            }
            "ref" => {
                let name = string(&n["signal"])?;
                let signal = &unit["signals"][name];
                if signal["role"] == "wire" {
                    node = usize_value(&signal["bind"])?;
                    continue;
                }
                let key = format!("{}.{name}[{bit}]", string(&unit["module"])?);
                return Ok(removed.get(&key).map(|row|json!({"value":row["value"],"nodes":path,"register":key,"valid_from":"after_reset"})));
            }
            "bit_at" | "slice" => {
                bit += usize_value(&n["low"])?;
                node = usize_value(&args[0])?;
            }
            "cat" => {
                let low = usize_value(&args[1])?;
                let width = usize_value(&nodes[low]["width"])?;
                if bit < width {
                    node = low;
                } else {
                    node = usize_value(&args[0])?;
                    bit -= width;
                }
            }
            _ => return Ok(None),
        }
    }
}

fn used_inputs(unit: &Value) -> Result<BTreeSet<(String, usize)>> {
    let nodes = &unit["nodes"];
    let mut pending = Vec::new();
    let all = |idx: &Value, stack: &mut Vec<_>| -> Result<()> {
        let i = usize_value(idx)?;
        stack.extend((0..usize_value(&nodes[i]["width"])?).map(|bit| (i, bit)));
        Ok(())
    };
    for row in object(&unit["signals"])?.values() {
        for key in ["drive", "next", "reset_value"] {
            if !row[key].is_null() {
                all(&row[key], &mut pending)?;
            }
        }
    }
    for (_, instance) in entries(&unit["instances"]) {
        for (_, arg) in entries(&instance["inputs"]) {
            all(arg, &mut pending)?;
        }
    }
    let mut seen = BTreeSet::new();
    let mut used = BTreeSet::new();
    while let Some((i, bit)) = pending.pop() {
        if !seen.insert((i, bit)) {
            continue;
        }
        let n = &nodes[i];
        let args = array(&n["args"])?;
        match string(&n["op"])? {
            "ref" => {
                let name = string(&n["signal"])?;
                let row = &unit["signals"][name];
                if row["role"] == "input" {
                    used.insert((name.into(), bit));
                }
                if row["role"] == "wire" {
                    pending.push((usize_value(&row["bind"])?, bit));
                }
            }
            "bit_at" | "slice" => {
                pending.push((usize_value(&args[0])?, bit + usize_value(&n["low"])?))
            }
            "cat" => {
                let low = usize_value(&args[1])?;
                let width = usize_value(&nodes[low]["width"])?;
                pending.push(if bit < width {
                    (low, bit)
                } else {
                    (usize_value(&args[0])?, bit - width)
                });
            }
            _ => {
                for arg in args {
                    all(arg, &mut pending)?;
                }
            }
        }
    }
    Ok(used)
}

pub(super) fn classify(
    module: &Value,
    unit: &Value,
    intent: &Intent,
    allow: bool,
) -> Result<Value> {
    let mut removed = json!({});
    let mut records = json!({});
    let mut counts = BTreeMap::from([
        ("timed", 0usize),
        ("constant", 0),
        ("unused", 0),
        ("missing", 0),
    ]);
    if intent.crossing {
        return Ok(Value::Null);
    }
    if allow {
        for (name, signal) in object(&unit["signals"])? {
            if signal["role"] != "register" {
                continue;
            }
            for (bit, net) in array(&module["netnames"][name]["bits"])?.iter().enumerate() {
                if net.is_u64() {
                    continue;
                }
                let key = format!("{}.{name}[{bit}]", intent.top);
                let domain = &unit["domains"][string(&signal["domain"])?];
                let reset = string(&domain["reset"]["signal"])?;
                ensure!(
                    intent
                        .ports
                        .get(reset)
                        .is_some_and(|p| p.reset && p.clock == domain["clock"]),
                    "E_STATE: {key}: missing reset"
                );
                let mut proof = json!({});
                for field in ["next", "reset_value"] {
                    let value = trace(unit, usize_value(&signal[field])?, bit, &Value::Null)?
                        .ok_or_else(|| format!("E_STATE: {key}: unproved {field}"))?;
                    ensure!(
                        *net == if value["value"] == 1 { "1" } else { "0" },
                        "E_STATE: {key}: {field} mismatch"
                    );
                    proof[field] = value;
                }
                removed[key] = json!({"valid_from":"after_reset","initial":"unknown","value":proof["next"]["value"],"proof":proof,"reset":reset,"clock":domain["clock"]});
            }
        }
    }
    let mut connected = BTreeSet::new();
    for (_, cell) in entries(&module["cells"]) {
        for (_, pins) in entries(&cell["connections"]) {
            connected.extend(array(pins)?.iter().filter_map(Value::as_u64));
        }
    }
    for (_, port) in entries(&module["ports"]) {
        if port["direction"] == "output" {
            connected.extend(array(&port["bits"])?.iter().filter_map(Value::as_u64));
        }
    }
    let uses = if allow {
        used_inputs(unit)?
    } else {
        BTreeSet::new()
    };
    for (name, port) in object(&module["ports"])? {
        if intent.clocks.contains_key(name) {
            continue;
        }
        let bits = array(&port["bits"])?;
        for (bit, net) in bits.iter().enumerate() {
            let pin = label(name, bits.len(), bit);
            let budget = intent
                .ports
                .get(&pin)
                .ok_or_else(|| format!("E_PORT: {pin}"))?;
            let mut status = "timed";
            let mut proof = json!({"net":net,"valid_from":"always"});
            if port["direction"] == "output" && !net.is_u64() {
                ensure!(allow, "E_PATH: {pin}: missing dynamic driver");
                proof = trace(
                    unit,
                    usize_value(&unit["signals"][name]["drive"])?,
                    bit,
                    &removed,
                )?
                .ok_or_else(|| format!("E_PATH: {pin}: missing dynamic driver"))?;
                ensure!(
                    *net == if proof["value"] == 1 { "1" } else { "0" },
                    "E_PORT: {pin}: wrong constant"
                );
                status = "constant";
            } else if port["direction"] == "input"
                && !connected.contains(&net.as_u64().ok_or("E_PORT: invalid input net")?)
            {
                ensure!(
                    allow && !budget.reset && !uses.contains(&(name.clone(), bit)),
                    "E_PATH: {pin}: lost fanout"
                );
                status = "unused";
                proof = json!({"net":net,"valid_from":"not_connected","ir_live_uses":0,"physical_connections":0});
            }
            *counts.entry(status).or_default() += 1;
            records[pin] = json!({"direction":budget.direction,"clock":budget.clock,"status":status,"bit":bit,
                "value":proof["value"],"valid_from":proof["valid_from"],"proof":proof});
        }
    }
    Ok(json!({"ports":records,"counts":counts,"removed_registers":removed}))
}

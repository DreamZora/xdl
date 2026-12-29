//! Match a registered interface twice: first against mapped buses, then
//! against actual pads, global buffers and packed single-bit data pins.
use super::*;

fn wire(cell: &Cell, pin: &str) -> Result<u64, String> {
    match cell.connections.get(pin).map(Vec::as_slice) {
        Some([v]) if v.is_u64() => Ok(v.as_u64().unwrap()),
        _ => Err(format!("expected one connected {}.{pin}", cell.kind)),
    }
}

fn bits(cell: &Cell) -> Result<Parameters, String> {
    cell.parameters
        .iter()
        .map(|(k, v)| {
            u64::from_str_radix(v, 2)
                .map(|x| (k.clone(), x))
                .map_err(|_| format!("nonbinary parameter {k}"))
        })
        .collect()
}

fn one<'a>(
    module: &'a Module,
    kind: &str,
    link: Option<(&str, u64)>,
) -> Result<(&'a str, &'a Cell), String> {
    let mut matches = module
        .cells
        .iter()
        .filter(|(_, c)| c.kind == kind && link.is_none_or(|(pin, n)| wire(c, pin) == Ok(n)));
    match (matches.next(), matches.next()) {
        (Some((name, c)), None) => Ok((name, c)),
        _ => Err(format!("expected a single {kind} at {link:?}")),
    }
}

fn pins(module: &Module, names: &[String], p: &Profile) -> Result<Vec<u64>, String> {
    if module.ports.len() != names.len()
        || names.iter().collect::<BTreeSet<_>>().len() != names.len()
    {
        return Err("unexpected port inventory".into());
    }
    let mut out = vec![];
    for (index, (name, width)) in names
        .iter()
        .zip([1, 1, p.operand_width, p.operand_width, p.result_width])
        .enumerate()
    {
        let port = module
            .ports
            .get(name)
            .ok_or_else(|| format!("missing port {name}"))?;
        if port.direction != if index == 4 { "output" } else { "input" }
            || port.bits.len() != width
            || port.offset != 0
            || port.upto != 0
        {
            return Err(format!("incorrect width, direction or order of {name}"));
        }
        for v in &port.bits {
            out.push(v.as_u64().ok_or("non-wire port")?);
        }
    }
    if out.iter().collect::<BTreeSet<_>>().len() != out.len() {
        return Err("port alias".into());
    }
    Ok(out)
}

fn interface(
    project: &Project,
    top: &Module,
    block: &Cell,
    p: &Profile,
) -> Result<Vec<String>, String> {
    match (
        &project.clock,
        &project.reset,
        &project.operands,
        &project.result,
    ) {
        (Some(c), Some(r), Some([a, b]), Some(y)) => {
            return Ok(vec![c.clone(), r.clone(), a.clone(), b.clone(), y.clone()])
        }
        (None, None, None, None) if project.top.is_none() && project.placement.is_none() => (),
        _ => return Err("specify the complete top-level port contract".into()),
    }
    // Auto mode infers the names only. The full bit-by-bit check below
    // still applies, including operand order and the two control nets.
    let port = |n: u64| {
        top.ports
            .iter()
            .find(|(_, o)| o.bits.first() == Some(&json!(n)))
            .map(|(name, _)| name.clone())
            .ok_or("expected a direct boundary port")
    };
    let reg = &p.register;
    let boundary = |pin: &str, inner: &str, outer: &str| -> Result<_, String> {
        let n = block
            .connections
            .get(pin)
            .and_then(|v| v.first())
            .and_then(Value::as_u64)
            .ok_or_else(|| format!("missing input {pin}"))?;
        let cell = one(top, &reg.cell, Some((inner, n)))?.1;
        Ok((cell, port(wire(cell, outer)?)?))
    };
    let (r, a) = boundary(&p.inputs[0], &reg.output, &reg.input)?;
    Ok(vec![
        port(wire(r, &reg.clock)?)?,
        port(wire(r, &reg.reset)?)?,
        a,
        boundary(&p.inputs[1], &reg.output, &reg.input)?.1,
        boundary(&p.output, &reg.input, &reg.output)?.1,
    ])
}

pub(super) struct Prepared {
    pub bytes: Vec<u8>,
    names: Vec<String>,
    signed: bool,
    params: Parameters,
}

pub(super) fn prepare(
    p: &Profile,
    mode: &Mode,
    project: &Project,
    design: &Netlist,
    sites: &[String],
    net: &[u8],
) -> Result<Prepared, String> {
    let top_name = match project.top.as_deref() {
        Some(name) => name,
        None => {
            let mut tops = design
                .modules
                .iter()
                .filter(|(_, m)| m.cells.values().any(|c| c.kind == p.cell));
            let name = tops.next().ok_or("expected one registered block")?.0;
            if tops.next().is_some() {
                return Err("ambiguous top-level block".into());
            }
            name
        }
    };
    let top = design.module(top_name)?;
    let (name, block) = one(top, &p.cell, None)?;
    if top.cells.len() != 1 + 2 * p.operand_width + p.result_width
        || top
            .cells
            .values()
            .any(|c| c.attributes.contains_key(&p.placement))
    {
        return Err("unexpected cells or existing placement".into());
    }
    let mut params = bits(block)?;
    let signed = match (params.get(&p.signed[0]), params.get(&p.signed[1])) {
        (Some(0), Some(0)) => false,
        (Some(1), Some(1)) => true,
        _ => {
            return Err(format!(
                "mixed or unknown {} and {}",
                p.signed[0], p.signed[1]
            ))
        }
    };
    if signed && u64::from(project.period_ps) * u64::from(p.signed_max_mhz) < 1_000_000 {
        return Err(format!(
            "signed bypass limited to {} MHz, requested {} ps",
            p.signed_max_mhz, project.period_ps
        ));
    }
    let mut expected = p.parameters.clone();
    for key in &p.signed {
        expected.insert(key.clone(), u64::from(signed));
    }
    if params != expected || block.connections.len() != 3 {
        return Err("unsupported block mode or controls".into());
    }
    let names = interface(project, top, block, p)?;
    let ports = pins(top, &names, p)?;
    let mut used: BTreeSet<u64> = ports.iter().copied().collect();
    let mut regs = Vec::new();
    let mut internal = Vec::new();
    let reg = &p.register;
    for (i, bit) in ports[2..].iter().enumerate() {
        let (port, inner) = if i < 2 * p.operand_width {
            (&reg.input, &reg.output)
        } else {
            (&reg.output, &reg.input)
        };
        let (r, c) = one(top, &reg.cell, Some((port, *bit)))?;
        if c.connections.len() != 4
            || wire(c, &reg.clock)? != ports[0]
            || wire(c, &reg.reset)? != ports[1]
            || bits(c)? != reg.parameters
        {
            return Err(format!("invalid clock, reset or register mode at {r}"));
        }
        regs.push(r);
        let signal = wire(c, inner)?;
        if !used.insert(signal) {
            return Err(format!("register alias at {r}"));
        }
        internal.push(json!(signal));
    }
    let mut doc: Value = serde_json::from_slice(net).map_err(|e| e.to_string())?;
    let cells = &mut doc["modules"][top_name]["cells"];
    let pin = &p.output;
    let output = block.connections.get(pin).ok_or("missing output bus")?;
    if output.len() != p.mapped_result || !output.starts_with(&internal[2 * p.operand_width..]) {
        return Err(format!("block output order mismatch: {pin}"));
    }
    for (i, pin) in p.inputs.iter().enumerate() {
        let mut data = internal[i * p.operand_width..(i + 1) * p.operand_width].to_vec();
        let high = if signed {
            data.last().unwrap().clone()
        } else {
            json!("0")
        };
        data.resize(p.mapped_width, high);
        if block.connections.get(pin) != Some(&data) {
            return Err(format!("wrong operand order or extension: {pin}"));
        }
        data[mode.active_width..].fill(json!("0"));
        cells[name]["connections"][pin] = json!(data);
    }
    for (key, value) in &mode.parameters {
        let param = params
            .get_mut(key)
            .ok_or_else(|| format!("unknown mode parameter {key}"))?;
        *param =
            u64::from_str_radix(value, 2).map_err(|_| format!("invalid mode parameter {key}"))?;
        cells[name]["parameters"][key] = json!(value);
    }
    for (cell, site) in regs.into_iter().chain([name]).zip(sites) {
        cells[cell]["attributes"][&p.placement] = json!(site);
    }
    // Keep every input byte in auto mode: cell order affects route tie breaks.
    let bytes = if sites.is_empty() {
        net.to_vec()
    } else {
        serde_json::to_vec(&doc).map_err(|e| e.to_string())?
    };
    Ok(Prepared {
        bytes,
        names,
        signed,
        params,
    })
}

pub(super) struct Boundary {
    pub name: String,
    pub clock: String,
    pub sources: BTreeMap<String, String>,
    pub sinks: Vec<String>,
    pub block: String,
    pub count: usize,
}

pub(super) fn inspect(
    p: &Profile,
    mode: &Mode,
    mapped: &Prepared,
    route: &Netlist,
    sites: &[String],
) -> Result<Boundary, String> {
    let top = route.module("top")?;
    let io = &p.io;
    let ports = pins(top, &mapped.names, p)?;
    let (name, block) = one(top, &p.packed_cell, None)?;
    if bits(block)? != mapped.params {
        return Err("packed mode changed".into());
    }
    let mut signals = Vec::new();
    for (i, n) in ports.into_iter().enumerate() {
        let (label, pad) = one(top, &io.cell, Some((&io.pad, n)))?;
        let (pin, kind) = if i < 2 + 2 * p.operand_width {
            (&io.input, io.input_mode)
        } else {
            (&io.output, io.output_mode)
        };
        let actual = pad
            .parameters
            .get(&io.mode)
            .and_then(|s| u64::from_str_radix(s, 2).ok());
        if actual != Some(kind) {
            return Err(format!("incorrect pad mode {label}"));
        }
        signals.push(wire(pad, pin)?);
    }
    let buffer = |bit| one(top, &io.buffer, Some((&io.buffer_in, bit)));
    let (clock, c) = buffer(signals[0])?;
    let clk = wire(c, &io.buffer_out)?;
    let rst = wire(buffer(signals[1])?.1, &io.buffer_out)?;
    let reg = &p.packed_register;
    let mut regs = Vec::new();
    let mut inner = Vec::new();
    for (i, n) in signals[2..].iter().enumerate() {
        let (boundary, pin) = if i < 2 * p.operand_width {
            (&reg.input, &reg.output)
        } else {
            (&reg.output, &reg.input)
        };
        let (label, c) = one(top, &reg.cell, Some((boundary, *n)))?;
        if c.connections.values().filter(|b| !b.is_empty()).count() != 4
            || bits(c)? != reg.parameters
            || clk == rst
            || wire(c, &reg.clock)? != clk
            || wire(c, &reg.reset)? != rst
        {
            return Err(format!("invalid packed register {label}"));
        }
        inner.push(wire(c, pin)?);
        regs.push(label.to_owned());
    }
    if regs.iter().collect::<BTreeSet<_>>().len() != regs.len()
        || inner.iter().collect::<BTreeSet<_>>().len() != inner.len()
    {
        return Err("packed register alias".into());
    }
    for (cell, site) in regs.iter().map(String::as_str).chain([name]).zip(sites) {
        if top.cells[cell].attributes.get(&p.packed_placement) != Some(site) {
            return Err(format!("misplaced {cell}, expected {site}"));
        }
    }
    let mut sources = BTreeMap::new();
    let active = if mapped.signed {
        mode.active_width
    } else {
        p.operand_width
    };
    for (side, key) in p.inputs.iter().enumerate() {
        for bit in 0..active {
            let pin = format!("{key}{}{bit}", p.separator);
            let i = side * p.operand_width + bit.min(p.operand_width - 1);
            if wire(block, &pin)? != inner[i] {
                return Err(format!("packed source mismatch at {pin}"));
            }
            sources.insert(pin, regs[i].clone());
        }
    }
    for bit in 0..p.mapped_result {
        let pin = format!("{}{}{bit}", p.output, p.separator);
        let signal = wire(block, &pin)?;
        if bit < p.result_width && signal != inner[2 * p.operand_width + bit] {
            return Err(format!("packed capture mismatch at {pin}"));
        }
    }
    if block.connections.values().filter(|v| !v.is_empty()).count()
        != sources.len() + p.mapped_result
    {
        return Err("unexpected packed block controls".into());
    }
    let index = usize::from(mapped.signed);
    Ok(Boundary {
        name: name.into(),
        clock: clock.into(),
        sources,
        sinks: regs.split_off(2 * p.operand_width),
        block: mode.blocks[index].clone(),
        count: mode.path_counts[index],
    })
}

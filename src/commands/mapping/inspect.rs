//! Match instantiated Xumi operations to word-level cells and then to live
//! technology cells. A resource count alone is not evidence of connectivity.
use super::profile::{identifier, Capability, Profile};
use crate::commands::replay::netlist::{Cell, Module};
use serde::Serialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use xumi::ir::{Bin, Op, ReadMode};
use xumi::project::Build;

#[derive(Serialize)]
pub(super) struct Operation {
    instance: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    bank: Option<String>,
    op: &'static str,
    shape: [usize; 2],
    source: String,
    at: xumi::Span,
}

pub(super) type Uses = BTreeMap<String, Vec<Operation>>;

pub(super) fn operations(build: &Build, profile: &Profile) -> Result<Uses, String> {
    if !identifier(&build.top) {
        return Err(format!("invalid synthesis top {:?}", build.top));
    }
    let mut result = Uses::new();
    let caps = &profile.capabilities;
    if caps.is_empty() {
        return Ok(result);
    }
    let mut todo = vec![(build.top.clone(), &build.top)];
    while let Some((path, symbol)) = todo.pop() {
        let unit = &build.definitions[symbol].design;
        for child in &unit.instances {
            todo.push((format!("{path}.{}", child.name), &child.definition));
        }
        let mut add = |key: &str,
                       op: &'static str,
                       shape,
                       at: xumi::Span,
                       bank: Option<&str>|
         -> Result<(), String> {
            let cap = &caps[key];
            if !cap.modes.iter().any(|mode| mode == op) || !cap.shapes.contains(&shape) {
                return Err(format!(
                    "{}:{}:{}: unsupported {key} {op} {shape:?} at {path}",
                    unit.source, at.line, at.column
                ));
            }
            result.entry(key.into()).or_default().push(Operation {
                instance: path.clone(),
                bank: bank.filter(|_| cap.bank_suffix.is_some()).map(|name| {
                    match path.split_once('.') {
                        None => name.to_owned(),
                        Some((_, parent)) => format!("{parent}.{name}"),
                    }
                }),
                op,
                shape,
                at,
                source: unit.source.clone(),
            });
            Ok(())
        };
        if caps.contains_key("product") {
            for node in &unit.nodes {
                if let Op::Binary(op @ (Bin::SMul | Bin::UMul), a, b) = node.op {
                    let shape = [unit.nodes[a].ty.width(), unit.nodes[b].ty.width()];
                    let mode = if op == Bin::SMul { "smul" } else { "umul" };
                    add("product", mode, shape, node.at, None)?;
                }
            }
        }
        if caps.contains_key("ram") {
            for mem in &unit.memories {
                if mem.write.is_none() {
                    return Err(format!(
                        "cannot identify a ROM as RAM at {path}.{}",
                        mem.name
                    ));
                }
                let mode = match mem.read.mode {
                    ReadMode::Old => "read_old",
                    ReadMode::New => "read_new",
                    ReadMode::Disjoint => "read_disjoint",
                    ReadMode::Now => "read_now",
                };
                add("ram", mode, [mem.width, mem.depth], mem.at, Some(&mem.name))?;
            }
        }
    }
    for key in caps.keys() {
        if !result.contains_key(key) {
            return Err(format!("no {key} in Xumi"));
        }
    }
    // The memory packer can erase source positions. Do not assign a physical
    // block to a specific memory if multiple origins would be possible.
    if result
        .get("ram")
        .is_some_and(|uses| uses.len() != 1 && caps["ram"].bank_suffix.is_none())
    {
        return Err("expected a single RAM for unambiguous attribution".into());
    }
    Ok(result)
}

// Exact identity rather than sorted position: identical shapes can have
// different writers. Pin/behavior checks are still required for connectivity.
fn banks(
    raw: &Module,
    mapped: &Module,
    cap: &Capability,
    rows: &[Operation],
    suffix: &str,
) -> Result<(), String> {
    let mut pending: BTreeMap<_, _> = rows
        .iter()
        .filter_map(|row| row.bank.as_deref().map(|bank| (bank, row.shape)))
        .collect();
    if pending.len() != rows.len() {
        return Err("ambiguous RAM bank names".into());
    }
    for cell in raw.cells.values().filter(|c| c.kind == "$mem_v2") {
        let bank = cell
            .parameters
            .get("MEMID")
            .and_then(|s| s.strip_prefix('\\'))
            .ok_or("missing RAM MEMID")?;
        let shape = [parameter(cell, "WIDTH")?, parameter(cell, "SIZE")?];
        if pending.remove(bank) != Some(shape) {
            return Err(format!("unexpected RTLIL bank {bank} with shape {shape:?}"));
        }
        let block = format!("{bank}{suffix}");
        if !mapped.cells.get(&block).is_some_and(|c| c.kind == cap.cell) {
            return Err(format!("{bank}: expected {} at {block}", cap.cell));
        }
    }
    if let Some((bank, _)) = pending.first_key_value() {
        return Err(format!("missing RTLIL bank {bank}"));
    }
    Ok(())
}

fn parameter(cell: &Cell, key: &str) -> Result<usize, String> {
    cell.parameters
        .get(key)
        .and_then(|s| usize::from_str_radix(s, 2).ok())
        .ok_or_else(|| format!("invalid or missing {}.{key}", cell.kind))
}

fn origin(cell: &Cell) -> Result<&str, String> {
    cell.attributes
        .get("src")
        .map(String::as_str)
        .filter(|s| !s.is_empty())
        .ok_or_else(|| format!("missing source on {}", cell.kind))
}

type Origins<'a> = BTreeMap<(&'a str, usize), usize>;

fn word_cells<'a>(raw: &'a Module, key: &str, uses: &[Operation]) -> Result<Origins<'a>, String> {
    let mut origins = Origins::new();
    let mut expected = BTreeMap::<_, usize>::new();
    for row in uses {
        *expected
            .entry((row.shape, usize::from(row.op == "smul")))
            .or_default() += 1;
    }
    let mut actual = BTreeMap::<_, usize>::new();
    for cell in raw.cells.values() {
        let (shape, sign) = match (key, cell.kind.as_str()) {
            ("product", "$mul") => {
                let a = parameter(cell, "A_WIDTH")?;
                let b = parameter(cell, "B_WIDTH")?;
                let sign = parameter(cell, "A_SIGNED")?;
                if sign > 1
                    || sign != parameter(cell, "B_SIGNED")?
                    || a.checked_add(b) != Some(parameter(cell, "Y_WIDTH")?)
                {
                    return Err("wrong product mode or result width".into());
                }
                let site = origin(cell)?.split('|').next().unwrap();
                *origins.entry((site, sign)).or_default() += 1;
                ([a, b], sign)
            }
            ("ram", "$mem_v2") => {
                if parameter(cell, "WR_PORTS")? != 1 || parameter(cell, "RD_PORTS")? != 1 {
                    return Err("wrong memory ports".into());
                }
                ([parameter(cell, "WIDTH")?, parameter(cell, "SIZE")?], 0)
            }
            _ => continue,
        };
        *actual.entry((shape, sign)).or_default() += 1;
    }
    if expected != actual {
        return Err(format!(
            "missing or changed {key} in RTLIL: expected {expected:?}, got {actual:?}"
        ));
    }
    Ok(origins)
}

fn check_origin<'a>(
    name: &str,
    cell: &'a Cell,
    cap: &Capability,
    origins: &mut Origins<'a>,
) -> Result<(), String> {
    for (key, value) in cap.parameters.iter().flatten() {
        let actual = parameter(cell, key)?;
        if actual != *value {
            return Err(format!("{name}.{key}: expected {value}, got {actual}"));
        }
    }
    if let Some([a, b]) = &cap.sign_parameters {
        let sign = parameter(cell, a)?;
        let sites: BTreeSet<_> = origin(cell)?
            .split('|')
            .filter(|&site| origins.get(&(site, sign)).is_some_and(|&n| n != 0))
            .collect();
        if sites.len() != 1 || sign != parameter(cell, b)? {
            return Err(format!("wrong product origin or sign: {name}"));
        }
        let &site = sites.first().unwrap();
        *origins.get_mut(&(site, sign)).unwrap() -= 1;
    }
    Ok(())
}

// Traverse each driver at most once. This is structural reachability across
// registers, not a claim about sensitization or cycle latency.
fn live_bits(module: &Module) -> Result<BTreeSet<u64>, String> {
    let mut drivers = BTreeMap::new();
    let mut pending = Vec::new();
    for port in module.ports.values().filter(|p| p.direction == "output") {
        pending.extend(port.bits.iter().filter_map(Value::as_u64));
    }
    for (name, cell) in &module.cells {
        for (pin, bits) in &cell.connections {
            match cell.port_directions.get(pin).map(String::as_str) {
                Some("output") => {
                    for bit in bits.iter().filter_map(Value::as_u64) {
                        drivers.insert(bit, name);
                    }
                }
                Some("input" | "inout") => {}
                _ => return Err(format!("missing direction: {name}.{pin}")),
            }
        }
    }
    let mut seen = BTreeSet::new();
    let mut live = BTreeSet::new();
    while let Some(bit) = pending.pop() {
        if !live.insert(bit) {
            continue;
        }
        if let Some(&name) = drivers.get(&bit) {
            if seen.insert(name) {
                let cell = &module.cells[name];
                for (pin, bits) in &cell.connections {
                    if cell.port_directions[pin] == "input" {
                        pending.extend(bits.iter().filter_map(Value::as_u64));
                    }
                }
            }
        }
    }
    Ok(live)
}

pub(super) fn inspect(
    raw: &Module,
    mapped: &Module,
    profile: &Profile,
    uses: &Uses,
) -> Result<Value, String> {
    if raw.ports.len() != mapped.ports.len()
        || raw.ports.iter().any(|(key, p)| {
            !mapped.ports.get(key).is_some_and(|q| {
                p.direction == q.direction
                    && p.bits.len() == q.bits.len()
                    && p.offset == q.offset
                    && p.upto == q.upto
            })
        })
    {
        return Err("mapped interface changed".into());
    }
    let mut matches = json!({});
    if uses.is_empty() {
        if raw
            .cells
            .values()
            .any(|c| matches!(c.kind.as_str(), "$mul" | "$mem_v2"))
        {
            return Err("unexpected word operation in direct gates".into());
        }
        return Ok(matches);
    }
    let live = live_bits(mapped)?;
    for (key, cap) in &profile.capabilities {
        let rows = &uses[key];
        let mut origins = word_cells(raw, key, rows)?;
        if let Some(suffix) = &cap.bank_suffix {
            banks(raw, mapped, cap, rows, suffix)?;
        }
        let cells: Vec<_> = mapped
            .cells
            .iter()
            .filter(|(_, c)| c.kind == cap.cell)
            .collect();
        if cells.len() != rows.len() {
            return Err(format!(
                "{key} expected {} {}, found {}",
                rows.len(),
                cap.cell,
                cells.len()
            ));
        }
        let pin = &cap.output;
        for (name, cell) in cells {
            check_origin(name, cell, cap, &mut origins)?;
            let outputs = cell
                .connections
                .get(pin)
                .filter(|_| cell.port_directions.get(pin).is_some_and(|d| d == "output"))
                .ok_or_else(|| format!("missing {name}.{pin}"))?;
            let used: BTreeSet<_> = outputs
                .iter()
                .filter_map(Value::as_u64)
                .filter(|b| live.contains(b))
                .collect();
            if used.is_empty() {
                return Err(format!("disconnected {name}.{pin}"));
            }
            matches[key][name] = json!({"pin":pin, "live_bits":used.len()});
        }
        if origins.values().any(|&n| n != 0) {
            return Err("missing product origin".into());
        }
    }
    Ok(matches)
}

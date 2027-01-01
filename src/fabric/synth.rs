//! Technology map an expanded hardware graph directly into fabric cells.
//! No text netlist or simulator is involved. The arithmetic decomposition
//! is the same one used for direct generic gate emission.
mod heterogeneous;
mod lut;
mod memory;

use super::{Cell, Circuit, Device, Net};
use crate::ir::{Bin, Design, Edge, Op, ResetMode, Role, Signal, Type};
use crate::rtlil::bits::{binary, Logic};
use lut::{Network, LOW};
use memory::Bank;
use std::collections::HashMap;

type Word = Vec<Net>;

fn bus<'a>(prefix: &'a str, word: &'a [Net]) -> impl Iterator<Item = (String, Net)> + 'a {
    word.iter()
        .enumerate()
        .map(move |(i, &net)| (format!("{prefix}{i}"), net))
}

fn label(signal: &Signal, bit: usize) -> String {
    if signal.ty.width() == 1 {
        signal.name.clone()
    } else {
        format!("{}[{bit}]", signal.name)
    }
}

#[derive(Clone, Copy)]
struct Clock {
    pin: Net,
    reset: Option<Net>,
}

impl Clock {
    fn sample(self, logic: &mut Network, name: String, data: Net, q: Net, init: Net) {
        let d = match self.reset {
            Some(reset) => logic.choose(reset, init, data),
            None => data,
        };
        logic.dff(name, self.pin, d, q);
    }
}

/// Synthesize the checked, instance-expanded design returned by
/// `Build::simulation_design`. Placement checks physical mode conflicts.
pub fn synthesize(design: &Design, device: &Device) -> Result<Circuit, String> {
    let mut candidates = alternatives(design, device)?;
    Ok(candidates.swap_remove(0).1)
}

/// Produce logical covers of the same expanded design. Schema 1 has exactly
/// its original cover. A cover is not a certificate of physical feasibility:
/// actual resources, shared bits, pin access and timing belong to placement.
pub fn alternatives(design: &Design, device: &Device) -> Result<Vec<(String, Circuit)>, String> {
    if !design.instances.is_empty() {
        return Err("fabric synthesis requires an instance-expanded design".into());
    }
    if design.latch.is_some() {
        return Err("no level-sensitive storage mode in this fabric schema".into());
    }
    if device.schema != 2 && !(2..=8).contains(&device.lut_inputs) {
        return Err("fabric requires LUT arity in 2..=8".into());
    }

    let mut modes = HashMap::new();
    for site in &device.sites {
        *modes.entry(site.kind.as_str()).or_insert(0usize) += 1;
    }
    let mut logic = if device.schema == 2 {
        Network::gates()
    } else {
        Network::new(device.lut_inputs)
    };
    let mut wires = HashMap::new();
    // Bound the actual expanded work, not the width of an individual value.
    let mut budget = 1 << 20;
    let mut charge = |count, line| -> Result<(), String> {
        budget = usize::checked_sub(budget, count).ok_or_else(|| {
            format!(
                "{}:{line}: native synthesis exceeds 1048576 expanded bit operations",
                design.source
            )
        })?;
        Ok(())
    };

    // Allocate state outputs before evaluating their fan-in. Each copy in
    // the expanded hierarchy gets fresh wires, even for identical equations.
    for s in &design.signals {
        charge(s.ty.width(), s.at.line)?;
        match s.role {
            Role::Input => {
                let kind = if s.ty == Type::Clock {
                    "clock"
                } else {
                    "input"
                };
                let word = logic.word(s.ty.width());
                for (i, &net) in word.iter().enumerate() {
                    logic.cells.push(Cell {
                        name: label(s, i),
                        kind: kind.into(),
                        outputs: [("O".into(), net)].into(),
                        ..Cell::default()
                    });
                }
                wires.insert(s.name.as_str(), word);
            }
            Role::Reg { .. } | Role::SyncLevel { .. } => {
                wires.insert(s.name.as_str(), logic.word(s.ty.width()));
            }
            Role::InstanceOutput | Role::Released => {
                return Err(format!(
                    "{}:{}: unsupported state {}",
                    design.source, s.at.line, s.name
                ));
            }
            _ => (),
        }
    }
    let mut clocks = HashMap::new();
    for (key, domain) in &design.domains {
        if domain.edge != Edge::Rising || domain.mode != ResetMode::Sync {
            return Err(format!(
                "{}:{}: domain {key} needs {:?} edge, {:?} reset; fabric dff is rising-edge with synchronous or no reset",
                design.source, domain.at.line, domain.edge, domain.mode
            ));
        }
        let reset = domain.reset.as_ref().map(|name| {
            let pin = wires[name.as_str()][0];
            if domain.active_high {
                pin
            } else {
                logic.invert(pin)
            }
        });
        clocks.insert(
            key.as_str(),
            Clock {
                pin: wires[domain.clock.as_str()][0],
                reset,
            },
        );
    }
    let mut banks = Vec::new();
    for memory in &design.memories {
        charge(memory.width.saturating_mul(memory.depth), memory.at.line)?;
        let bank = Bank::allocate(memory, clocks[memory.domain.as_str()], &mut logic, &modes)?;
        wires.insert(memory.read.name.as_str(), bank.result(&mut logic));
        banks.push(bank);
    }

    let bindings: HashMap<_, _> = design
        .signals
        .iter()
        .filter_map(|s| match s.role {
            Role::Let { bind } => Some((s.name.as_str(), bind)),
            _ => None,
        })
        .collect();
    let mut values: Vec<Word> = Vec::with_capacity(design.nodes.len());
    for (id, node) in design.nodes.iter().enumerate() {
        let width = node.ty.width();
        charge(width, node.at.line)?;
        let bits = match &node.op {
            Op::Ref(name) => wires
                .get(name.as_str())
                .or_else(|| values.get(*bindings.get(name.as_str())?))
                .ok_or_else(|| {
                    format!(
                        "{}:{}: unresolved binding {name}",
                        design.source, node.at.line
                    )
                })?
                .clone(),
            Op::Const(n) => (0..width).map(|i| usize::from(n.bit(i as u64))).collect(),
            Op::Slice { value, low } => values[*value][*low..*low + width].to_vec(),
            Op::Not(a) => values[*a].iter().map(|&n| logic.invert(n)).collect(),
            Op::Mux(c, t, f) => values[*t]
                .iter()
                .zip(&values[*f])
                .map(|(&yes, &no)| logic.choose(values[*c][0], yes, no))
                .collect(),
            Op::Binary(op, a, b) => {
                let (left, right) = (&values[*a], &values[*b]);
                let hard =
                    (*op == Bin::UMul).then(|| format!("umul_{}x{}", left.len(), right.len()));
                if let Some(kind) = hard.filter(|k| modes.get(k.as_str()).is_some_and(|&n| n > 0)) {
                    *modes
                        .get_mut(kind.as_str())
                        .expect("available product mode") -= 1;
                    let result = logic.word(width);
                    logic.cells.push(Cell {
                        name: format!("$mul{id}"),
                        kind,
                        inputs: bus("A", left).chain(bus("B", right)).collect(),
                        outputs: bus("Q", &result).collect(),
                        params: vec![],
                    });
                    result
                } else {
                    if matches!(op, Bin::UMul | Bin::SMul) {
                        charge(left.len().saturating_mul(right.len()), node.at.line)?;
                    }
                    binary(&mut logic, *op, left, right)
                }
            }
        };
        debug_assert_eq!(bits.len(), width);
        values.push(bits);
    }

    for bank in banks {
        bank.connect(&mut logic, &values)?;
    }
    for s in &design.signals {
        match &s.role {
            Role::Output { drive } => {
                for (i, &net) in values[*drive].iter().enumerate() {
                    logic.cells.push(Cell {
                        kind: "output".into(),
                        name: label(s, i),
                        inputs: [("I".into(), net)].into(),
                        ..Cell::default()
                    });
                }
            }
            Role::Reg { next, reset } => {
                let clock = clocks[s.domain.as_deref().expect("checked register domain")];
                for (i, &q) in wires[s.name.as_str()].iter().enumerate() {
                    let init = reset.map_or(LOW, |id| values[id][i]);
                    clock.sample(&mut logic, label(s, i), values[*next][i], q, init);
                }
            }
            Role::SyncLevel { source, .. } => {
                let clock = clocks[s.domain.as_deref().expect("checked destination domain")];
                let first = logic.net();
                let data = wires
                    .get(source.as_str())
                    .map_or_else(|| values[bindings[source.as_str()]][0], |word| word[0]);
                clock.sample(&mut logic, format!("{}$meta", s.name), data, first, LOW);
                clock.sample(
                    &mut logic,
                    s.name.clone(),
                    first,
                    wires[s.name.as_str()][0],
                    LOW,
                );
            }
            _ => (),
        }
    }
    let candidates = if device.schema == 2 {
        heterogeneous::covers(logic, device)?
    } else {
        vec![("legacy".into(), logic.finish())]
    };
    if let Some(cell) = candidates[0]
        .1
        .cells
        .iter()
        .find(|cell| !modes.contains_key(cell.kind.as_str()))
    {
        return Err(format!(
            "{}: no {} mode for {}",
            design.module, cell.kind, cell.name
        ));
    }
    Ok(candidates)
}

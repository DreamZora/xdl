//! Technology map an expanded hardware graph directly into fabric cells.
//! No text netlist or simulator is involved. The arithmetic decomposition
//! is the same one used for direct generic gate emission.
mod adders;
mod controls;
mod guarded;
mod heterogeneous;
mod lut;
mod memory;
mod products;
mod registered;
mod tree;
pub use tree::validate_tree;

use super::{Cell, Circuit, Device, Net};
use crate::ir::{Bin, Design, Edge, Op, ResetMode, Role, Signal, Type};
use crate::rtlil::bits::{binary, Logic};
use lut::{Network, HIGH, LOW};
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
struct ResetPin {
    pin: Net,
    active_high: bool,
}

#[derive(Clone, Copy)]
struct Clock {
    pin: Net,
    falling: bool,
    // Active-high qualification for synchronous D muxes and memory requests.
    reset: Option<Net>,
    // Drives the real asynchronous control, never a data-path mux.
    asynchronous: Option<ResetPin>,
}

impl Clock {
    fn sample(self, logic: &mut Network, name: String, data: Net, q: Net, init: Net) {
        if let Some(reset) = self.asynchronous {
            logic.adff(name, self, data, q, reset, init == HIGH);
        } else {
            let d = match self.reset {
                Some(reset) => logic.choose(reset, init, data),
                None => data,
            };
            logic.dff(name, self.pin, d, q, self.falling);
        }
    }

    // One chain per root domain in the expanded hierarchy. Both stages
    // assert with the raw input; consumers see the old second Q on edge 2.
    fn synchronize(&mut self, logic: &mut Network, domain: &str) {
        let mut data = LOW;
        for stage in 0..2 {
            let q = logic.net();
            self.sample(
                logic,
                format!("xumi${domain}$release[{stage}]"),
                data,
                q,
                HIGH,
            );
            data = q;
        }
        self.asynchronous = Some(ResetPin {
            pin: data,
            active_high: true,
        });
        // Writes coincident with external assertion must be inhibited even
        // before the assertion has propagated through the release flops.
        self.reset = Some(logic.or(self.reset.expect("async_sync input"), data));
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

    // The named mapper needs the complete supply for alternative covers.
    // Schema 1 only consults hard modes before the live circuit is known.
    let mut modes = HashMap::new();
    let memories = !design.memories.is_empty();
    let products = device.schema == 1
        && design
            .nodes
            .iter()
            .any(|n| matches!(n.op, Op::Binary(Bin::UMul, _, _)));
    if device.schema != 1 || memories || products {
        for site in &device.sites {
            let kind = site.kind.as_str();
            if device.schema != 1
                || memories && kind.starts_with("ram_")
                || products && kind.starts_with("umul_")
            {
                *modes.entry(kind).or_insert(0usize) += 1;
            }
        }
    }
    let bindings: HashMap<_, _> = design
        .signals
        .iter()
        .filter_map(|s| match s.role {
            Role::Let { bind } => Some((s.name.as_str(), bind)),
            _ => None,
        })
        .collect();
    if device.schema == 2
        && modes
            .keys()
            .any(|k| k.starts_with("product:") || k.starts_with("clocked_product:"))
        && design
            .nodes
            .iter()
            .any(|n| matches!(n.op, Op::Binary(Bin::UMul | Bin::SMul, _, _)))
    {
        return products::covers(design, &bindings, &modes, |plan| {
            lower(design, device, modes.clone(), &bindings, plan)
        });
    }
    lower(design, device, modes, &bindings, &products::Plan::default())
}

fn lower(
    design: &Design,
    device: &Device,
    modes: HashMap<&str, usize>,
    bindings: &HashMap<&str, usize>,
    plan: &products::Plan,
) -> Result<Vec<(String, Circuit)>, String> {
    if device.schema == 2 && modes.keys().any(|k| k.starts_with("adder:")) {
        return adders::covers(design, bindings, &modes, |chains| {
            lower_banks(design, device, modes.clone(), bindings, plan, chains)
        });
    }
    lower_banks(design, device, modes, bindings, plan, &adders::Plan::new())
}

fn lower_banks(
    design: &Design,
    device: &Device,
    modes: HashMap<&str, usize>,
    bindings: &HashMap<&str, usize>,
    plan: &products::Plan,
    chains: &adders::Plan<'_>,
) -> Result<Vec<(String, Circuit)>, String> {
    let guarded = if device.schema == 2 {
        guarded::analyze(design, bindings)
    } else {
        guarded::Plan::new()
    };
    let lower = |modes, banks: &[memory::Plan], proof: &guarded::Plan| {
        lower_plan(
            design,
            device,
            modes,
            bindings,
            plan,
            (banks, chains, proof),
        )
    };
    if device.schema == 2 && !design.memories.is_empty() {
        return memory::covers(design, bindings, &modes, |banks| {
            guarded::covers(design, device, &guarded, |proof| {
                lower(modes.clone(), banks, proof)
            })
        });
    }
    if guarded.is_empty() {
        return lower(modes, &[], &guarded);
    }
    guarded::covers(design, device, &guarded, |proof| {
        lower(modes.clone(), &[], proof)
    })
}

fn lower_plan<'d>(
    design: &Design,
    device: &'d Device,
    mut modes: HashMap<&'d str, usize>,
    bindings: &HashMap<&str, usize>,
    plan: &products::Plan,
    (memories, chains, guarded): (&[memory::Plan], &adders::Plan<'_>, &guarded::Plan),
) -> Result<Vec<(String, Circuit)>, String> {
    let mut logic = if device.schema == 2 {
        Network::gates()
    } else {
        Network::new(device.lut_inputs)
    };
    let mut wires = HashMap::new();
    let mut releases = Vec::new();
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
            Role::Released if device.schema == 2 => releases.push(s),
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
        if domain.edge == Edge::Both
            || (device.schema != 2
                && (domain.edge != Edge::Rising || domain.mode != ResetMode::Sync))
        {
            let reason = if device.schema == 2 {
                "register modes require one active edge"
            } else {
                "fabric dff is rising-edge with synchronous or no reset"
            };
            return Err(format!(
                "{}:{}: domain {key} needs {:?} edge, {:?} reset; {reason}",
                design.source, domain.at.line, domain.edge, domain.mode
            ));
        }
        let raw = domain.reset.as_ref().map(|name| wires[name.as_str()][0]);
        let mut clock = Clock {
            pin: wires[domain.clock.as_str()][0],
            falling: domain.edge == Edge::Falling,
            reset: raw.map(|pin| {
                if domain.active_high {
                    pin
                } else {
                    logic.invert(pin)
                }
            }),
            asynchronous: (domain.mode != ResetMode::Sync).then(|| ResetPin {
                pin: raw.expect("checked asynchronous domain"),
                active_high: domain.active_high,
            }),
        };
        if domain.mode == ResetMode::AsyncSync {
            charge(2, domain.at.line)?;
            clock.synchronize(&mut logic, key);
        }
        clocks.insert(key.as_str(), clock);
    }
    for signal in releases {
        let clock = clocks[signal.domain.as_deref().expect("checked release domain")];
        let local = clock.asynchronous.expect("async_sync release");
        wires.insert(signal.name.as_str(), vec![logic.invert(local.pin)]);
    }
    let mut banks = Vec::new();
    for (index, memory) in design.memories.iter().enumerate() {
        if clocks[memory.domain.as_str()].falling {
            return Err(format!(
                "{}:{}: memory {} requires a rising read edge",
                design.source, memory.at.line, memory.name
            ));
        }
        charge(memory.width.saturating_mul(memory.depth), memory.at.line)?;
        let bank = Bank::allocate(
            memory,
            clocks[memory.domain.as_str()],
            &mut logic,
            &modes,
            memories.get(index).copied(),
        )?;
        wires.insert(memory.read.name.as_str(), bank.result(&mut logic));
        banks.push(bank);
    }

    let mut values: Vec<Word> = Vec::with_capacity(design.nodes.len());
    for (id, node) in design.nodes.iter().enumerate() {
        let width = node.ty.width();
        charge(width, node.at.line)?;
        if plan.needed.get(id) == Some(&false) {
            values.push(Vec::new());
            continue;
        }
        if let Some(binding) = plan.bindings.get(&id) {
            let result = binding.emit(id, &values, &mut logic);
            debug_assert_eq!(result.len(), width);
            values.push(result);
            continue;
        }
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
            Op::Mux(c, t, f) => {
                let bypass = guarded.get(&id);
                values[*t]
                    .iter()
                    .zip(&values[*f])
                    .enumerate()
                    .map(|(i, (&yes, &no))| {
                        if let Some(proof) = bypass.filter(|entry| entry.lanes[i]) {
                            values[proof.data][i]
                        } else {
                            logic.choose(values[*c][0], yes, no)
                        }
                    })
                    .collect()
            }
            Op::Binary(op, a, b) => {
                let (left, right) = (&values[*a], &values[*b]);
                let hard =
                    (*op == Bin::UMul).then(|| format!("umul_{}x{}", left.len(), right.len()));
                if let Some(chain) = chains.get(&id) {
                    chain.emit(id, *op == Bin::AddWide, &values, &mut logic)
                } else if let Some(kind) =
                    hard.filter(|k| modes.get(k.as_str()).is_some_and(|&n| n > 0))
                {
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

    let mut controls = Vec::new();
    for bank in banks {
        if let Some(pins) = bank.connect(&mut logic, &values)? {
            controls.push(pins);
        }
    }
    let use_controls = device.schema == 2
        && modes
            .keys()
            .any(|kind| kind.starts_with("sdff_") || kind.contains("_ce_"));
    let mut dedicated = Vec::new();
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
                if plan.unused_registers.contains(&s.name) {
                    continue;
                }
                let key = s.domain.as_deref().expect("checked register domain");
                let clock = clocks[key];
                if let Some(state) = plan.states.get(&s.name) {
                    state.emit(&s.name, clock, &wires[s.name.as_str()], &values, &mut logic);
                    continue;
                }
                let hold = if use_controls {
                    controls::feedback(design, bindings, *next)
                } else {
                    None
                };
                let domain = &design.domains[key];
                let control = clock.asynchronous.or_else(|| {
                    domain.reset.as_ref().map(|pin| ResetPin {
                        pin: wires[pin.as_str()][0],
                        active_high: domain.active_high,
                    })
                });
                for (i, &q) in wires[s.name.as_str()].iter().enumerate() {
                    let init = reset.map_or(LOW, |id| values[id][i]);
                    clock.sample(&mut logic, label(s, i), values[*next][i], q, init);
                    if use_controls {
                        let request = controls::Request {
                            clock,
                            control,
                            init,
                            next: values[*next][i],
                            enable: hold.and_then(|mux| mux.enable(&values, i, q)),
                        };
                        let index = logic.cells.len() - 1;
                        if let Some(mapped) = request.direct(&logic.cells[index], &modes) {
                            dedicated.push((index, mapped));
                        }
                    }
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
        let mut pins = Vec::new();
        if !dedicated.is_empty() {
            let mut variant = logic.fork_for_cover();
            for (index, cell) in dedicated {
                variant.cells[index] = cell;
            }
            if let Ok(direct) = memory::control_covers(variant, device, controls.clone()) {
                for (name, circuit) in direct {
                    if circuit
                        .cells
                        .iter()
                        .all(|c| modes.contains_key(c.kind.as_str()))
                    {
                        pins.push((format!("{name}-control-pins"), circuit));
                    }
                }
            }
        }
        let ordinary = memory::control_covers(logic, device, controls);
        if pins.is_empty() {
            ordinary?
        } else {
            if let Ok(others) = ordinary {
                pins.extend(others.into_iter().filter(|(_, circuit)| {
                    circuit
                        .cells
                        .iter()
                        .all(|c| modes.contains_key(c.kind.as_str()))
                }));
            }
            pins
        }
    } else {
        vec![("legacy".into(), logic.finish())]
    };
    // Presence, not remaining capacity: the last multiplier can have been
    // consumed. Resolve each live mode once and preserve first-error order.
    for cell in &candidates[0].1.cells {
        if modes.contains_key(cell.kind.as_str()) {
            continue;
        }
        if device.schema == 1 {
            if let Some(site) = device.sites.iter().find(|site| site.kind == cell.kind) {
                modes.insert(site.kind.as_str(), 1);
                continue;
            }
        }
        let edge = if cell.kind.ends_with("_falling") {
            " (Falling edge)"
        } else {
            ""
        };
        return Err(format!(
            "{}: no {} mode for {}{edge}",
            design.module, cell.kind, cell.name
        ));
    }
    Ok(candidates)
}

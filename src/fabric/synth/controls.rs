//! Route a register's enable and reset directly when its declared mode
//! matches. The original feedback equation remains a separate candidate.
use super::{memory, Cell, Circuit, Clock, Design, Device, Net, Network, Op, ResetPin, Word, HIGH};
use crate::fabric::{register_kind, ResetControl};
use std::collections::HashMap;

#[derive(Clone, Copy)]
pub(super) struct Feedback {
    select: usize,
    inverted: bool,
    yes: usize,
    no: usize,
}

pub(super) fn feedback(
    design: &Design,
    bindings: &HashMap<&str, usize>,
    next: usize,
) -> Option<Feedback> {
    let origin = |mut id: usize| {
        while let Op::Ref(key) = &design.nodes[id].op {
            let Some(&bound) = bindings.get(key.as_str()) else {
                break;
            };
            id = bound;
        }
        id
    };
    let Op::Mux(mut select, yes, no) = design.nodes[origin(next)].op else {
        return None;
    };
    let mut inverted = false;
    select = origin(select);
    while let Op::Not(input) = design.nodes[select].op {
        inverted = !inverted;
        select = origin(input);
    }
    Some(Feedback {
        select,
        inverted,
        yes,
        no,
    })
}

impl Feedback {
    pub fn enable(self, values: &[Word], bit: usize, q: Net) -> Option<(Net, bool, Net)> {
        let yes = values[self.yes][bit];
        let no = values[self.no][bit];
        let select = values[self.select][0];
        if select <= HIGH || yes == no {
            return None;
        }
        if no == q {
            Some((select, !self.inverted, yes))
        } else if yes == q {
            Some((select, self.inverted, no))
        } else {
            None
        }
    }
}

#[derive(Clone, Copy)]
pub(super) struct Request {
    pub clock: Clock,
    pub control: Option<ResetPin>,
    pub init: Net,
    pub next: Net,
    pub enable: Option<(Net, bool, Net)>,
}

impl Request {
    pub fn direct(self, original: &Cell, modes: &HashMap<&str, usize>) -> Option<Cell> {
        if self.control.is_some() && self.init > HIGH {
            return None;
        }
        let asynchronous = self.clock.asynchronous.is_some();
        let reset = self.control.map(|pin| ResetControl {
            asynchronous,
            active_high: pin.active_high,
            value: self.init == HIGH,
        });
        // A dedicated synchronous reset may still sample the original
        // feedback mux if no matching enable exists. Never move an async
        // control onto the data pin or let a disabled input defeat reset.
        for enable in self.enable.into_iter().map(Some).chain([None]) {
            if enable.is_none() && (asynchronous || reset.is_none()) {
                continue;
            }
            let key = register_kind(self.clock.falling, reset, enable.map(|(_, high, _)| high));
            if !modes.contains_key(key.as_str()) {
                continue;
            }
            let mut cell = original.clone();
            cell.kind = key;
            if let Some((pin, _, data)) = enable {
                cell.inputs.insert("EN".into(), pin);
                cell.inputs.insert("D".into(), data);
            } else {
                cell.inputs.insert("D".into(), self.next);
            }
            if let Some(pin) = self.control.filter(|_| !asynchronous) {
                cell.inputs.insert("SRST".into(), pin.pin);
            }
            return Some(cell);
        }
        None
    }
}

type Dedicated = (usize, Cell, Request);

pub(super) fn covers(
    logic: Network,
    device: &Device,
    modes: &HashMap<&str, usize>,
    banks: Vec<memory::Direct>,
    dedicated: Vec<Dedicated>,
) -> Result<Vec<(String, Circuit)>, String> {
    if dedicated.is_empty() {
        return memory::control_covers(logic, device, banks);
    }
    let supplied = |circuit: &Circuit| {
        circuit
            .cells
            .iter()
            .all(|c| modes.contains_key(c.kind.as_str()))
    };
    let map = |variant: Network, suffix: &str| {
        let mut covers = memory::control_covers(variant, device, banks.clone()).unwrap_or_default();
        covers.retain(|(_, circuit)| supplied(circuit));
        for (name, _) in &mut covers {
            name.push_str(suffix);
        }
        covers
    };
    let mut mixed = Vec::new();
    let mut folded = Vec::new();
    allocate(&logic, &dedicated, modes, |variant, suffix| {
        if let Some(toggle) = toggles(&variant, &dedicated, modes) {
            folded.extend(map(toggle, &format!("{suffix}-toggle")));
        }
        mixed.extend(map(variant, suffix));
    });
    if let Some(toggle) = toggles(&logic, &dedicated, modes) {
        folded.extend(map(toggle, "-toggle"));
    }
    mixed.extend(folded);

    // Preserve both original covers and their order, including diagnostics
    // from ordinary lowering if no supported pin cover exists.
    let mut direct = logic.fork_for_cover();
    for (index, cell, _) in dedicated {
        direct.cells[index] = cell;
    }
    let mut pins = map(direct, "-control-pins");
    let ordinary = memory::control_covers(logic, device, banks);
    if pins.is_empty() && mixed.is_empty() {
        return ordinary;
    }
    if let Ok(others) = ordinary {
        pins.extend(others.into_iter().filter(|(_, c)| supplied(c)));
    }
    pins.extend(mixed);
    Ok(pins)
}

// The bounded cut frontier can lose the common boundary of both arms
// when a complex select has many cheaper partial cuts. Keep the original
// decomposition and offer one more D-only cover per control allocation.
// A physical CE may be unavailable even when the inventory is sufficient.
fn toggles(
    logic: &Network,
    dedicated: &[Dedicated],
    modes: &HashMap<&str, usize>,
) -> Option<Network> {
    let mut extra = None;
    for (index, _, request) in dedicated {
        let Some((enable, high, update)) = request.enable else {
            continue;
        };
        let cell = &logic.cells[*index];
        let q = cell.outputs["Q"];
        // Feedback::enable proved that the other arm holds this exact Q.
        // Never replace a reset mux or a direct enable's payload with XOR.
        if cell.inputs.contains_key("EN")
            || cell.inputs["D"] != request.next
            || enable == q
            || !modes.contains_key(if high { "truth:0110" } else { "truth:1001" })
            || !logic.inverts(update, q)
        {
            continue;
        }
        let variant = extra.get_or_insert_with(|| logic.fork_for_cover());
        let d = variant.toggle(q, enable, high);
        variant.cells[*index].inputs.insert("D".into(), d);
    }
    extra
}

// Each mode key already distinguishes edge, reset, init and CE polarity.
// Count by that key, not by net: even a shared enable needs one pin per bit.
// Try both ends of each oversubscribed group, never a powerset of registers.
// These are supply hints only; shared resources and reachability are checked
// by the normal placer and router on the resulting live circuits.
fn allocate(
    logic: &Network,
    dedicated: &[Dedicated],
    modes: &HashMap<&str, usize>,
    mut visit: impl FnMut(Network, &str),
) {
    let mut demand = HashMap::new();
    let scarce =
        |counts: &HashMap<&str, usize>| counts.iter().any(|(&kind, &count)| count > modes[kind]);
    for (_, cell, _) in dedicated {
        if cell.inputs.contains_key("EN") {
            *demand.entry(cell.kind.as_str()).or_default() += 1;
        }
    }
    if !scarce(&demand) {
        return;
    }
    let live = logic.live_cells();
    for (index, cell, _) in dedicated {
        if !live[*index] && cell.inputs.contains_key("EN") {
            *demand.get_mut(cell.kind.as_str()).unwrap() -= 1;
        }
    }
    if !scarce(&demand) {
        return;
    }

    for (first, suffix) in [(true, "-mixed-first"), (false, "-mixed-last")] {
        let mut variant = logic.fork_for_cover();
        let mut used = HashMap::<&str, usize>::new();
        let mut reset_only = Vec::new();
        for (index, cell, request) in dedicated {
            if !live[*index] {
                continue;
            }
            let kind = cell.kind.as_str();
            if cell.inputs.contains_key("EN") {
                let rank = used.entry(kind).or_default();
                *rank += 1;
                let priority = if first {
                    *rank
                } else {
                    demand[kind] + 1 - *rank
                };
                if priority > modes[kind] {
                    // Leave feedback on D. If present, retain a separate
                    // synchronous reset before also trying the original D
                    // equation. Async reset always stays on ARST.
                    let fallback = Request {
                        enable: None,
                        ..*request
                    };
                    if let Some(reset) = fallback.direct(&logic.cells[*index], modes) {
                        reset_only.push((*index, reset));
                    }
                    continue;
                }
            }
            variant.cells[*index] = cell.clone();
        }
        if !reset_only.is_empty() {
            let mut reset = variant.fork_for_cover();
            for (index, cell) in reset_only {
                reset.cells[index] = cell;
            }
            visit(reset, &format!("{suffix}-reset"));
        }
        visit(variant, suffix);
    }
}

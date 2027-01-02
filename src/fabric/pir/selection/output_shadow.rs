//! Some output pins are driven exclusively by a register whose Q cannot
//! return to the fabric. Keep the original feedback and offer a same-edge
//! implementation of just the observation. This is not general FF copying.
use super::Fabric;
use crate::fabric::{register_kind, Cell, Circuit, Net, PinMap, ResetControl};
use crate::ir::{Design, Domain, Edge, Op, ResetMode, Role, Type};
use std::collections::BTreeMap;

// No routing switch or third terminal may share the physical Q -> pad wire.
// Check the whole device, including switches excluded by the project.
fn isolated_outputs<'a>(fabric: &Fabric<'a>) -> BTreeMap<&'a str, &'a str> {
    let mut wires = BTreeMap::new();
    let mut pads = BTreeMap::new();
    for site in &fabric.device.sites {
        if site.kind == "output" {
            let Some(pad) = site.pad.as_deref() else {
                continue;
            };
            // The pin map identifies a package terminal, not one specific
            // site. A second site for the same pad could bypass isolation.
            *pads.entry(pad).or_insert(0usize) += 1;
            let Some(&wire) = site.pins.get("I") else {
                continue;
            };
            if fabric.incoming().at(wire).is_empty() && fabric.graph.edges[wire as usize].is_empty()
            {
                wires.insert(wire, (pad, None, 0usize));
            }
        }
    }
    for site in &fabric.device.sites {
        for (pin, wire) in &site.pins {
            if let Some((_, driver, count)) = wires.get_mut(wire) {
                *count += 1;
                if pin == "Q" && site.kind.contains("_ce_high") {
                    *driver = Some(site.kind.as_str());
                }
            }
        }
    }
    wires
        .into_values()
        .filter_map(|(pad, kind, count)| (count == 2 && pads[pad] == 1).then_some((pad, kind?)))
        .collect()
}

struct Output<'a> {
    state: &'a str,
    domain: &'a Domain,
    source_kind: String,
    shadow_kind: String,
}

fn outputs<'a>(
    design: &'a Design,
    fabric: &Fabric<'_>,
    pins: &PinMap,
) -> BTreeMap<&'a str, Output<'a>> {
    let isolated = isolated_outputs(fabric);
    if isolated.is_empty() {
        return BTreeMap::new();
    }
    let signals: BTreeMap<_, _> = design
        .signals
        .iter()
        .map(|s| (s.name.as_str(), s))
        .collect();
    design
        .signals
        .iter()
        .filter_map(|s| {
            let Role::Output { drive } = s.role else {
                return None;
            };
            let Op::Ref(state) = &design.nodes[drive].op else {
                return None;
            };
            let reg = signals.get(state.as_str())?;
            let Role::Reg {
                reset: Some(reset), ..
            } = reg.role
            else {
                return None;
            };
            let Op::Const(value) = &design.nodes[reset].op else {
                return None;
            };
            let domain = design.domains.get(reg.domain.as_deref()?)?;
            // async_sync requires common assertion by the first sampling edge.
            // Other reset modes, sync_level, and release stages cannot use this.
            if reg.ty != Type::Bit
                || s.ty != Type::Bit
                || domain.mode != ResetMode::AsyncSync
                || domain.edge == Edge::Both
            {
                return None;
            }
            let reset = Some(ResetControl {
                asynchronous: true,
                active_high: true,
                value: value.bit(0),
            });
            let falling = domain.edge == Edge::Falling;
            let shadow_kind = register_kind(falling, reset, Some(true));
            if *isolated.get(pins.get(&s.name)?.as_str())? != shadow_kind {
                return None;
            }
            Some((
                s.name.as_str(),
                Output {
                    state,
                    domain,
                    source_kind: register_kind(falling, reset, None),
                    shadow_kind,
                },
            ))
        })
        .collect()
}

// Only live, repacked nets of this particular cover are relevant. Check
// fanout *after* matching: even a second observation via D would expose a
// correlation with the hidden pre-reset state, which is not guaranteed.
struct Nets<'a> {
    drivers: Vec<&'a Cell>,
    uses: Vec<usize>,
}

impl<'a> Nets<'a> {
    fn new(circuit: &'a Circuit) -> Self {
        let size = circuit.cells.iter().map(|c| c.outputs.len()).sum();
        let mut drivers = vec![&circuit.cells[0]; size];
        let mut uses = vec![0; drivers.len()];
        for cell in &circuit.cells {
            for &net in cell.outputs.values() {
                drivers[net] = cell;
            }
            for &net in cell.inputs.values() {
                uses[net] += 1;
            }
        }
        Self { drivers, uses }
    }

    fn release(&self, state: &Cell, domain: &Domain) -> Option<()> {
        let clk = state.inputs["CLK"];
        if self.drivers[clk].name != domain.clock {
            return None;
        }
        let kind = register_kind(
            domain.edge == Edge::Falling,
            Some(ResetControl {
                asynchronous: true,
                active_high: domain.active_high,
                value: true,
            }),
            None,
        );
        let mut data = state.inputs["ARST"];
        for _ in 0..2 {
            let stage = self.drivers[data];
            if stage.kind != kind
                || stage.inputs["CLK"] != clk
                || self.drivers[stage.inputs["ARST"]].name != *domain.reset.as_ref()?
            {
                return None;
            }
            data = stage.inputs["D"];
        }
        (self.drivers[data].kind == "truth:0").then_some(())
    }

    fn feedback(&self, port: &Cell, output: &Output<'_>) -> Option<(&'a Cell, Net)> {
        let q = port.inputs["I"];
        let state = self.drivers[q];
        if state.name != output.state || state.kind != output.source_kind || self.uses[q] != 2 {
            return None;
        }
        let d = state.inputs["D"];
        let xor = self.drivers[d];
        if self.uses[d] != 1 || xor.kind != "truth:0110" {
            return None;
        }
        let enable = match (xor.inputs["I0"], xor.inputs["I1"]) {
            (own, e) | (e, own) if own == q && e != q => e,
            _ => return None,
        };
        self.release(state, output.domain)?;
        Some((state, enable))
    }
}

pub(super) fn extend(
    covers: &mut Vec<(String, Circuit)>,
    design: &Design,
    fabric: &Fabric<'_>,
    pins: &PinMap,
) {
    if fabric.declarations.is_none()
        || fabric.device.schema != 2
        || !design
            .domains
            .values()
            .any(|d| d.mode == ResetMode::AsyncSync)
        || !fabric.device.sites.iter().any(|s| s.kind == "truth:10")
    {
        return;
    }
    let outputs = outputs(design, fabric, pins);
    if outputs.is_empty() {
        return;
    }

    // Preserve every prior cover. Bound only the additional materialized
    // alternatives, counting table rows as in the other pin variants.
    let mut storage = 1usize << 22;
    for i in 0..covers.len() {
        let (label, source) = &covers[i];
        let cost = source
            .cells
            .iter()
            .map(|c| c.params.len() + 1)
            .sum::<usize>()
            + 2 * outputs.len();
        if cost > storage {
            continue;
        }
        let nets = Nets::new(source);
        let mut fresh = nets.drivers.len();
        let mut next = None;
        for (index, cell) in source
            .cells
            .iter()
            .enumerate()
            .filter(|(_, c)| c.kind == "output")
        {
            let Some(output) = outputs.get(cell.name.as_str()) else {
                continue;
            };
            let Some((state, enable)) = nets.feedback(cell, output) else {
                continue;
            };
            let variant = next.get_or_insert_with(|| source.clone());
            // Common assertion makes both Qs equal. On the same edge,
            // q' = q XOR e and pad' = e ? !q : pad preserve that equality.
            // Neither the feedback nor the release chain is redirected.
            let mut shadow = state.clone();
            shadow.name.push_str("$output_shadow");
            shadow.kind.clone_from(&output.shadow_kind);
            shadow.inputs.insert("D".into(), fresh);
            shadow.inputs.insert("EN".into(), enable);
            shadow.outputs.insert("Q".into(), fresh + 1);
            variant.cells[index].inputs.insert("I".into(), fresh + 1);
            variant.cells.push(Cell {
                name: format!("{}$output_inv", state.name),
                kind: "truth:10".into(),
                inputs: [("I0".into(), state.outputs["Q"])].into(),
                outputs: [("O".into(), fresh)].into(),
                ..Cell::default()
            });
            variant.cells.push(shadow);
            fresh += 2;
        }
        if let Some(circuit) = next {
            storage -= cost;
            covers.push((format!("{label}-output-shadow"), circuit));
        }
    }
}

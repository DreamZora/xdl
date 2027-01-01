//! Map exact memory geometry and port behavior. Holds and clears belong
//! to the visible read result, never to the initialized storage array.
use super::lut::{Network, HIGH, LOW};
use super::{bus, Cell, Clock, Net, Word};
use crate::ir::{Bin, Memory, ReadMode};
use crate::rtlil::bits::{binary, Logic};
use std::collections::HashMap;

#[derive(Clone, Copy, PartialEq, Eq)]
enum PortMode {
    ReadOld,
    FallingWrite,
    SharedHold,
}

pub(super) struct Bank<'a> {
    memory: &'a Memory,
    clock: Clock,
    kind: String,
    mode: PortMode,
    raw: Word,
    valid: Option<Net>,
}

impl<'a> Bank<'a> {
    pub fn allocate(
        memory: &'a Memory,
        clock: Clock,
        logic: &mut Network,
        modes: &HashMap<&str, usize>,
    ) -> Result<Self, String> {
        let error = |why| failure(memory, why);
        if memory.read.mode != ReadMode::Old || memory.read.domain != memory.domain {
            return Err(error("requires synchronous same-domain read_old"));
        }
        if memory.initial.is_none() {
            return Err(error("cannot encode uninitialized bits as known data"));
        }
        if memory.write.is_none() {
            return Err(error("no ROM mapping"));
        }
        let geometry = format!("{}x{}", memory.depth, memory.width);
        let (mode, kind) = [
            (PortMode::ReadOld, "old"),
            (PortMode::FallingWrite, "fall"),
            (PortMode::SharedHold, "hold"),
        ]
        .into_iter()
        .map(|(mode, name)| (mode, format!("ram_{name}_{geometry}")))
        .find(|(_, kind)| modes.contains_key(kind.as_str()))
        .ok_or_else(|| error("no matching memory geometry and port mode"))?;
        Ok(Self {
            memory,
            clock,
            kind,
            mode,
            raw: logic.word(memory.width),
            valid: (clock.reset.is_some() || has_spare_address(memory.depth)).then(|| logic.net()),
        })
    }

    pub fn result(&self, logic: &mut Network) -> Word {
        self.raw
            .iter()
            .map(|&bit| self.valid.map_or(bit, |v| logic.and(v, bit)))
            .collect()
    }

    pub fn connect(self, logic: &mut Network, values: &[Word]) -> Result<(), String> {
        let m = self.memory;
        let write = m.write.as_ref().expect("checked write port");
        let read = &m.read;
        let re = read.enable.map_or(HIGH, |id| values[id][0]);
        let we = values[write.enable][0];
        let ra = &values[read.address];
        let wa = &values[write.address];
        if self.mode == PortMode::SharedHold {
            if ra != wa {
                return Err(failure(
                    m,
                    "shared port requires identical read and write addresses",
                ));
            }
            // Prove exclusion from the actual logic, not port names or a
            // user promise. A nonconstant result is not sufficient evidence.
            if logic.and(re, we) != LOW {
                return Err(failure(
                    m,
                    "cannot prove exclusive read/write; hold mode is not read_old",
                ));
            }
        }

        let clk = self.clock.pin;
        let run = self.clock.reset.map_or(HIGH, |r| logic.invert(r));
        let request = logic.and(re, run);
        let writing = logic.and(we, run);
        let (read_enable, write_enable) = if has_spare_address(m.depth) {
            let readable = in_bounds(logic, ra, m.depth);
            let writable = in_bounds(logic, wa, m.depth);
            (logic.and(request, readable), logic.and(writing, writable))
        } else {
            (request, writing)
        };
        if let Some(q) = self.valid {
            // An invalid request clears the visible word at the edge;
            // no request holds it even if the address has since changed.
            let next = logic.choose(request, read_enable, q);
            self.clock
                .sample(logic, format!("{}$valid", m.name), next, q, LOW);
        }
        let mask = write
            .mask
            .map_or_else(|| vec![HIGH; m.width], |id| values[id].clone());
        let mut cell = Cell {
            name: m.name.clone(),
            kind: self.kind,
            inputs: bus("D", &values[write.data]).collect(),
            outputs: bus("Q", &self.raw).collect(),
            params: m
                .initial
                .as_ref()
                .expect("complete image")
                .iter()
                .flat_map(|word| (0..m.width).map(move |i| u8::from(word.bit(i as u64))))
                .collect(),
        };
        let pins = &mut cell.inputs;
        pins.insert("WE".into(), write_enable);
        if self.mode == PortMode::SharedHold {
            pins.insert("CLK".into(), clk);
            pins.insert("EN".into(), logic.or(read_enable, write_enable));
            pins.extend(bus("A", ra));
            pins.extend(bus("M", &mask));
        } else {
            pins.extend(bus("W", wa));
            let disable: Word = mask.into_iter().map(|n| logic.invert(n)).collect();
            pins.extend(bus("N", &disable));
            if self.mode == PortMode::FallingWrite {
                // Only write pins are in the map here. Capture the whole
                // transaction, including reset-qualified enable. A later
                // reset or input change cannot revoke a sampled write.
                for (pin, net) in pins.iter_mut() {
                    if *net > HIGH {
                        let q = logic.net();
                        logic.dff(format!("{}$write${pin}", m.name), clk, *net, q);
                        *net = q;
                    }
                }
            }
            pins.insert("RCLK".into(), clk);
            pins.insert("WCLK".into(), clk);
            pins.insert("RE".into(), read_enable);
            pins.extend(bus("R", ra));
        }
        logic.cells.push(cell);
        Ok(())
    }
}

fn has_spare_address(depth: usize) -> bool {
    depth == 1 || !depth.is_power_of_two()
}

fn in_bounds(logic: &mut Network, address: &[Net], depth: usize) -> Net {
    let limit: Word = (0..address.len()).map(|i| (depth >> i) & 1).collect();
    binary(logic, Bin::Lt, address, &limit)[0]
}

fn failure(m: &Memory, why: &str) -> String {
    format!(
        "{}:{}: {} ({}x{}): {why}",
        m.source, m.at.line, m.name, m.depth, m.width
    )
}

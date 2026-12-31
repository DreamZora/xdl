//! A read may combine lanes owned by several different transactions.
//! Reconstruct their provenance from the already validated write operands,
//! including writes of the same value. No shadow RAM or re-evaluation.
use super::{integer, known, mask, value, Instant, Trace, Window, Word};
use num_bigint::BigUint;
use num_traits::{One, ToPrimitive, Zero};
use serde_json::{json, Value};
use xumi::ir::{Memory, ReadMode};
use xumi::sim::ClockAction;

pub(super) struct Write<'a> {
    pub address: usize,
    pub data: &'a Word,
    pub mask: BigUint,
}

impl Window<'_> {
    pub fn write(&self, m: &Memory, n: usize) -> Option<Write<'_>> {
        let port = m.write.as_ref()?;
        let frame = self.frame(n);
        if frame.action(&m.domain) != ClockAction::Capture {
            return None;
        }
        let nodes = &frame.before.as_ref()?.nodes;
        if nodes[port.enable].value.is_zero() {
            return None;
        }
        let mask = port
            .mask
            .map(|i| nodes[i].value.clone())
            .unwrap_or_else(|| mask(m.width));
        let address = nodes[port.address].value.to_usize()?;
        if mask.is_zero() || address >= m.depth {
            return None;
        }
        Some(Write {
            address,
            mask,
            data: &nodes[port.data],
        })
    }
}

impl Trace<'_> {
    pub(super) fn memory(
        &mut self,
        row: &mut Value,
        index: usize,
        instant: Instant,
        mut needed: BigUint,
    ) -> Result<(), String> {
        let m = &self.window.design.memories[index];
        let read = &m.read;
        let mut through = instant.through();
        let sampled = if read.mode == ReadMode::Now {
            instant
        } else {
            loop {
                let Some(n) = self.window.latest(&read.domain, through) else {
                    self.stopped.insert(self.window.boundary());
                    return Ok(());
                };
                let frame = self.window.frame(n);
                row["read"] = self.window.clock(&read.domain, n);
                if frame.action(&read.domain) == ClockAction::Reset {
                    return Ok(());
                }
                let before = &frame.before.as_ref().unwrap().nodes;
                through = n - 1;
                if read.enable.is_none_or(|id| before[id].value.is_one()) {
                    if read.mode == ReadMode::New {
                        through = n;
                    }
                    break Instant {
                        sample: n,
                        before: true,
                    };
                }
            }
        };
        let addr = read.address;
        let width = self.window.design.nodes[addr].ty.width();
        let word = &self
            .window
            .frame(sampled.sample)
            .phases(sampled.before)
            .nodes[addr];
        let address = known(word, width).and_then(ToPrimitive::to_usize);
        row["read"]["sample"] = json!(sampled.sample);
        row["read"]["phase"] = json!(sampled.phase());
        row["read"]["address"] = value(word, width);
        self.expression(row, sampled, addr, mask(width), "read_address")?;
        if let Some(enable) = read.enable {
            self.expression(row, sampled, enable, BigUint::one(), "read_enable")?;
        }
        let Some(address) = address else {
            self.stopped.insert("unknown_address");
            return Ok(());
        };
        if address >= m.depth {
            self.stopped.insert("out_of_bounds");
            return Ok(());
        }
        let mut origins = Vec::new();
        if let Some(port) = &m.write {
            let memory_path = format!("{}.{}", self.graph.top, m.name);
            for n in (self.window.first..=through).rev() {
                let Some(write) = self.window.write(m, n).filter(|w| w.address == address) else {
                    continue;
                };
                let covered = &needed & &write.mask;
                if covered.is_zero() {
                    continue;
                }
                let mut origin = json!({"sample":n,"address":address,"data":value(write.data,m.width),
                    "mask":integer(&write.mask),"bits":format!("{covered:#x}"),
                    "clock":self.window.clock(&m.domain,n),"file":m.source.as_ref(),"at":port.at});
                self.ownership(&mut origin, &memory_path, n);
                origins.push(origin);
                let at = Instant {
                    sample: n,
                    before: true,
                };
                self.expression(
                    row,
                    at,
                    port.address,
                    mask(self.window.design.nodes[port.address].ty.width()),
                    "write_address",
                )?;
                self.expression(row, at, port.enable, BigUint::one(), "write_enable")?;
                if let Some(id) = port.mask {
                    self.expression(row, at, id, covered.clone(), "write_mask")?;
                }
                needed ^= &covered;
                self.expression(row, at, port.data, covered, "write_data")?;
                if needed.is_zero() {
                    break;
                }
            }
        }
        row["writes"] = json!(origins);
        if !needed.is_zero() {
            let cause = if m.write.is_some() && self.window.first != 1 {
                "history"
            } else if m.initial.is_some() {
                "image"
            } else {
                "uninitialized"
            };
            row["remaining"] = json!({"bits":format!("{needed:#x}"),"source":cause});
            if cause != "image" {
                self.stopped.insert(cause);
            }
        }
        Ok(())
    }
}

//! Run the generated circuit. The reference below knows only a flat array
//! of addressable grains: it has no physical banks, replicas or owner tags.
use super::{Addresses, Intent, Plan, Policy};
use crate::vectors::{Pin, Pins};
use num_bigint::BigUint;
use num_traits::{One, ToPrimitive, Zero};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use xumi::sim::{memory::Bits, EventInterpreter, ObservedBits, Values};

pub(super) fn requests(text: &str) -> Result<Vec<Values>, String> {
    let mut rows = Vec::new();
    for (i, line) in text.lines().enumerate() {
        let Pins(mut row) =
            serde_json::from_str::<Pins>(line).map_err(|e| format!("request {}: {e}", i + 1))?;
        if row.insert("clk".into(), BigUint::ZERO).is_some() {
            return Err(format!("request {}: clock levels are generated", i + 1));
        }
        rows.push(row);
    }
    if !rows
        .first()
        .and_then(|p| p.get("rst"))
        .is_some_and(One::is_one)
    {
        return Err("expected a nonempty request file starting with rst=1".into());
    }
    Ok(rows)
}

#[derive(Default)]
pub(super) struct Replay {
    pub cycles: usize,
    pub accepted: usize,
    pub simultaneous: usize,
    pub collisions: usize,
    pub reads: usize,
    pub unknown: Option<usize>,
    pub events: Vec<Value>,
}

fn mask(width: usize) -> BigUint {
    (BigUint::one() << width) - 1u32
}

fn part(word: &BigUint, i: usize, width: usize) -> BigUint {
    (word >> (i * width)) & mask(width)
}

fn address(bus: &BigUint, i: usize, count: usize) -> usize {
    let bits = (usize::BITS - (count - 1).leading_zeros()).max(1) as usize;
    part(bus, i, bits)
        .to_usize()
        .expect("address bits fit usize")
}

struct Model<'a> {
    plan: &'a Plan,
    paired: bool,
    // Absolute grain numbers are independent of the data port widths.
    table: BTreeMap<usize, BigUint>,
    held: Bits<BigUint>,
    prefer: usize,
    result: Replay,
    capture: bool,
}

impl Model<'_> {
    fn read(&mut self, pins: &Values) {
        let plan = self.plan;
        let bus = &pins[if self.paired { "addr" } else { "ra" }];
        let count = plan.depth * plan.width() / plan.read_width;
        let grains = plan.read_width / plan.mask_grain;
        let q = &mut self.held;
        if pins["rst"].is_one() {
            q.value = BigUint::ZERO;
            q.known = mask(plan.read_width * plan.readers);
            return;
        }
        for i in 0..plan.readers {
            if !pins["re"].bit(i as u64) {
                continue;
            }
            self.result.reads += 1;
            let index = address(bus, i, count);
            let mut value = BigUint::ZERO;
            let mut known = BigUint::ZERO;
            if index >= count {
                known = mask(plan.read_width);
            } else {
                for j in 0..grains {
                    if let Some(v) = self.table.get(&(index * grains + j)) {
                        value |= v << (j * plan.mask_grain);
                        known |= mask(plan.mask_grain) << (j * plan.mask_grain);
                    }
                }
            }
            let offset = i * plan.read_width;
            q.value ^= (part(&q.value, i, plan.read_width) ^ value) << offset;
            q.known ^= (part(&q.known, i, plan.read_width) ^ known) << offset;
        }
    }

    fn observe(
        &mut self,
        pins: &Values,
        outputs: &ObservedBits,
        grant: u32,
        collision: bool,
    ) -> Result<(), String> {
        let valid = |name: &str, n: usize, v: BigUint| {
            outputs[name].value == v && outputs[name].known == mask(n)
        };
        if !valid("grant", self.plan.writers, grant.into())
            || !valid("collision", 1, collision.into())
        {
            return Err(format!(
                "expected grant={grant} collision={}, got {outputs:?}",
                u8::from(collision)
            ));
        }
        if self.result.cycles != 0 && outputs["q"] != self.held {
            return Err(format!(
                "read-old expected {:?}, got {:?}",
                self.held, outputs["q"]
            ));
        }
        if self.capture && self.result.unknown.is_none() {
            // The external macro requires prefill. Every compared value is
            // known; the initial low level only establishes clock history.
            let mut event =
                json!({"inputs":pins.iter().map(|(k,v)|(k,v.json())).collect::<BTreeMap<_,_>>()});
            if !self.result.events.is_empty() {
                event["expect"] = json!({"q":self.held.value.json(),"grant":grant,"collision":u8::from(collision)});
            }
            self.result.events.push(event);
        }
        Ok(())
    }

    fn tick(&mut self, sim: &mut EventInterpreter<'_>, pins: &mut Values) -> Result<u32, String> {
        // The simulator checks the complete pin set and all unsigned ranges
        // before we interpret any field. Only the grant before the edge counts.
        let phase = |sim: &mut EventInterpreter<'_>, pins: &Values| {
            sim.event_bits(pins)
                .map_err(|e| format!("{}: {}", e.code, e.message))
        };
        let before = phase(sim, pins)?;
        let plan = self.plan;
        let bus = &pins[if self.paired { "addr" } else { "wa" }];
        let count = plan.depth * plan.width() / plan.write_width;
        let grains = plan.write_width / plan.mask_grain;
        let mut index = [0; 2];
        let mut lanes = [BigUint::ZERO, BigUint::ZERO];
        let mut valid = 0u32;
        for i in 0..plan.writers {
            index[i] = address(bus, i, count);
            lanes[i] = part(&pins["mask"], i, grains);
            if !pins["rst"].is_one()
                && index[i] < count
                && pins["we"].bit(i as u64)
                && !lanes[i].is_zero()
            {
                valid |= 1 << i;
            }
        }
        let collision = valid == 3 && index[0] == index[1] && !(&lanes[0] & &lanes[1]).is_zero();
        let same_bank = (index[0] / (plan.width() / plan.write_width)) % 2
            == (index[1] / (plan.width() / plan.write_width)) % 2;
        let choose = |prefer: usize| match plan.policy {
            Policy::Arbitrate if valid == 3 => 1 << prefer,
            Policy::Banked if valid == 3 && same_bank => 1 << prefer,
            Policy::Parallel if collision => 0,
            _ => valid,
        };
        let grant = choose(self.prefer);
        self.observe(pins, &before, grant, collision)?;
        self.result.cycles += 1;
        self.result.accepted += grant.count_ones() as usize;
        self.result.simultaneous += usize::from(grant == 3);
        self.result.collisions += usize::from(collision);
        if pins["rst"].is_one() {
            self.prefer = 0;
        }
        self.read(pins);
        if self.held.known != mask(plan.read_width * plan.readers) {
            self.result.unknown.get_or_insert(self.result.cycles);
        }
        for i in 0..plan.writers {
            if grant & (1 << i) == 0 {
                continue;
            }
            if grant != 3 {
                self.prefer = 1 - i;
            }
            for j in 0..grains {
                if lanes[i].bit(j as u64) {
                    self.table.insert(
                        index[i] * grains + j,
                        part(&pins["data"], i * grains + j, plan.mask_grain),
                    );
                }
            }
        }
        pins.insert("clk".into(), BigUint::one());
        let after = phase(sim, pins)?;
        self.observe(pins, &after, choose(self.prefer), collision)?;
        Ok(valid & !grant)
    }
}

pub(super) fn run(
    intent: &Intent,
    plan: &Plan,
    design: &xumi::ir::Design,
    rows: &[Values],
    capture: bool,
) -> Result<Replay, String> {
    let mut sim =
        EventInterpreter::new(design).map_err(|e| format!("{}: {}", e.code, e.message))?;
    let mut model = Model {
        plan,
        paired: intent.addresses == Addresses::Paired,
        table: BTreeMap::new(),
        held: Bits {
            value: BigUint::ZERO,
            known: BigUint::ZERO,
        },
        prefer: 0,
        result: Replay::default(),
        capture,
    };
    for (i, row) in rows.iter().enumerate() {
        let pending = model
            .tick(&mut sim, &mut row.clone())
            .map_err(|e| format!("request {}: {e}", i + 1))?;
        for port in 0..plan.writers {
            if pending & (1 << port) == 0 {
                continue;
            }
            let mut retry = row.clone();
            retry.insert("we".into(), BigUint::one() << port);
            retry.insert("re".into(), BigUint::ZERO);
            if model.tick(&mut sim, &mut retry)? != 0 {
                return Err(format!(
                    "request {}: writer {port} stalled on exclusive retry",
                    i + 1
                ));
            }
        }
    }
    Ok(model.result)
}

//! Route a register's enable and reset directly when its declared mode
//! matches. The original feedback equation remains a separate candidate.
use super::{Cell, Clock, Design, Net, Op, ResetPin, Word, HIGH};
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

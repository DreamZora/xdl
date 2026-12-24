//! Ordered input changes. Each row describes one instant, including all clocks.
//! Sample every affected storage element before committing any of their values.
use super::{Circuit, Values};
use crate::ir::{Design, Domain, Edge, Id, ResetMode, Role};
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::{One, Zero};
use std::collections::BTreeMap;

/// None means that at least one output bit is not yet initialized.
pub type Observed = BTreeMap<String, Option<BigUint>>;

#[derive(Clone, Copy)]
enum Action {
    Hold,
    Reset,
    Capture,
}

#[derive(Default, Clone, Copy)]
struct Clock {
    last: Option<bool>,
    // Unseen assertion, or 0..2 destination edges still held in reset.
    release: Option<u8>,
}

impl Clock {
    fn advance(&mut self, domain: &Domain, inputs: &Values) -> Result<Action> {
        let high = inputs[&domain.clock].is_one();
        let triggered = self.last.replace(high).is_some_and(|old| old != high)
            && match domain.edge {
                Edge::Rising => high,
                Edge::Falling => !high,
                Edge::Both => true,
            };
        let asserted = domain
            .reset
            .as_ref()
            .is_some_and(|name| inputs[name].is_one() == domain.active_high);
        if asserted && (triggered || domain.mode != ResetMode::Sync) {
            if domain.mode == ResetMode::AsyncSync {
                self.release = Some(2);
            }
            return Ok(Action::Reset);
        }
        if !triggered {
            return Ok(Action::Hold);
        }
        if domain.mode == ResetMode::AsyncSync {
            let remaining = self.release.as_mut().ok_or_else(|| {
                Error::new(
                    domain.at,
                    "E_UNINITIALIZED",
                    format!(
                        "assert {}={} before the first active edge of {} to initialize async_sync",
                        domain.reset.as_deref().unwrap(),
                        u8::from(domain.active_high),
                        domain.clock
                    ),
                )
            })?;
            if *remaining != 0 {
                *remaining -= 1;
                return Ok(Action::Reset);
            }
        }
        Ok(Action::Capture)
    }
}

struct Register {
    domain: usize,
    slot: Id,
    reset: Option<Id>,
    next: Id,
}

pub struct EventInterpreter<'a> {
    circuit: Circuit<'a>,
    domains: Vec<&'a Domain>,
    clocks: Vec<Clock>,
    regs: Vec<Register>,
    unknown: Vec<BigUint>,
    held: Observed,
}

impl<'a> EventInterpreter<'a> {
    /// Compile the state update plan once. The design must come from elaboration.
    pub fn new(design: &'a Design) -> Result<Self> {
        let mut circuit = Circuit::new(design, true)?;
        let mut unknown = vec![BigUint::ZERO; circuit.values.len()];
        // A domain may contain only combinational drives. Like the RTL
        // backend, instantiate a reset chain only if there is state to reset.
        let mut domains = Vec::new();
        let mut indices = BTreeMap::new();
        let slots: BTreeMap<_, _> = design
            .signals
            .iter()
            .map(|s| &s.name)
            .zip(design.nodes.len()..)
            .collect();
        let mut regs = Vec::new();
        for signal in &design.signals {
            if !matches!(signal.role, Role::Reg { .. } | Role::SyncLevel { .. }) {
                continue;
            }
            let name = signal.domain.as_ref().expect("checked domain");
            let domain = *indices.entry(name).or_insert_with(|| {
                domains.push(&design.domains[name]);
                domains.len() - 1
            });
            let slot = slots[&signal.name];
            match &signal.role {
                Role::Reg { reset, next } => regs.push(Register {
                    domain,
                    slot,
                    reset: *reset,
                    next: *next,
                }),
                Role::SyncLevel { source, .. } => {
                    // Append a private first stage. Both stages read old slots,
                    // even if the source register is also changing this instant.
                    let meta = circuit.values.len();
                    circuit.values.push(BigUint::ZERO);
                    unknown.push(BigUint::one());
                    for (slot, next) in [(meta, slots[source]), (slot, meta)] {
                        regs.push(Register {
                            domain,
                            slot,
                            reset: None,
                            next,
                        });
                    }
                }
                _ => unreachable!(),
            }
            unknown[slot] = super::unknown::mask(signal.ty.width());
        }
        let held = circuit
            .outputs
            .iter()
            .map(|(s, _)| (s.name.clone(), None))
            .collect();
        Ok(Self {
            circuit,
            regs,
            unknown,
            held,
            clocks: vec![Clock::default(); domains.len()],
            domains,
        })
    }

    pub fn validate_expected(&self, expected: &Observed) -> Result<()> {
        self.circuit.validate(expected, true, Option::as_ref)
    }

    /// An invalid row leaves clock history, release chains and registers intact.
    pub fn event(&mut self, inputs: &Values) -> Result<Observed> {
        let circuit = &mut self.circuit;
        circuit.validate(inputs, false, |v| Some(v))?;
        if let Some(latch) = &circuit.design.latch {
            if inputs[&latch.gate].is_one() != latch.high {
                return Ok(self.held.clone());
            }
        }

        let mut clocks = self.clocks.clone();
        let actions = clocks
            .iter_mut()
            .zip(&self.domains)
            .map(|(clock, domain)| clock.advance(domain, inputs))
            .collect::<Result<Vec<_>>>()?;
        self.clocks = clocks;

        circuit.drive(inputs);
        circuit.settle_tracked(&mut self.unknown);
        let mut writes = Vec::new();
        for reg in &self.regs {
            let source = match actions[reg.domain] {
                Action::Hold => continue,
                Action::Reset => reg.reset, // synchronizer stages reset to zero
                Action::Capture => Some(reg.next),
            };
            let (value, unknown) = source
                .map(|id| (circuit.values[id].clone(), self.unknown[id].clone()))
                .unwrap_or_default();
            writes.push((reg.slot, value, unknown));
        }
        if !writes.is_empty() {
            for (slot, value, unknown) in writes {
                circuit.values[slot] = value;
                self.unknown[slot] = unknown;
            }
            circuit.settle_tracked(&mut self.unknown);
        }
        let after: Observed = circuit
            .outputs
            .iter()
            .map(|(s, id)| {
                let value = self.unknown[*id]
                    .is_zero()
                    .then(|| circuit.values[*id].clone());
                (s.name.clone(), value)
            })
            .collect();
        if circuit.design.latch.is_some() {
            self.held.clone_from(&after);
        }
        Ok(after)
    }
}

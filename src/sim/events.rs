//! Ordered input changes. Each row describes one instant, including all clocks.
//! Sample every affected storage element before committing any of their values.
use super::{memory::Bits, with_bank, word::State, Bank, Circuit, Values, Word};
use crate::ir::{Design, Domain, Edge, Id, ResetMode, Role, Signal};
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::{One, Zero};
use std::collections::BTreeMap;

/// None means that at least one output bit is not yet initialized.
pub type Observed = BTreeMap<String, Option<BigUint>>;
/// Per-bit known masks and canonical unsigned values for every output.
pub type ObservedBits = BTreeMap<String, Bits<BigUint>>;

/// Effective action for this domain at one event, including reset release.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Hold,
    Reset,
    Capture,
}

/// Per-domain clock and reset history for monitors of a validated event stream.
#[derive(Default, Clone, Copy)]
pub struct Clock {
    last: Option<bool>,
    // Unseen assertion, or 0..2 destination edges still held in reset.
    release: Option<u8>,
}

impl Clock {
    /// Use one history per domain. Supply the same complete input map that
    /// passed the interpreter's validation for the current event.
    pub fn advance(&mut self, domain: &Domain, inputs: &Values) -> Result<Action> {
        Ok(self.advance_with_edge(domain, inputs)?.1)
    }

    // Asynchronous reset can be active with the clock stopped. Monitors
    // invalidate history then, but should only count real sampling edges.
    pub(crate) fn advance_with_edge(
        &mut self,
        domain: &Domain,
        inputs: &Values,
    ) -> Result<(bool, Action)> {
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
            return Ok((triggered, Action::Reset));
        }
        if !triggered {
            return Ok((false, Action::Hold));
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
                return Ok((triggered, Action::Reset));
            }
        }
        Ok((true, Action::Capture))
    }
}

struct Register {
    domain: usize,
    slot: Id,
    reset: Option<Id>,
    next: Id,
}

pub struct EventInterpreter<'a> {
    pub(super) circuit: Circuit<'a>,
    domains: Vec<&'a Domain>,
    clocks: Vec<Clock>,
    pending: Vec<Clock>,
    actions: Vec<Action>,
    // Is the entire value and unknown-bit graph settled for the stored inputs?
    settled: bool,
    regs: Vec<Register>,
    releases: Vec<(usize, Id)>,
    memory_domains: Vec<Option<(usize, usize)>>,
    observed: bool,
    // The last observation is also the stored output of a closed latch.
    slots: Vec<Option<BigUint>>,
}

impl<'a> EventInterpreter<'a> {
    /// Compile the state update plan once. The design must come from elaboration.
    pub fn new(design: &'a Design) -> Result<Self> {
        Self::create(design, None)
    }

    pub(super) fn create(
        design: &'a Design,
        cache: Option<&'a super::ProgramCache>,
    ) -> Result<Self> {
        let mut circuit = Circuit::new(design, true, cache)?;
        // A domain may contain only combinational drives. Like the RTL
        // backend, instantiate a reset chain only if there is state to reset.
        let mut domains = Vec::new();
        let mut indices = BTreeMap::new();
        let slots: BTreeMap<_, _> = super::storage(design, true)
            .zip(circuit.program.external..)
            .map(|(s, slot)| (&s.name, slot))
            .collect();
        let mut regs = Vec::new();
        let mut releases = Vec::new();
        for signal in &design.signals {
            if !matches!(
                signal.role,
                Role::Reg { .. } | Role::SyncLevel { .. } | Role::Released
            ) {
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
                    reset: reset.map(|id| circuit.program.nodes[id]),
                    next: circuit.program.nodes[*next],
                }),
                Role::Released => releases.push((domain, slot)),
                Role::SyncLevel { source, .. } => {
                    // Append a private first stage. Both stages read old slots,
                    // even if the source register is also changing this instant.
                    let meta =
                        with_bank!(&mut circuit.bank, state => state.add_stage(signal.ty.width()));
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
            with_bank!(&mut circuit.bank, state => state.uninitialized(slot, signal.ty.width()));
        }
        let mut clock_id = |name: &'a String| {
            *indices.entry(name).or_insert_with(|| {
                domains.push(&design.domains[name]);
                domains.len() - 1
            })
        };
        let memory_domains = design
            .memories
            .iter()
            .map(|m| {
                m.clocked()
                    .then(|| (clock_id(&m.read.domain), clock_id(&m.domain)))
            })
            .collect();
        let slots = vec![None; circuit.outputs.len()];
        Ok(Self {
            circuit,
            regs,
            releases,
            memory_domains,
            observed: false,
            slots,
            clocks: vec![Clock::default(); domains.len()],
            pending: vec![Clock::default(); domains.len()],
            actions: vec![Action::Hold; domains.len()],
            settled: false,
            domains,
        })
    }

    /// The engine bound to this run, independent of other modes on the plan.
    pub fn engine(&self) -> &'static str {
        #[cfg(feature = "llvm-orc")]
        if self.circuit.native_events.is_some() {
            return "orc";
        }
        "interpreter"
    }

    /// Numeric values and their unknown-bit masks use the same word size.
    pub fn arithmetic(&self) -> &'static str {
        self.circuit.bank.name()
    }

    pub fn validate_expected(&self, expected: &Observed) -> Result<()> {
        self.circuit.validate(expected, true, Option::as_ref)
    }

    /// Output slots follow declaration order, including unknown ports.
    pub fn outputs(&self) -> impl ExactSizeIterator<Item = &'a Signal> + '_ {
        self.circuit.outputs.iter().map(|&(signal, _)| signal)
    }

    /// An invalid row leaves clock history, release chains and registers intact.
    pub fn event(&mut self, inputs: &Values) -> Result<Observed> {
        self.event_slots(inputs)?;
        Ok(self
            .outputs()
            .zip(&self.slots)
            .map(|(s, value)| (s.name.clone(), value.clone()))
            .collect())
    }

    /// Settle the new inputs, observe all old state, then commit every
    /// affected domain together and settle again. This is one event, not
    /// two independent clock changes, even with asynchronous resets.
    pub fn event_phases(&mut self, inputs: &Values) -> Result<(Observed, Observed)> {
        let mut before = vec![None; self.slots.len()];
        self.advance(inputs, |circuit, _, held| {
            if let Some(slots) = held {
                before.clone_from_slice(slots);
            } else {
                observe_slots(circuit, &mut before);
            }
        })?;
        let observe = |slots: &[Option<BigUint>]| -> Observed {
            self.outputs()
                .zip(slots)
                .map(|(s, v)| (s.name.clone(), v.clone()))
                .collect()
        };
        Ok((observe(&before), observe(&self.slots)))
    }

    /// Advance exactly one event and preserve each output's known-bit mask.
    /// A 1 in the mask means the corresponding bit of the value is known.
    /// Unknown positions have canonical zero data. A latch that has never
    /// opened has no known bits, even when its combinational driver is known.
    pub fn event_bits(&mut self, inputs: &Values) -> Result<ObservedBits> {
        self.event_slots(inputs)?;
        Ok(observe_bits(&self.circuit, self.observed))
    }

    /// Sample both phases of one event, retaining partial knowledge.
    pub fn event_bits_phases(&mut self, inputs: &Values) -> Result<(ObservedBits, ObservedBits)> {
        let before = self.advance(inputs, |circuit, valid, _| observe_bits(circuit, valid))?;
        Ok((before, observe_bits(&self.circuit, self.observed)))
    }

    /// Borrow the current observation in [Self::outputs] order. A port with
    /// any unknown bit is `None`. A closed latch retains its last observation.
    pub fn event_slots(&mut self, inputs: &Values) -> Result<&[Option<BigUint>]> {
        self.advance(inputs, |_, _, _| ())?;
        Ok(&self.slots)
    }

    fn advance<T>(
        &mut self,
        inputs: &Values,
        before: impl FnOnce(&Circuit<'_>, bool, Option<&[Option<BigUint>]>) -> T,
    ) -> Result<T> {
        let circuit = &mut self.circuit;
        circuit.validate(inputs, false, |v| Some(v))?;
        if let Some(latch) = &circuit.design.latch {
            if inputs[&latch.gate].is_one() != latch.high {
                return Ok(before(circuit, self.observed, Some(&self.slots)));
            }
        }

        // Advance a tentative history. A failed release or memory control
        // check must not consume an edge in this or any other domain.
        for (i, domain) in self.domains.iter().enumerate() {
            self.pending[i] = self.clocks[i];
            self.actions[i] = self.pending[i].advance(domain, inputs)?;
        }
        let actions = &self.actions;
        let clocks = &self.pending;
        // A successful previous event left all combinational results settled,
        // including read ports and masks. Always recheck the complete inputs.
        if !std::mem::take(&mut self.settled) || !circuit.same_inputs(inputs) {
            circuit.drive(inputs);
            circuit.settle_tracked();
        }
        let snapshot = before(circuit, true, None);
        let changed = with_bank!(&mut circuit.bank, state => {
            let memory_changed = state.commit_memories(
                circuit.design, &circuit.program,
                |i| self.memory_domains[i].map_or((Action::Hold, Action::Hold),
                    |(r, w)| (actions[r], actions[w])),
            )?;
            // A synchronizer sampling the remote release on this same
            // instant must see the old value, including on release edge #2.
            let mut changed = state.commit_events(&self.regs, actions) || memory_changed;
            for &(domain, slot) in &self.releases {
                if let Some(remaining) = clocks[domain].release {
                    if clocks[domain].release != self.clocks[domain].release {
                        state.values[slot] = (remaining == 0).into();
                        state.unknown[slot] = false.into();
                        changed = true;
                    }
                }
            }
            changed
        });
        std::mem::swap(&mut self.clocks, &mut self.pending);
        self.observed = true;
        if changed {
            circuit.settle_tracked();
        }
        self.settled = true;
        observe_slots(circuit, &mut self.slots);
        Ok(snapshot)
    }
}

fn observe_bits(circuit: &Circuit<'_>, observed: bool) -> ObservedBits {
    let mut outputs = BTreeMap::new();
    with_bank!(&circuit.bank, state => {
        for &(signal, slot) in &circuit.outputs {
            let bits = if observed {
                let full = (BigUint::one() << signal.ty.width()) - 1u32;
                let known = full ^ state.unknown[slot].snapshot();
                Bits { value: state.values[slot].snapshot() & &known, known }
            } else {
                Bits { value: BigUint::ZERO, known: BigUint::ZERO }
            };
            outputs.insert(signal.name.clone(), bits);
        }
    });
    outputs
}

fn observe_slots(circuit: &Circuit<'_>, slots: &mut [Option<BigUint>]) {
    with_bank!(&circuit.bank, state => {
        for (slot, &(_, id)) in slots.iter_mut().zip(&circuit.outputs) {
            if state.unknown[id].is_zero() {
                state.values[id].store(slot.get_or_insert(BigUint::ZERO));
            } else {
                *slot = None;
            }
        }
    });
}

impl<T: Word> State<T> {
    // Synchronizers may read other state slots directly. Snapshot every
    // source before updating the first destination, including its mask.
    fn commit_events(&mut self, registers: &[Register], actions: &[Action]) -> bool {
        let writes = &mut self.event_writes;
        for reg in registers {
            let source = match actions[reg.domain] {
                Action::Hold => continue,
                Action::Reset => reg.reset, // synchronizer stages reset to zero
                Action::Capture => Some(reg.next),
            };
            // Do not use value equality alone. For example, a zero
            // register leaving its initial unknown state changes its mask.
            let slot = reg.slot;
            if let Some(id) = source {
                if self.values[id] != self.values[slot] || self.unknown[id] != self.unknown[slot] {
                    writes.push((slot, self.values[id].clone(), self.unknown[id].clone()));
                }
            } else if !self.values[slot].is_zero() || !self.unknown[slot].is_zero() {
                writes.push((slot, T::zero(), T::zero()));
            }
        }
        let changed = !writes.is_empty();
        for (slot, value, unknown) in writes.drain(..) {
            self.values[slot] = value;
            self.unknown[slot] = unknown;
        }
        changed
    }
}

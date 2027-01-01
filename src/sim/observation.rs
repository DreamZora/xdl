//! Opt-in observations of the same settled slots used for state commit.
//! Ordinary simulation never allocates or retains these snapshots.
use super::memory::Bits;
use super::plan::{Instruction, Program};
use super::word::State;
use super::{
    with_bank, Bank, Circuit, EventInterpreter, Interpreter, SimulationPlan, Values, Word,
};
use crate::ir::{Design, Role, Type};
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::One;

/// Both arrays follow the flattened design's own indices, not execution
/// slots. The clock of an implicit-edge replay has no observed level.
pub struct Snapshot {
    pub nodes: Vec<Bits<BigUint>>,
    pub signals: Vec<Bits<BigUint>>,
}

fn memory_slots(design: &Design, program: &Program) -> Vec<usize> {
    let mut ports = vec![0; design.memories.len()];
    for (slot, instruction) in program.code.iter().enumerate() {
        if let Instruction::Read(index, _) = instruction {
            ports[*index] = slot;
        }
    }
    ports
}

impl Circuit<'_> {
    fn snapshot(&self, inputs: &Values) -> Snapshot {
        with_bank!(&self.bank, state => self.snapshot_from(state,inputs))
    }

    fn snapshot_from<T: Word>(&self, state: &State<T>, inputs: &Values) -> Snapshot {
        let ports = memory_slots(self.design, &self.program);
        let read = |slot: usize, width: usize| {
            let mut known = (BigUint::one() << width) - 1u8;
            if let Some(x) = state.unknown.get(slot) {
                known ^= x.snapshot();
            }
            Bits {
                value: state.values[slot].snapshot() & &known,
                known,
            }
        };
        let nodes: Vec<_> = self
            .design
            .nodes
            .iter()
            .zip(&self.program.nodes)
            .map(|(n, &slot)| read(slot, n.ty.width()))
            .collect();
        let mut storage = self.program.external + self.inputs.len();
        let signals = self
            .design
            .signals
            .iter()
            .map(|s| match s.role {
                Role::Input if s.ty == Type::Clock && !inputs.contains_key(&s.name) => Bits {
                    value: BigUint::ZERO,
                    known: BigUint::ZERO,
                },
                // Clocks are consumed separately on combinational cache hits.
                Role::Input => Bits {
                    value: inputs[&s.name].clone(),
                    known: (BigUint::one() << s.ty.width()) - 1u8,
                },
                Role::Memory { index } => read(ports[index], s.ty.width()),
                Role::Output { drive } => nodes[drive].clone(),
                Role::Let { bind } => nodes[bind].clone(),
                Role::Reg { .. } | Role::Released | Role::SyncLevel { .. } => {
                    let slot = storage;
                    storage += 1;
                    read(slot, s.ty.width())
                }
                Role::InstanceOutput => unreachable!("the plan has been flattened"),
            })
            .collect();
        Snapshot { nodes, signals }
    }
}

impl Interpreter<'_> {
    /// Like `step`, but capture all signal and node values on both sides
    /// of the edge. There is no "before" on first reset or combinational input.
    pub fn step_snapshot(&mut self, inputs: &Values) -> Result<(Option<Snapshot>, Snapshot)> {
        self.advance(inputs, |circuit, _| circuit.snapshot(inputs))
    }
}

impl EventInterpreter<'_> {
    /// Snapshot one event, even when several domains commit simultaneously.
    pub fn event_snapshot(&mut self, inputs: &Values) -> Result<(Snapshot, Snapshot)> {
        if let Some(latch) = &self.circuit.design.latch {
            return Err(Error::new(
                latch.at,
                "E_TARGET",
                "node snapshots do not support latches",
            ));
        }
        let before = self.advance(inputs, |circuit, _, _| circuit.snapshot(inputs))?;
        Ok((before, self.circuit.snapshot(inputs)))
    }
}

/// Only the requested bit ranges, in the order supplied to the observer.
pub struct SignalSample {
    pub before: Option<Vec<Bits<BigUint>>>,
    pub after: Vec<Bits<BigUint>>,
}

enum Run<'a> {
    Samples(Box<Interpreter<'a>>),
    Events(Box<EventInterpreter<'a>>),
}

/// The runner owns its bindings. A slot can never be reused in a different plan.
pub struct SignalObserver<'a> {
    run: Run<'a>,
    taps: Vec<Tap<'a>>,
}

enum Source<'a> {
    Input(&'a str),
    Slot(usize),
}

struct Tap<'a> {
    source: Source<'a>,
    low: usize,
    width: usize,
    mask: BigUint,
}

impl SimulationPlan {
    /// Bind (flattened signal index, low bit, width) to a fresh interpreter.
    /// Inputs come from the current row: clock slots can be stale on a
    /// combinational cache hit. Observing a subrange never alters the graph.
    pub fn signal_observer(
        &self,
        events: bool,
        ranges: &[(usize, usize, usize)],
    ) -> Result<SignalObserver<'_>> {
        let run = if events {
            Run::Events(Box::new(self.event_interpreter()?))
        } else {
            Run::Samples(Box::new(self.interpreter()?))
        };
        let circuit = match &run {
            Run::Samples(s) => &s.circuit,
            Run::Events(s) => &s.circuit,
        };
        let d = self.design();
        let program = &circuit.program;
        let ports = memory_slots(d, program);
        let mut state = program.external + circuit.inputs.len();
        let mut slots = Vec::with_capacity(d.signals.len());
        for signal in &d.signals {
            slots.push(match signal.role {
                Role::Input => None,
                Role::Let { bind } => Some(program.nodes[bind]),
                Role::Output { drive } => Some(program.nodes[drive]),
                Role::Memory { index } => Some(ports[index]),
                Role::Reg { .. } | Role::Released | Role::SyncLevel { .. } => {
                    state += 1;
                    Some(state - 1)
                }
                Role::InstanceOutput => unreachable!("flattened plan"),
            });
        }
        let mut taps = Vec::with_capacity(ranges.len());
        for &(index, low, width) in ranges {
            let s = d
                .signals
                .get(index)
                .ok_or_else(|| Error::new(d.at, "E_PROBE", "unknown signal"))?;
            if width == 0 || low.saturating_add(width) > s.ty.width() {
                return Err(Error::new(s.at, "E_PROBE", "bit range outside signal"));
            }
            if !events && s.ty == Type::Clock {
                return Err(Error::new(
                    s.at,
                    "E_PROBE",
                    "implicit clock has no level; use --events",
                ));
            }
            if d.latch.is_some() && !matches!(s.role, Role::Input | Role::Output { .. }) {
                return Err(Error::new(
                    s.at,
                    "E_PROBE",
                    "only ports can be observed on a latch",
                ));
            }
            taps.push(Tap {
                source: slots[index].map_or(Source::Input(&s.name), Source::Slot),
                low,
                width,
                mask: BigUint::mask(width),
            });
        }
        Ok(SignalObserver { run, taps })
    }
}

impl Circuit<'_> {
    fn sample_taps(&self, inputs: &Values, taps: &[Tap<'_>], valid: bool) -> Vec<Bits<BigUint>> {
        with_bank!(&self.bank, state => {
            taps.iter().map(|tap| {
                let mut known = tap.mask.clone();
                let value = match tap.source {
                    Source::Input(name) => inputs[name].slice(tap.low, tap.width),
                    // A latch which has never opened has no visible value.
                    Source::Slot(_) if !valid => return Bits { value: BigUint::ZERO, known: BigUint::ZERO },
                    Source::Slot(slot) => {
                        if let Some(x) = state.unknown.get(slot) {
                            known ^= x.slice(tap.low, tap.width).snapshot();
                        }
                        state.values[slot].slice(tap.low, tap.width).snapshot() & &known
                    }
                };
                Bits { value, known }
            }).collect()
        })
    }
}

impl SignalObserver<'_> {
    /// Execute the unrecorded prefix without copying signal values.
    pub fn advance(&mut self, inputs: &Values) -> Result<()> {
        match &mut self.run {
            Run::Samples(sim) => sim.advance(inputs, |_, _| ()).map(drop),
            Run::Events(sim) => sim.advance(inputs, |_, _, _| ()).map(drop),
        }
    }

    /// Capture both phases around one atomic update; the first implicit
    /// reset and combinational samples have no before phase.
    pub fn sample(&mut self, inputs: &Values) -> Result<SignalSample> {
        let taps = &self.taps;
        match &mut self.run {
            Run::Samples(sim) => {
                let (before, after) =
                    sim.advance(inputs, |circuit, _| circuit.sample_taps(inputs, taps, true))?;
                Ok(SignalSample { before, after })
            }
            Run::Events(sim) => {
                let (before, valid) = sim.advance(inputs, |circuit, valid, _| {
                    (circuit.sample_taps(inputs, taps, valid), valid)
                })?;
                Ok(SignalSample {
                    before: Some(before),
                    after: sim.circuit.sample_taps(inputs, taps, valid),
                })
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::project::Project;
    use std::collections::BTreeMap;

    #[test]
    fn observing_only_two_slices_preserves_unknown_bits_and_clock_changes() {
        let text = "module Wide(in c:clock,in d:uint[257] @sys,out q:uint[257] @sys) {
            domain sys = rising(c) reset none
            sync sys { reg held:uint[257] next held=d drive q=held }
        }";
        let build = Project::default()
            .build(
                &BTreeMap::from([("a.xum".to_string(), text.to_string())]),
                "a.xum",
                &Default::default(),
            )
            .unwrap();
        let plan = build.simulation_plan().unwrap();
        let id = |name: &str| {
            plan.design()
                .signals
                .iter()
                .position(|s| s.name == name)
                .unwrap()
        };
        let taps = [(id("q"), 254, 3), (id("held"), 127, 3), (id("c"), 0, 1)];
        let mut sim = plan.signal_observer(true, &taps).unwrap();
        let mut pins = Values::from([
            ("c".into(), BigUint::ZERO),
            (
                "d".into(),
                (BigUint::from(5u8) << 254usize) | (BigUint::from(3u8) << 127usize),
            ),
        ]);
        let cold = sim.sample(&pins).unwrap();
        assert_eq!(cold.after[0].known, BigUint::ZERO);
        pins.insert("c".into(), 1u8.into());
        let edge = sim.sample(&pins).unwrap();
        assert_eq!(edge.before.unwrap()[1].known, BigUint::ZERO);
        assert_eq!(
            edge.after[0],
            Bits {
                value: 5u8.into(),
                known: 7u8.into()
            }
        );
        assert_eq!(
            edge.after[1],
            Bits {
                value: 3u8.into(),
                known: 7u8.into()
            }
        );
        assert_eq!(edge.after[2].value, BigUint::one());
        pins.insert("c".into(), BigUint::ZERO);
        let falling = sim.sample(&pins).unwrap();
        assert_eq!(falling.after[2].value, BigUint::ZERO);
        assert_eq!(falling.after[0], edge.after[0]);
        assert_eq!(
            plan.signal_observer(true, &[(id("q"), 257, 1)])
                .err()
                .unwrap()
                .code,
            "E_PROBE"
        );
    }
}

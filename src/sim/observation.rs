//! Opt-in observations of the same settled slots used for state commit.
//! Ordinary simulation never allocates or retains these snapshots.
use super::memory::Bits;
use super::plan::Instruction;
use super::word::State;
use super::{with_bank, Bank, Circuit, EventInterpreter, Interpreter, Values, Word};
use crate::ir::{Role, Type};
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::One;

/// Both arrays follow the flattened design's own indices, not execution
/// slots. The clock of an implicit-edge replay has no observed level.
pub struct Snapshot {
    pub nodes: Vec<Bits<BigUint>>,
    pub signals: Vec<Bits<BigUint>>,
}

impl Circuit<'_> {
    fn snapshot(&self, inputs: &Values) -> Snapshot {
        with_bank!(&self.bank, state => self.snapshot_from(state,inputs))
    }

    fn snapshot_from<T: Word>(&self, state: &State<T>, inputs: &Values) -> Snapshot {
        let mut ports = vec![0; self.design.memories.len()];
        for (slot, instruction) in self.program.code.iter().enumerate() {
            if let Instruction::Read(index, _) = instruction {
                ports[*index] = slot;
            }
        }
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

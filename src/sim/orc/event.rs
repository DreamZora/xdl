//! ORC compiles both planes of the explicit-clock settle graph. The event
//! scheduler still owns history, edge validation and atomic simultaneous commit.
use super::{lower, native, wide, Error, Result, SimulationPlan};
use crate::sim::{word::State, Bank, EventInterpreter, Word};

#[derive(Debug)]
pub(in crate::sim) struct EventKernel {
    kernel: native::Kernel,
    wide: Option<wide::Layout>,
}

pub(in crate::sim) enum Settle<'a> {
    Scalar(&'a EventKernel),
    Wide(wide::Runner<'a>),
}

impl SimulationPlan {
    /// True only after compiling this specialization for explicit events.
    pub fn has_orc_events(&self) -> bool {
        matches!(self.native_events.get(), Some(Ok(_)))
    }

    /// Bind a fresh runner to the native event graph. This is separate from
    /// implicit-edge compilation: input layouts and unknown bits differ.
    pub fn orc_events(&self) -> Result<EventInterpreter<'_>> {
        let mut runner = self.event_interpreter()?;
        let kernel = self
            .native_events
            .get_or_init(|| {
                let (ir, wide) = if matches!(runner.circuit.bank, Bank::Big(_)) {
                    let (ir, layout) = wide::lower(&runner.circuit, true)?;
                    (ir, Some(layout))
                } else {
                    (lower::event::lower(&runner.circuit), None)
                };
                native::compile(&ir)
                    .map(|kernel| EventKernel { kernel, wide })
                    .map_err(|message| Error::new(self.design().at, "E_ORC", message))
            })
            .as_ref()
            .map_err(Clone::clone)?;
        runner.circuit.native = Some(match &kernel.wide {
            Some(layout) => Settle::Wide(layout.bind(&kernel.kernel, &runner.circuit)),
            None => Settle::Scalar(kernel),
        });
        Ok(runner)
    }
}

impl Settle<'_> {
    pub(in crate::sim) fn settle(&mut self, bank: &mut Bank) {
        match (self, bank) {
            (Self::Scalar(k), Bank::U64(state)) => k.run(state),
            (Self::Scalar(k), Bank::U128(state)) => k.run(state),
            (Self::Wide(k), Bank::Big(state)) => k.run(state),
            _ => unreachable!("compiled bank and execution plan must match"),
        }
    }
}

impl EventKernel {
    fn run<T: Word>(&self, state: &mut State<T>) {
        let ports: Vec<_> = state
            .memories
            .iter()
            .map(|m| m.read_slice().as_ptr())
            .collect();
        // SAFETY: only orc_events binds this kernel to a state. Compilation
        // and allocation use the exact same checked program and bank width.
        // Every load/store targets an existing slot in separate planes.
        // The read-only ports point to live repr(C) Bits<u64> or Bits<u128>;
        // registered reads use slot 0 and read_now clamps to the bank depth.
        // No pointer survives this call. Empty slices are never dereferenced.
        unsafe {
            self.kernel.run(
                ports.as_ptr().cast(),
                state.values.as_mut_ptr().cast(),
                state.unknown.as_mut_ptr().cast(),
                1,
                0,
            )
        }
    }
}

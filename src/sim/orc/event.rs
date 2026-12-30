//! ORC compiles both planes of the explicit-clock settle graph. The event
//! scheduler still owns history, edge validation and atomic simultaneous commit.
use super::{check_width, lower, native, Error, Result, SimulationPlan};
use crate::sim::{word::State, Bank, EventInterpreter, Word};

#[derive(Debug)]
pub(in crate::sim) struct EventKernel(native::Kernel);

impl SimulationPlan {
    /// True only after compiling this specialization for explicit events.
    pub fn has_orc_events(&self) -> bool {
        matches!(self.native_events.get(), Some(Ok(_)))
    }

    /// Bind a fresh runner to the native event graph. This is separate from
    /// implicit-edge compilation: input layouts and unknown bits differ.
    pub fn orc_events(&self) -> Result<EventInterpreter<'_>> {
        match self.native_events.get() {
            Some(Err(error)) => return Err(error.clone()),
            Some(Ok(_)) => (),
            None => check_width(self.design())?,
        }
        let mut runner = self.event_interpreter()?;
        let kernel = self.native_events.get_or_init(|| {
            let ir = lower::event::lower(&runner.circuit);
            native::compile(&ir)
                .map(EventKernel)
                .map_err(|message| Error::new(self.design().at, "E_ORC", message))
        });
        runner.circuit.native_events = Some(kernel.as_ref().map_err(Clone::clone)?);
        Ok(runner)
    }
}

impl EventKernel {
    pub(in crate::sim) fn settle(&self, bank: &mut Bank) {
        match bank {
            Bank::U64(state) => self.run(state),
            Bank::U128(state) => self.run(state),
            Bank::Big(_) => unreachable!("checked ORC graph width"),
        }
    }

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
            self.0.run(
                ports.as_ptr().cast(),
                state.values.as_mut_ptr().cast(),
                state.unknown.as_mut_ptr().cast(),
                1,
                0,
            )
        }
    }
}

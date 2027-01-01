//! Shared expression evaluator and implicit-edge interpreter for a checked module.
//! Inputs and registers occupy slots beyond the expression array. Reference
//! aliases used for next state snapshot their source before simultaneous commit.
use crate::ir::{Bin, Design, Edge, Id, Op, ResetMode, Role, Signal, Type};
use crate::project::DefinitionIr;
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::{One, ToPrimitive};
use std::sync::Arc;
use std::{borrow::Cow, collections::BTreeMap, sync::OnceLock};

mod events;
mod hierarchy;
pub(crate) use hierarchy::Fragment;
pub use hierarchy::FragmentStats;
mod observation;
pub use observation::{SignalObserver, SignalSample, Snapshot};
pub mod memory;
#[cfg(feature = "llvm-orc")]
mod orc;
#[cfg(feature = "llvm-orc")]
pub use orc::{Orc, OrcInputs, OrcTimings, OrcTrace};
mod plan;
mod ports;
#[cfg(test)]
mod products;
mod unknown;
mod word;
pub use events::{
    Action as ClockAction, Clock as SamplingClock, EventInterpreter, Observed, ObservedBits,
};
use plan::Program;
use word::{with_bank, Bank, Word};

pub type Values = BTreeMap<String, BigUint>;

#[derive(Debug, PartialEq, Eq)]
pub struct Sample {
    pub before: Option<Values>,
    pub after: Values,
}

/// Diagnostic timings for the profile_replay example. Never compare an
/// instrumented kernel's throughput to that of an ordinary build.
#[cfg(feature = "profile-replay")]
#[derive(Default)]
pub struct ReplayProfile {
    pub settles: usize,
    pub settle: std::time::Duration,
    pub commit: std::time::Duration,
    pub observe: std::time::Duration,
    /// Subintervals of dispatch, exclusive of settle, commit and observe.
    pub validate: std::time::Duration,
    pub drive: std::time::Duration,
}

type ProgramCache = OnceLock<Result<Program>>;

#[derive(Default, Debug)]
struct PortIndex {
    inputs: Vec<usize>,
    outputs: Vec<usize>,
}

/// A checked specialization and its lazily compiled execution plans. Only
/// immutable data is shared. Explicit events have a different input layout
/// from implicit steps, so each mode compiles at most once independently.
#[derive(Debug)]
pub struct SimulationPlan {
    graph: Arc<DefinitionIr>,
    ports: OnceLock<PortIndex>,
    instances: OnceLock<BTreeMap<String, usize>>,
    steps: ProgramCache,
    events: ProgramCache,
    #[cfg(feature = "llvm-orc")]
    native: OnceLock<Result<orc::Compiled>>,
    #[cfg(feature = "llvm-orc")]
    native_events: OnceLock<Result<orc::EventKernel>>,
}

impl SimulationPlan {
    fn new(design: Design) -> Self {
        Self::shared(Arc::new(DefinitionIr { design }))
    }

    fn shared(graph: Arc<DefinitionIr>) -> Self {
        Self {
            graph,
            ports: OnceLock::new(),
            instances: OnceLock::new(),
            steps: OnceLock::new(),
            events: OnceLock::new(),
            #[cfg(feature = "llvm-orc")]
            native: OnceLock::new(),
            #[cfg(feature = "llvm-orc")]
            native_events: OnceLock::new(),
        }
    }

    pub fn design(&self) -> &Design {
        &self.graph.design
    }

    fn port_index(&self) -> &PortIndex {
        // Expanded children contribute many internal wires but no external
        // pins. Keep just the indices, not a second set of signals or names.
        self.ports.get_or_init(|| {
            let mut index = PortIndex::default();
            for (id, signal) in self.design().signals.iter().enumerate() {
                match signal.role {
                    Role::Input => index.inputs.push(id),
                    Role::Output { .. } => index.outputs.push(id),
                    _ => (),
                }
            }
            index
        })
    }

    /// External inputs in declaration order, including explicit clock pins.
    pub fn input_signals(&self) -> impl ExactSizeIterator<Item = &Signal> {
        let signals = &self.design().signals;
        self.port_index().inputs.iter().map(move |&i| &signals[i])
    }

    /// External outputs in declaration order, including requested probes.
    pub fn output_signals(&self) -> impl ExactSizeIterator<Item = &Signal> {
        let signals = &self.design().signals;
        self.port_index().outputs.iter().map(move |&i| &signals[i])
    }

    /// Whether a replay in this mode would reuse compiled instructions.
    /// A cached error or a plan for the other clocking mode is not a hit.
    pub fn has_program(&self, explicit_clocks: bool) -> bool {
        let cache = if explicit_clocks {
            &self.events
        } else {
            &self.steps
        };
        matches!(cache.get(), Some(Ok(_)))
    }

    /// Fresh state, including reset history, even after a cache hit.
    pub fn interpreter(&self) -> Result<Interpreter<'_>> {
        Interpreter::create(self.design(), Some(&self.steps), "interpreter")
    }

    /// Fresh clock history, unknown bits and synchronizers.
    pub fn event_interpreter(&self) -> Result<EventInterpreter<'_>> {
        EventInterpreter::create(self.design(), Some(&self.events))
    }
}

pub struct Interpreter<'a> {
    circuit: Circuit<'a>,
    registers: Vec<(Id, Id, Id)>,
    initialized: bool,
    // Only a successful post-edge settle may supply the next pre-edge slots.
    settled: bool,
}

struct Circuit<'a> {
    design: &'a Design,
    inputs: Vec<(&'a Signal, Id)>,
    outputs: Vec<(&'a Signal, Id)>,
    program: Cow<'a, Program>,
    bank: Bank,
    track_bits: bool,
    #[cfg(feature = "llvm-orc")]
    native: Option<orc::Settle<'a>>,
    #[cfg(feature = "profile-replay")]
    profile: ReplayProfile,
}

impl<'a> Interpreter<'a> {
    /// Instantiate a fresh state bank. The design must come from Xumi elaboration.
    pub fn new(design: &'a Design) -> Result<Self> {
        Self::create(design, None, "interpreter")
    }

    fn create(
        design: &'a Design,
        cache: Option<&'a ProgramCache>,
        engine: &'static str,
    ) -> Result<Self> {
        let unsupported = |at| {
            Error::new(
                at,
                "E_TARGET",
                format!("{engine} requires combinational logic or one edge with synchronous reset"),
            )
        };
        if let Some(latch) = &design.latch {
            return Err(unsupported(latch.at));
        }
        let mut domains = design.domains.values();
        let domain = domains.next();
        if let Some(other) = domains.next() {
            return Err(unsupported(other.at));
        }
        if let Some(d) = domain {
            if d.mode != ResetMode::Sync || d.reset.is_none() || d.edge == Edge::Both {
                return Err(unsupported(d.at));
            }
        }
        for s in &design.signals {
            // Without a sampling domain the sole clock input can be an I/O
            // timing reference. Elaboration prohibits reading it as data.
            if (s.ty == Type::Clock && domain.is_some_and(|d| d.clock != s.name))
                || matches!(
                    s.role,
                    Role::Released | Role::SyncLevel { .. } | Role::Reg { reset: None, .. }
                )
            {
                return Err(unsupported(s.at));
            }
        }
        let circuit = Circuit::new(design, false, cache)?;
        let mut registers = vec![];
        for (s, slot) in storage(design, false).zip(circuit.program.external..) {
            if let Role::Reg {
                reset: Some(reset),
                next,
            } = s.role
            {
                registers.push((
                    slot,
                    circuit.program.nodes[reset],
                    circuit.program.nodes[next],
                ));
            }
        }
        Ok(Self {
            circuit,
            registers,
            initialized: false,
            settled: false,
        })
    }

    #[cfg(feature = "profile-replay")]
    pub fn profile(&self) -> &ReplayProfile {
        &self.circuit.profile
    }

    /// Arithmetic representation selected from this graph's maximum width.
    pub fn arithmetic(&self) -> &'static str {
        self.circuit.bank.name()
    }

    /// Whether this implicit plan propagates unknown bits from uninitialized RAM.
    pub fn tracks_unknown(&self) -> bool {
        self.circuit.track_bits
    }

    /// Number of numeric slots, including temporaries, inputs and state.
    pub fn slot_count(&self) -> usize {
        with_bank!(&self.circuit.bank, state => state.values.len())
    }

    /// Number of operations visited per combinational evaluation.
    pub fn instruction_count(&self) -> usize {
        self.circuit.program.code.len()
    }

    /// Output slots follow declaration order. Indices are local to this design.
    pub fn outputs(&self) -> impl ExactSizeIterator<Item = &'a Signal> + '_ {
        self.circuit.outputs.iter().map(|&(signal, _)| signal)
    }

    /// Advance one active edge, or evaluate one combinational input vector.
    /// Invalid input never advances the state.
    pub fn step(&mut self, inputs: &Values) -> Result<Sample> {
        let (before, after) = self.advance(inputs, |circuit, _| {
            with_bank!(&circuit.bank, state => circuit.outputs.iter()
                .map(|(s, id)| (s.name.clone(), state.values[*id].snapshot()))
                .collect())
        })?;
        Ok(Sample { before, after })
    }

    /// Write into reusable buffers in [Self::outputs] order. Both slices must
    /// have exactly one slot per output. Returns whether `before` was written.
    /// The first reset and combinational samples leave `before` untouched.
    /// Invalid input or buffer lengths change neither state nor output slots.
    pub fn step_into(
        &mut self,
        inputs: &Values,
        before: &mut [BigUint],
        after: &mut [BigUint],
    ) -> Result<bool> {
        let n = self.circuit.outputs.len();
        if before.len() != n || after.len() != n {
            return Err(Error::new(
                self.circuit.design.at,
                "E_VECTOR",
                format!(
                    "expected {n} output slots per phase, got {} before and {} after",
                    before.len(),
                    after.len()
                ),
            ));
        }
        let (previous, ()) = self.advance(inputs, |circuit, old| {
            let slots = if old { &mut *before } else { &mut *after };
            with_bank!(&circuit.bank, state => {
                for (slot, &(_, id)) in slots.iter_mut().zip(&circuit.outputs) {
                    state.values[id].store(slot);
                }
            });
        })?;
        Ok(previous.is_some())
    }

    // Share validation, old-state evaluation and simultaneous commit across
    // the owned and caller-buffered interfaces.
    fn advance<T>(
        &mut self,
        inputs: &Values,
        capture: impl FnMut(&Circuit<'a>, bool) -> T,
    ) -> Result<(Option<T>, T)> {
        #[cfg(feature = "profile-replay")]
        let start = std::time::Instant::now();
        self.validate(inputs, false)?;
        let circuit = &mut self.circuit;
        #[cfg(feature = "profile-replay")]
        let checked = std::time::Instant::now();
        // Input validation is unconditional. Invalidate before any fallible
        // work so a retry after an unknown output or write cannot reuse it.
        let reuse = std::mem::take(&mut self.settled) && circuit.same_inputs(inputs);
        if !reuse {
            circuit.drive(inputs);
        }
        #[cfg(feature = "profile-replay")]
        {
            circuit.profile.drive += checked.elapsed();
            circuit.profile.validate += checked - start;
        }
        let reset = circuit.design.domains.values().next().is_some_and(|d| {
            let pin = d.reset.as_ref().expect("validated synchronous reset");
            inputs[pin].is_one() == d.active_high
        });
        self.advance_driven(reuse, reset, capture)
    }

    // Both the interpreter and the compiled multiword graph use the same
    // clock, control validation and atomic commit after installing inputs.
    fn advance_driven<T>(
        &mut self,
        reuse: bool,
        reset: bool,
        mut capture: impl FnMut(&Circuit<'a>, bool) -> T,
    ) -> Result<(Option<T>, T)> {
        let circuit = &mut self.circuit;
        let mut before = None;
        if let Some(d) = circuit.design.domains.values().next() {
            if self.initialized {
                if !reuse {
                    circuit.settle_implicit()?;
                }
                before = Some(circuit.observe(|c| capture(c, true)));
            } else {
                first_reset(d, reset)?;
            }
            // Reset values are constants. Every next-state root is a snapshot
            // in the node array, never a direct alias of a mutable state slot.
            #[cfg(feature = "profile-replay")]
            let start = std::time::Instant::now();
            with_bank!(&mut circuit.bank, state => {
                if !circuit.design.memories.is_empty() {
                    let action = if reset { events::Action::Reset } else { events::Action::Capture };
                    state.commit_memories(circuit.design, &circuit.program, |_| (action, action))?;
                }
                if circuit.track_bits {
                    let (nodes, signals) = state.unknown.split_at_mut(circuit.program.external);
                    for &(slot, initial, next) in &self.registers {
                        signals[slot - nodes.len()].clone_from(&nodes[if reset { initial } else { next }]);
                    }
                }
                let (nodes, signals) = state.values.split_at_mut(circuit.program.external);
                for &(slot, initial, next) in &self.registers {
                    signals[slot - nodes.len()].clone_from(&nodes[if reset { initial } else { next }]);
                }
            });
            self.initialized = true;
            #[cfg(feature = "profile-replay")]
            {
                circuit.profile.commit += start.elapsed();
            }
        }
        circuit.settle_implicit()?;
        self.settled = self.initialized;
        Ok((before, circuit.observe(|c| capture(c, false))))
    }

    pub fn validate(&self, values: &Values, outputs: bool) -> Result<()> {
        self.circuit.validate(values, outputs, |v| Some(v))
    }
}

fn first_reset(d: &crate::ir::Domain, active: bool) -> Result<()> {
    if active {
        return Ok(());
    }
    let pin = d.reset.as_ref().expect("validated synchronous reset");
    Err(Error::new(
        d.at,
        "E_UNINITIALIZED",
        format!("first edge requires {}={}", pin, u8::from(d.active_high)),
    ))
}

// A syntactically tiny subtraction (0 -% 1) can materialize a value
// as wide as its elaborated type. Bound per-value allocation here.
fn check_width(node: &crate::ir::Node) -> Result<()> {
    if node.ty.width() > 1 << 20 {
        return Err(Error::new(
            node.at,
            "E_TARGET",
            "interpreter values are limited to 1048576 bits",
        ));
    }
    Ok(())
}

// Keep all interface pins in declaration order, then a dense state bank.
// Wire and output names are aliases and never require independent storage.
fn storage(design: &Design, explicit_clocks: bool) -> impl Iterator<Item = &Signal> {
    let inputs = design
        .signals
        .iter()
        .filter(move |s| matches!(s.role, Role::Input) && (explicit_clocks || s.ty != Type::Clock));
    let registers = design.signals.iter().filter(|s| {
        matches!(
            s.role,
            Role::Reg { .. } | Role::SyncLevel { .. } | Role::Released
        )
    });
    inputs.chain(registers)
}

impl<'a> Circuit<'a> {
    fn new(
        design: &'a Design,
        explicit_clocks: bool,
        cache: Option<&'a ProgramCache>,
    ) -> Result<Self> {
        let compile = || Program::compile(design, explicit_clocks);
        let program = match cache {
            Some(cell) => Cow::Borrowed(cell.get_or_init(compile).as_ref().map_err(Clone::clone)?),
            None => Cow::Owned(compile()?),
        };
        let mut bank = Bank::new(design, program.slots);
        // Implicit replay requires an initial synchronous reset. With
        // complete images all node inputs are then known by construction.
        let track_bits = explicit_clocks || design.memories.iter().any(|m| m.initial.is_none());
        with_bank!(&mut bank, state => {
            if track_bits {
                state.init_unknown();
            }
            state.init_memories(design)?;
            for &id in &program.constants {
                let Op::Const(value) = &design.nodes[id].op else { unreachable!() };
                state.values[program.nodes[id]].load(value);
            }
        });
        let inputs = storage(design, explicit_clocks)
            .take_while(|s| matches!(s.role, Role::Input))
            .zip(program.external..)
            .collect();
        let outputs = design
            .signals
            .iter()
            .filter_map(|s| match s.role {
                Role::Output { drive } => Some((s, program.nodes[drive])),
                _ => None,
            })
            .collect();
        Ok(Self {
            design,
            inputs,
            outputs,
            program,
            bank,
            track_bits,
            #[cfg(feature = "llvm-orc")]
            native: None,
            #[cfg(feature = "profile-replay")]
            profile: ReplayProfile::default(),
        })
    }

    // The input slots remain untouched by both commit and evaluation.
    // Compare the exact values, including the reset pin, without a second bank.
    fn same_inputs(&self, inputs: &Values) -> bool {
        self.inputs.iter().all(|(signal, id)| {
            // A clock cannot be a data operand. Its current level is
            // consumed by Clock::advance even on a combinational cache hit.
            if signal.ty == Type::Clock {
                return true;
            }
            let value = &inputs[&signal.name];
            match &self.bank {
                Bank::U64(state) => value.to_u64() == Some(state.values[*id]),
                Bank::U128(state) => value.to_u128() == Some(state.values[*id]),
                Bank::Big(state) => value == &state.values[*id],
            }
        })
    }

    fn drive(&mut self, inputs: &Values) {
        with_bank!(&mut self.bank, state => {
            for (s, id) in &self.inputs {
                state.values[*id].load(&inputs[&s.name]);
            }
        });
    }

    /// Validate a complete named interface, including bit ranges and extras.
    fn validate<T>(
        &self,
        values: &BTreeMap<String, T>,
        outputs: bool,
        number: impl Fn(&T) -> Option<&BigUint>,
    ) -> Result<()> {
        let (ports, label) = if outputs {
            (&self.outputs, "output")
        } else {
            (&self.inputs, "input")
        };
        validate_ports(
            self.design,
            ports.iter().map(|&(s, _)| s),
            label,
            values,
            number,
        )
    }

    fn observe<T>(&mut self, capture: impl FnOnce(&Self) -> T) -> T {
        #[cfg(feature = "profile-replay")]
        let start = std::time::Instant::now();
        let outputs = capture(self);
        #[cfg(feature = "profile-replay")]
        {
            self.profile.observe += start.elapsed();
        }
        outputs
    }

    fn settle(&mut self) {
        #[cfg(feature = "llvm-orc")]
        if let Some(kernel) = &mut self.native {
            return kernel.settle(&mut self.bank);
        }
        #[cfg(feature = "profile-replay")]
        let start = std::time::Instant::now();
        with_bank!(&mut self.bank, state => state.settle(&self.program.code));
        #[cfg(feature = "profile-replay")]
        {
            self.profile.settle += start.elapsed();
            self.profile.settles += 1;
        }
    }
}

fn validate_ports<'a, T>(
    design: &Design,
    ports: impl ExactSizeIterator<Item = &'a Signal> + Clone,
    label: &str,
    values: &BTreeMap<String, T>,
    number: impl Fn(&T) -> Option<&BigUint>,
) -> Result<()> {
    for s in ports.clone() {
        let v = values
            .get(&s.name)
            .ok_or_else(|| Error::new(s.at, "E_VECTOR", format!("missing {label} {}", s.name)))?;
        let Some(v) = number(v) else { continue };
        if v.bits() > s.ty.width() as u64 {
            return Err(Error::new(
                s.at,
                "E_VECTOR",
                format!("{label} {}={v} does not fit {} bits", s.name, s.ty.width()),
            ));
        }
    }
    if values.len() != ports.len() {
        let extra = values
            .keys()
            .find(|k| !ports.clone().any(|s| s.name == **k))
            .unwrap();
        return Err(Error::new(
            design.at,
            "E_VECTOR",
            format!("unexpected {label} {extra}"),
        ));
    }
    Ok(())
}

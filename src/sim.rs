//! Shared expression evaluator and implicit-edge interpreter for a checked module.
//! Inputs and registers occupy slots beyond the expression array. Reference
//! nodes snapshot those slots, so all updates read the same old register bank.
use crate::ir::{Bin, Design, Edge, Id, Op, ResetMode, Role, Signal, Type};
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::One;
use std::collections::BTreeMap;

mod events;
mod hierarchy;
mod unknown;
mod word;
pub use events::{EventInterpreter, Observed};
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
}

pub struct Interpreter<'a> {
    circuit: Circuit<'a>,
    registers: Vec<(Id, Id, Id)>,
    initialized: bool,
}

struct Circuit<'a> {
    design: &'a Design,
    inputs: Vec<(&'a Signal, Id)>,
    outputs: Vec<(&'a Signal, Id)>,
    // Each Ref reads a resolved input/register slot or a preceding let root.
    references: Vec<Id>,
    bank: Bank,
    #[cfg(feature = "profile-replay")]
    profile: ReplayProfile,
}

impl<'a> Interpreter<'a> {
    /// Instantiate a fresh state bank. The design must come from XDL elaboration.
    pub fn new(design: &'a Design) -> Result<Self> {
        let unsupported = |at| {
            Error::new(
                at,
                "E_TARGET",
                "interpreter requires combinational logic or one edge with synchronous reset",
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
            if s.ty == Type::Clock && domain.is_none_or(|d| d.clock != s.name) {
                return Err(unsupported(s.at));
            }
        }
        let mut registers = vec![];
        for (s, slot) in storage(design, false) {
            match s.role {
                Role::Reg {
                    reset: Some(reset),
                    next,
                } => {
                    registers.push((slot, reset, next));
                }
                Role::SyncLevel { .. } | Role::Reg { reset: None, .. } => {
                    return Err(unsupported(s.at))
                }
                _ => (),
            }
        }
        Ok(Self {
            circuit: Circuit::new(design, false)?,
            registers,
            initialized: false,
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

    /// Number of numeric slots, including temporaries, inputs and state.
    pub fn slot_count(&self) -> usize {
        with_bank!(&self.circuit.bank, state => state.values.len())
    }

    /// Number of operations visited per combinational evaluation.
    pub fn instruction_count(&self) -> usize {
        self.circuit.design.nodes.len()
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
        mut capture: impl FnMut(&Circuit<'a>, bool) -> T,
    ) -> Result<(Option<T>, T)> {
        self.validate(inputs, false)?;
        let circuit = &mut self.circuit;
        circuit.drive(inputs);
        let mut before = None;
        if let Some(d) = circuit.design.domains.values().next() {
            let pin = d.reset.as_ref().expect("validated synchronous reset");
            let reset = inputs[pin].is_one() == d.active_high;
            if self.initialized {
                circuit.settle();
                before = Some(circuit.observe(|c| capture(c, true)));
            } else if !reset {
                return Err(Error::new(
                    d.at,
                    "E_UNINITIALIZED",
                    format!("first edge requires {}={}", pin, u8::from(d.active_high)),
                ));
            }
            // Reset values are constants. Every next-state root is a snapshot
            // in the node array, never a direct alias of a mutable state slot.
            #[cfg(feature = "profile-replay")]
            let start = std::time::Instant::now();
            with_bank!(&mut circuit.bank, state => {
                let (nodes, signals) = state.values.split_at_mut(circuit.design.nodes.len());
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
        circuit.settle();
        Ok((before, circuit.observe(|c| capture(c, false))))
    }

    pub fn validate(&self, values: &Values, outputs: bool) -> Result<()> {
        self.circuit.validate(values, outputs, |v| Some(v))
    }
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
fn storage(design: &Design, explicit_clocks: bool) -> impl Iterator<Item = (&Signal, Id)> {
    let inputs = design
        .signals
        .iter()
        .filter(move |s| matches!(s.role, Role::Input) && (explicit_clocks || s.ty != Type::Clock));
    let registers = design
        .signals
        .iter()
        .filter(|s| matches!(s.role, Role::Reg { .. } | Role::SyncLevel { .. }));
    inputs.chain(registers).zip(design.nodes.len()..)
}

impl<'a> Circuit<'a> {
    fn new(design: &'a Design, explicit_clocks: bool) -> Result<Self> {
        if let Some(instance) = design.instances.first() {
            return Err(Error::new(
                instance.at,
                "E_TARGET",
                "hierarchical simulation requires Build::simulation_design()",
            ));
        }
        let count = design.nodes.len();
        let mut locations = BTreeMap::new();
        let mut sim = Self {
            design,
            inputs: vec![],
            outputs: vec![],
            references: vec![0; count],
            bank: Bank::new(design, count + storage(design, explicit_clocks).count()),
            #[cfg(feature = "profile-replay")]
            profile: ReplayProfile::default(),
        };
        for (s, slot) in storage(design, explicit_clocks) {
            if matches!(s.role, Role::Input) {
                sim.inputs.push((s, slot));
            }
            locations.insert(s.name.as_str(), slot);
        }
        for s in &design.signals {
            match s.role {
                Role::Output { drive } => sim.outputs.push((s, drive)),
                Role::Let { bind } => {
                    locations.insert(s.name.as_str(), bind);
                }
                Role::InstanceOutput => {
                    return Err(Error::new(s.at, "E_IR", "unbound instance output"))
                }
                _ => (),
            }
        }
        for (id, node) in design.nodes.iter().enumerate() {
            check_width(node)?;
            match &node.op {
                Op::Ref(name) => {
                    let &slot = locations.get(name.as_str()).ok_or_else(|| {
                        Error::new(node.at, "E_IR", format!("unresolved reference {name}"))
                    })?;
                    if slot >= id && slot < count {
                        return Err(Error::new(node.at, "E_IR", "forward wire reference"));
                    }
                    sim.references[id] = slot;
                }
                Op::Const(value) => {
                    with_bank!(&mut sim.bank, state => state.values[id].load(value))
                }
                _ => (),
            }
        }
        Ok(sim)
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
        for (s, _) in ports {
            let v = values.get(&s.name).ok_or_else(|| {
                Error::new(s.at, "E_VECTOR", format!("missing {label} {}", s.name))
            })?;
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
                .find(|k| !ports.iter().any(|(s, _)| s.name == **k))
                .unwrap();
            return Err(Error::new(
                self.design.at,
                "E_VECTOR",
                format!("unexpected {label} {extra}"),
            ));
        }
        Ok(())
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
        #[cfg(feature = "profile-replay")]
        let start = std::time::Instant::now();
        with_bank!(&mut self.bank, state => state.settle(self.design, &self.references));
        #[cfg(feature = "profile-replay")]
        {
            self.profile.settle += start.elapsed();
            self.profile.settles += 1;
        }
    }
}

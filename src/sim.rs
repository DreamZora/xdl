//! Two-state, one-active-edge interpreter for a checked single-module graph.
//! Inputs and registers occupy slots beyond the expression array. Reference
//! nodes snapshot those slots, so all updates read the same old register bank.
use crate::ir::{Bin, Design, Id, Op, ResetMode, Role, Signal, Type};
use crate::{Error, Result};
use num_bigint::BigUint;
use num_traits::{One, Zero};
use std::collections::BTreeMap;

pub type Values = BTreeMap<String, BigUint>;

#[derive(Debug, PartialEq, Eq)]
pub struct Sample {
    pub before: Option<Values>,
    pub after: Values,
}

pub struct Interpreter<'a> {
    design: &'a Design,
    inputs: Vec<(&'a Signal, Id)>,
    outputs: Vec<(&'a Signal, Id)>,
    registers: Vec<(Id, Id, Id)>,
    // Each Ref reads a resolved input/register slot or a preceding let root.
    references: Vec<Id>,
    values: Vec<BigUint>,
    initialized: bool,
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
        let mut domains = design.domains.values();
        let domain = domains.next();
        if let Some(other) = domains.next() {
            return Err(unsupported(other.at));
        }
        if let Some(d) = domain {
            if d.mode != ResetMode::Sync {
                return Err(unsupported(d.at));
            }
        }
        let count = design.nodes.len();
        let mut locations = BTreeMap::new();
        let mut sim = Self {
            design,
            inputs: vec![],
            outputs: vec![],
            registers: vec![],
            references: vec![0; count],
            values: vec![BigUint::ZERO; count + design.signals.len()],
            initialized: false,
        };
        for (i, s) in design.signals.iter().enumerate() {
            let slot = count + i;
            let location = match s.role {
                Role::Input if s.ty == Type::Clock => {
                    if domain.is_none_or(|d| d.clock != s.name) {
                        return Err(unsupported(s.at));
                    }
                    continue;
                }
                Role::Input => {
                    sim.inputs.push((s, slot));
                    slot
                }
                Role::Output { drive } => {
                    sim.outputs.push((s, drive));
                    continue;
                }
                Role::Let { bind } => bind,
                Role::Reg { reset, next } => {
                    sim.registers.push((slot, reset, next));
                    slot
                }
                Role::SyncLevel { .. } => return Err(unsupported(s.at)),
            };
            locations.insert(s.name.as_str(), location);
        }
        for (id, node) in design.nodes.iter().enumerate() {
            // A syntactically tiny subtraction (0 -% 1) can materialize a value
            // as wide as its elaborated type. Bound per-value allocation here.
            if node.ty.width() > 1 << 20 {
                return Err(Error::new(
                    node.at,
                    "E_TARGET",
                    "interpreter values are limited to 1048576 bits",
                ));
            }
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
                Op::Const(value) => sim.values[id].clone_from(value),
                _ => (),
            }
        }
        Ok(sim)
    }

    /// Advance one active edge, or evaluate one combinational input vector.
    /// Invalid input never advances the state.
    pub fn step(&mut self, inputs: &Values) -> Result<Sample> {
        self.validate(inputs, false)?;
        for (s, id) in &self.inputs {
            self.values[*id].clone_from(&inputs[&s.name]);
        }
        let mut before = None;
        if let Some(d) = self.design.domains.values().next() {
            let reset = inputs[&d.reset].is_one() == d.active_high;
            if self.initialized {
                self.settle();
                before = Some(self.observe());
            } else if !reset {
                return Err(Error::new(
                    d.at,
                    "E_UNINITIALIZED",
                    format!(
                        "first edge requires {}={}",
                        d.reset,
                        u8::from(d.active_high)
                    ),
                ));
            }
            // Reset values are constants. Every next-state root is a snapshot
            // in the node array, never a direct alias of a mutable state slot.
            let (nodes, signals) = self.values.split_at_mut(self.design.nodes.len());
            for &(slot, initial, next) in &self.registers {
                signals[slot - nodes.len()].clone_from(&nodes[if reset { initial } else { next }]);
            }
            self.initialized = true;
        }
        self.settle();
        Ok(Sample {
            before,
            after: self.observe(),
        })
    }

    /// Validate a complete named interface, including bit ranges and extras.
    pub fn validate(&self, values: &Values, outputs: bool) -> Result<()> {
        let (ports, label) = if outputs {
            (&self.outputs, "output")
        } else {
            (&self.inputs, "input")
        };
        for (s, _) in ports {
            let v = values.get(&s.name).ok_or_else(|| {
                Error::new(s.at, "E_VECTOR", format!("missing {label} {}", s.name))
            })?;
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

    fn observe(&self) -> Values {
        self.outputs
            .iter()
            .map(|(s, id)| (s.name.clone(), self.values[*id].clone()))
            .collect()
    }

    fn settle(&mut self) {
        let nodes = &self.design.nodes;
        for (id, node) in nodes.iter().enumerate() {
            let v = &self.values;
            let width = node.ty.width();
            let result = match node.op {
                Op::Const(_) => continue,
                Op::Ref(_) => v[self.references[id]].clone(),
                Op::Not(a) => BigUint::from(v[a].is_zero()),
                Op::Mux(c, a, b) => v[if v[c].is_zero() { b } else { a }].clone(),
                Op::Slice { value, low } => {
                    let shifted = &v[value] >> low;
                    if shifted.bits() <= width as u64 {
                        shifted
                    } else {
                        shifted & ((BigUint::one() << width) - 1u32)
                    }
                }
                Op::Binary(kind, left, right) => {
                    let (a, b) = (&v[left], &v[right]);
                    match kind {
                        Bin::AddWrap => {
                            let mut sum = a + b;
                            if sum.bits() > width as u64 {
                                sum.set_bit(width as u64, false);
                            }
                            sum
                        }
                        Bin::SubWrap if a < b => (BigUint::one() << width) - (b - a),
                        Bin::SubWrap => a - b,
                        Bin::AddWide => a + b,
                        Bin::And => a & b,
                        Bin::Or => a | b,
                        Bin::Xor => a ^ b,
                        Bin::Eq => (a == b).into(),
                        Bin::Ne => (a != b).into(),
                        Bin::Lt => (a < b).into(),
                        Bin::Le => (a <= b).into(),
                        Bin::Gt => (a > b).into(),
                        Bin::Ge => (a >= b).into(),
                        Bin::Cat => (a << nodes[right].ty.width()) | b,
                    }
                }
            };
            self.values[id] = result;
        }
    }
}

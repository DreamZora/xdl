//! One checked hardware definition within a project. IDs are local to this graph.
//! Register references denote old values, never their next-state expressions.
use crate::Span;
use num_bigint::BigUint;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Type {
    Clock,
    Reset,
    Bit,
    Uint(usize),
}

impl Type {
    pub fn width(self) -> usize {
        match self {
            Self::Uint(w) => w,
            _ => 1,
        }
    }
}

#[derive(Debug, Clone)]
pub struct Design {
    pub source: String,
    pub module: String,
    pub at: Span,
    pub parameters: BTreeMap<String, BigUint>,
    pub latch: Option<Latch>,
    pub domains: BTreeMap<String, Domain>,
    pub signals: Vec<Signal>,
    pub nodes: Vec<Node>,
    pub instances: Vec<Instance>,
}

/// A call site belongs to its caller. Node IDs refer to the caller's graph.
/// Multiple sites can point to one definition, never to the same state bank.
#[derive(Debug, Clone)]
pub struct Instance {
    pub name: String,
    pub at: Span,
    pub definition: String,
    pub domain: Option<String>,
    pub controls: BTreeMap<String, String>,
    pub inputs: BTreeMap<String, Id>,
    pub outputs: BTreeMap<String, String>,
    /// Insert the child after its inputs and before any consumer in execution order.
    pub node_start: usize,
}

#[derive(Debug, Clone)]
pub struct Domain {
    pub at: Span,
    pub clock: String,
    pub edge: Edge,
    pub reset: Option<String>,
    pub active_high: bool,
    pub mode: ResetMode,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Edge {
    Rising,
    Falling,
    Both,
}

#[derive(Debug, Clone)]
pub struct Latch {
    pub gate: String,
    pub high: bool,
    pub at: Span,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ResetMode {
    Sync,
    Async,
    AsyncSync,
}

pub type Id = usize;
#[derive(Debug, Clone)]
pub struct Signal {
    pub name: String,
    pub at: Span,
    pub ty: Type,
    pub domain: Option<String>,
    pub role: Role,
}
#[derive(Debug, Clone)]
pub enum Role {
    InstanceOutput,
    Input,
    Output { drive: Id },
    Let { bind: Id },
    Reg { reset: Option<Id>, next: Id },
    SyncLevel { source: String, source_at: Span },
}

#[derive(Debug, Clone)]
pub struct Node {
    pub at: Span,
    pub ty: Type,
    pub op: Op,
}

#[derive(Debug, Clone)]
pub enum Op {
    Ref(String),
    Const(BigUint),
    Mux(Id, Id, Id),
    Not(Id),
    Binary(Bin, Id, Id),
    Slice { value: Id, low: usize },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Bin {
    AddWrap,
    SubWrap,
    AddWide,
    And,
    Or,
    Xor,
    Eq,
    Ne,
    Lt,
    Le,
    Gt,
    Ge,
    Cat,
}

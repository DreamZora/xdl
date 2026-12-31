//! One checked hardware definition within a project. IDs are local to this graph.
//! Register references denote old values, never their next-state expressions.
use crate::Span;
use num_bigint::BigUint;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Type {
    Clock,
    Reset,
    Bit,
    Uint(usize),
    Sint(usize),
}

impl Type {
    pub fn width(self) -> usize {
        match self {
            Self::Uint(w) | Self::Sint(w) => w,
            _ => 1,
        }
    }
}

/// A grouped port is visible in Xumi by path and in emitted hardware by pin.
#[cfg(feature = "interfaces")]
#[derive(Debug, Clone)]
pub struct InterfacePin {
    pub path: String,
    pub role: &'static str,
    pub kind: String,
    pub field_at: Span,
    pub type_at: Span,
}

#[derive(Debug, Clone)]
pub struct Design {
    #[cfg(feature = "named-data")]
    pub layouts: BTreeMap<String, SharedLayout>,
    #[cfg(feature = "interfaces")]
    pub interface_pins: BTreeMap<String, InterfacePin>,
    pub source: String,
    pub module: String,
    pub at: Span,
    pub parameters: BTreeMap<String, BigUint>,
    pub bool_parameters: BTreeMap<String, bool>,
    pub latch: Option<Latch>,
    pub domains: BTreeMap<String, Domain>,
    pub signals: Vec<Signal>,
    pub nodes: Vec<Node>,
    pub instances: Vec<Instance>,
    pub memories: Vec<Memory>,
}

impl Design {
    /// Source spelling of an input or output. Internal aliases and output
    /// names are never looked up by guessing where to split an underscore.
    pub(crate) fn port_path<'a>(&'a self, pin: &'a str) -> &'a str {
        #[cfg(feature = "interfaces")]
        if let Some(item) = self.interface_pins.get(pin) {
            return &item.path;
        }
        pin
    }
}

/// The declaration owns the write port. A disjoint read has its own edge.
/// A channel may drive a combinational read from its receiving domain.
/// A missing write port denotes a ROM.
/// Words are stored in address order. No image means uninitialized RAM.
#[derive(Debug, Clone)]
pub struct Memory {
    /// All port and size spans refer to the declaring file, even after inlining.
    pub source: std::sync::Arc<str>,
    pub name: String,
    pub at: Span,
    pub domain: String,
    pub width: usize,
    pub width_at: Span,
    pub depth_at: Span,
    pub depth: usize,
    pub init_at: Option<Span>,
    pub image: Option<String>,
    pub initial: Option<std::sync::Arc<[BigUint]>>,
    pub read: ReadPort,
    pub write: Option<WritePort>,
}

impl Memory {
    pub(crate) fn remap_ports(&mut self, ids: &[Id]) {
        self.read.address = ids[self.read.address];
        self.read.enable = self.read.enable.map(|id| ids[id]);
        if let Some(write) = &mut self.write {
            write.address = ids[write.address];
            write.data = ids[write.data];
            write.enable = ids[write.enable];
            write.mask = write.mask.map(|id| ids[id]);
        }
    }

    /// A combinational ROM has no update edge and needs no reset chain.
    pub(crate) fn clocked(&self) -> bool {
        self.write.is_some() || self.read.mode != ReadMode::Now
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReadMode {
    Old,
    New,
    Now,
    /// Simultaneous active accesses to the same word are forbidden.
    Disjoint,
}

#[derive(Debug, Clone)]
pub struct ReadPort {
    pub domain: String,
    pub name: String,
    pub at: Span,
    pub mode: ReadMode,
    pub address: Id,
    pub enable: Option<Id>,
}

#[derive(Debug, Clone)]
pub struct WritePort {
    pub at: Span,
    pub address: Id,
    pub data: Id,
    pub enable: Id,
    pub mask: Option<Id>,
}

/// A call site belongs to its caller. Node IDs refer to the caller's graph.
/// Multiple sites can point to one definition, never to the same state bank.
#[derive(Debug, Clone)]
pub struct Instance {
    pub name: String,
    pub at: Span,
    pub definition: String,
    pub domain: Option<String>,
    /// Child domain name to enclosing domain name, independent of declaration order.
    pub domains: BTreeMap<String, String>,
    pub controls: BTreeMap<String, String>,
    pub inputs: BTreeMap<String, Id>,
    pub outputs: BTreeMap<String, String>,
    /// End of this call's actual arguments in the caller's expression array.
    /// A consumer can precede this offset when it reads a later instance.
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
    Memory {
        index: usize,
    },
    /// High after the domain's two local reset-release edges.
    Released,
    InstanceOutput,
    Input,
    Output {
        drive: Id,
    },
    Let {
        bind: Id,
    },
    Reg {
        reset: Option<Id>,
        next: Id,
    },
    SyncLevel {
        source: String,
        source_at: Span,
    },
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
    /// Full A+B bits. Operands may have independent nonzero widths.
    UMul,
    /// Treat both inputs as two's complement. Return an unsigned bit pattern.
    SMul,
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

impl Role {
    pub(crate) fn remap(&mut self, ids: &[Id]) {
        match self {
            Role::Let { bind } => *bind = ids[*bind],
            Role::Output { drive } => *drive = ids[*drive],
            Role::Reg { reset, next } => {
                *reset = reset.map(|id| ids[id]);
                *next = ids[*next];
            }
            _ => (),
        }
    }
}

impl Op {
    pub(crate) fn remap(&mut self, ids: &[Id]) {
        match self {
            Op::Not(a) | Op::Slice { value: a, .. } => *a = ids[*a],
            Op::Binary(_, a, b) => {
                *a = ids[*a];
                *b = ids[*b];
            }
            Op::Mux(c, a, b) => {
                *c = ids[*c];
                *a = ids[*a];
                *b = ids[*b];
            }
            Op::Ref(_) | Op::Const(_) => (),
        }
    }

    pub(crate) fn operands(&self) -> impl Iterator<Item = Id> {
        let ids = match *self {
            Self::Ref(_) | Self::Const(_) => [None, None, None],
            Self::Not(a) | Self::Slice { value: a, .. } => [Some(a), None, None],
            Self::Binary(_, a, b) => [Some(a), Some(b), None],
            Self::Mux(a, b, c) => [Some(a), Some(b), Some(c)],
        };
        ids.into_iter().flatten()
    }
}

/// Iterative postorder for either local pin dependencies or expanded
/// expressions. Return the closed path on the first back edge.
pub(crate) fn dependency_order(
    n: usize,
    mut push: impl FnMut(Id, &mut Vec<Id>),
) -> std::result::Result<Vec<Id>, Vec<Id>> {
    let mut order = Vec::with_capacity(n);
    let mut active = Vec::new();
    let mut state = vec![0u8; n];
    let mut stack = vec![];
    for start in 0..n {
        stack.push(start);
        while let Some(id) = stack.pop() {
            // n is a sentinel for the end of the innermost DFS frame.
            if id == n {
                let done = active.pop().unwrap();
                state[done] = 2;
                order.push(done);
                continue;
            }
            match state[id] {
                2 => continue,
                1 => {
                    let first = active.iter().position(|&v| v == id).unwrap();
                    active.push(id);
                    return Err(active[first..].to_vec());
                }
                _ => {}
            }
            state[id] = 1;
            active.push(id);
            stack.push(n);
            push(id, &mut stack);
        }
    }
    Ok(order)
}
/// Logical identity survives specialization. Hardware operations and storage
/// see the scalar type or the packed unsigned width of a composite.
#[cfg(feature = "named-data")]
pub type SharedLayout = std::sync::Arc<Layout>;

#[cfg(feature = "named-data")]
#[derive(Debug, PartialEq, Eq, Hash)]
pub struct Layout {
    pub name: String,
    pub width: usize,
    pub body: LayoutBody,
    pub(crate) depth: usize,
    pub(crate) size: usize,
}

#[cfg(feature = "named-data")]
#[derive(Debug, PartialEq, Eq, Hash)]
pub enum LayoutBody {
    /// Row-major, last axis varies fastest, zero coordinates at the LSB.
    Array {
        shape: Vec<usize>,
        element: Type,
        /// Named element identity, stored once regardless of element count.
        nested: Option<SharedLayout>,
    },
    Enum(Vec<String>),
    Struct(Vec<Field>),
    /// A scalar word can act as a whole, opaque payload during elaboration.
    Word(Type),
    /// Local-only identity. Replaced by the actual layout at module boundaries.
    Parameter(SharedLayout),
}

#[cfg(feature = "named-data")]
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Field {
    pub name: String,
    pub ty: Type,
    pub low: usize,
    pub nested: Option<SharedLayout>,
}

#[cfg(feature = "named-data")]
impl Layout {
    pub(crate) fn carrier(&self) -> Type {
        match &self.body {
            LayoutBody::Word(ty) => *ty,
            LayoutBody::Parameter(actual) => actual.carrier(),
            _ => Type::Uint(self.width),
        }
    }
}

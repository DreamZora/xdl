//! Parse one module without evaluating constants, signal widths or clock domains.

use crate::{ir::ResetMode, Span};

mod lexer;
mod parser;
pub use parser::{module_name, parse, parse_timing};

#[derive(Debug, Clone)]
pub struct Name {
    pub text: String,
    pub at: Span,
}

#[derive(Debug)]
pub struct Expr {
    /// Location of the literal, identifier, operator, function name or '?'.
    pub at: Span,
    pub kind: ExprKind,
}

#[derive(Debug)]
pub enum ExprKind {
    Number(String), // decimal, separators removed
    Ref(String),
    Call(String, Vec<Expr>),
    Not(Box<Expr>),
    Binary(String, Box<Expr>, Box<Expr>),
    Mux(Box<Expr>, Box<Expr>, Box<Expr>),
}

#[derive(Debug)]
pub enum Type {
    Bit,
    Uint(Expr),
    Clock,
    Reset,
}

#[derive(Debug)]
pub struct Port {
    pub name: Name,
    pub input: bool,
    pub ty: Type,
    pub domain: Option<Name>,
}

#[derive(Debug)]
pub struct Reg {
    pub name: Name,
    pub ty: Type,
    pub init: Option<Expr>,
}

#[derive(Debug)]
pub struct Reset {
    pub signal: Name,
    pub active_high: bool,
    pub mode: ResetMode,
}

#[derive(Debug)]
pub struct Latch {
    pub gate: Name,
    pub high: bool,
    pub at: Span,
}

#[derive(Debug)]
pub struct Domain {
    pub name: Name,
    pub edge: Name, // rising, falling, both
    pub clock: Name,
    pub reset: Option<Reset>,
}

#[derive(Debug)]
pub struct Instance {
    pub name: Name,
    pub module: Name,
    pub params: Vec<(Name, Expr)>,
    pub inputs: Vec<(Name, Expr)>,
}

/// Preserve source order so a later binding can read an earlier instance output.
#[derive(Debug)]
pub enum Binding {
    Let(Name, Expr),
    Instance(Instance),
}

#[derive(Debug)]
pub struct Block {
    pub domain: Option<Name>,
    pub regs: Vec<Reg>,
    pub levels: Vec<(Name, Name)>,
    pub bindings: Vec<Binding>,
    pub next: Vec<(Name, Expr)>,
    pub drives: Vec<(Name, Expr)>,
    pub end: Span,
}

/// A decimal literal with an explicit unit. Exact conversion happens at binding.
#[derive(Debug)]
pub struct Quantity {
    pub at: Span,
    pub value: String,
    pub unit: String,
}

#[derive(Debug)]
pub enum ClockSpec {
    Period {
        value: Quantity,
        waveform: Option<(Quantity, Quantity)>,
    },
    Frequency(Quantity),
    Hertz(Name),
}

#[derive(Debug)]
pub enum Timing {
    Clock {
        at: Span,
        port: Name,
        spec: ClockSpec,
        attribute: bool,
    },
    Require {
        at: Span,
        hz: Name,
        port: Name,
    },
}

#[derive(Debug)]
pub struct Module {
    pub name: Name,
    pub params: Vec<(Name, Expr)>,
    pub ports: Vec<Port>,
    /// One comparison per clause. The outer expression points to `where`.
    pub constraints: Vec<Expr>,
    pub constants: Vec<(Name, Expr)>,
    pub timing: Vec<Timing>,
    /// In the shorthand form, a single domain named "default" is synthesized.
    pub named: bool,
    pub domains: Vec<Domain>,
    pub latch: Option<Latch>,
    pub blocks: Vec<Block>,
    pub end: Span,
}

#[cfg(test)]
mod tests;

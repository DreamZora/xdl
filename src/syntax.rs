//! Index declarations and parse modules without evaluating constants, widths or clocks.

use crate::{ir::ResetMode, Span};

mod lexer;
mod parser;
pub use lexer::{lex, Token};
pub(crate) use parser::parse_standalone;
pub use parser::{header, module_name, parse, parse_timing};

#[cfg(all(feature = "pure-functions", feature = "named-data"))]
pub(crate) const INFERRED_RESULT: &str = "$auto";
// Only a const initializer can create these internal tags, never a source call.
pub(crate) const LIST_LITERAL: &str = "$list";
pub(crate) const TABLE_LITERAL: &str = "$table";
pub(crate) const ROW_LITERAL: &str = "$row";
pub(crate) const LIST_LIMIT: usize = 65_536;

pub(crate) fn inversion_hint() -> &'static str {
    if cfg!(feature = "word-ops") {
        "; ! negates a bit. Invert with word ^ mask (all ones); see xumi explain invert"
    } else {
        "; ! negates a bit. Invert with word ^ mask (all ones)"
    }
}

pub(crate) fn list_transform(name: &str) -> bool {
    matches!(name, "$gather" | "$map" | "$range" | "$concat" | "$filter")
}

pub(crate) fn list_builtin(name: &str) -> bool {
    matches!(name, "$len" | "$at" | "$sum" | "$offset" | "$index")
}

pub(crate) fn constant_builtin(name: &str) -> bool {
    list_builtin(name) || matches!(name, "$uint_bits" | "$bits" | "$floor_div" | "$ceil_div")
}

#[derive(Debug, Clone)]
pub struct Name {
    pub text: String,
    pub at: Span,
}

/// A module index stops at the declaration name. Library files contain only members.
#[derive(Debug, Clone)]
pub enum Header {
    Module { name: Name, imports: Vec<Import> },
    Library { name: Name, members: Vec<Member> },
}

#[derive(Debug, Clone)]
pub struct Import {
    /// Local name used to qualify instances.
    pub name: Name,
    /// Full logical key or unquoted path. A path span includes its quotes.
    pub path: Name,
    pub logical: bool,
}

#[derive(Debug, Clone)]
pub struct Member {
    pub name: Name,
    pub path: Name,
    pub public: bool,
}

#[derive(Debug, Clone)]
pub struct Expr {
    /// Location of the literal, identifier, operator, function name or '?'.
    pub at: Span,
    pub kind: ExprKind,
}

#[derive(Debug, Clone)]
pub enum ExprKind {
    Number(String), // decimal, separators removed
    Ref(String),
    Call(String, Vec<Expr>),
    #[cfg(all(feature = "pure-functions", feature = "named-data"))]
    GenericCall(Box<FunctionCall>),
    PackedWidth(Box<Type>),
    /// Scalar type supplied in a module instance's explicit parameter list.
    #[cfg(feature = "named-data")]
    WordArgument(Box<Type>),
    Not(Box<Expr>),
    Binary(String, Box<Expr>, Box<Expr>),
    Mux(Box<Expr>, Box<Expr>, Box<Expr>),
}

// Keep the existing compact representation for ordinary calls and all other
// expressions. Only an explicit type argument list needs the extra storage.
#[cfg(all(feature = "pure-functions", feature = "named-data"))]
#[derive(Debug, Clone)]
pub struct FunctionCall {
    pub name: String,
    pub types: Vec<(Name, Type)>,
    pub args: Vec<Expr>,
}

#[derive(Debug, Clone)]
pub enum Type {
    #[cfg(feature = "named-data")]
    Named(Name),
    Bit,
    Uint(Expr),
    Sint(Expr),
    Clock,
    Reset,
}

#[derive(Debug, Clone)]
pub struct Port {
    pub name: Name,
    pub input: bool,
    pub ty: Type,
    pub domain: Option<Name>,
}

#[derive(Debug, Clone)]
pub struct Reg {
    pub name: Name,
    pub ty: Type,
    pub init: Option<Expr>,
}

#[derive(Debug, Clone)]
pub struct Reset {
    pub signal: Name,
    pub active_high: bool,
    pub mode: ResetMode,
}

#[derive(Debug, Clone)]
pub struct Latch {
    pub gate: Name,
    pub high: bool,
    pub at: Span,
}

#[derive(Debug, Clone)]
pub struct Domain {
    pub name: Name,
    pub edge: Name, // rising, falling, both
    pub clock: Name,
    pub reset: Option<Reset>,
}

#[derive(Debug, Clone)]
pub struct Instance {
    pub name: Name,
    pub module: Name,
    pub params: Vec<(Name, Expr)>,
    pub inputs: Vec<(Name, Expr)>,
}

#[derive(Debug, Clone)]
pub struct Memory {
    pub name: Name,
    pub read_only: bool,
    pub ty: Type,
    pub depth: Expr,
    pub image: Option<Name>,
}

#[derive(Debug, Clone)]
pub struct ReadPort {
    pub name: Name,
    pub memory: Name,
    pub at: Span,
    pub mode: crate::ir::ReadMode,
    pub address: Expr,
    pub enable: Option<Expr>,
}

#[derive(Debug, Clone)]
pub struct WritePort {
    pub memory: Name,
    pub address: Expr,
    pub data: Expr,
    pub enable: Expr,
    pub mask: Option<Expr>,
}

/// A local interface or a direct child's interface, before static indexing.
#[cfg(feature = "interfaces")]
#[derive(Debug, Clone)]
pub struct InterfaceEnd {
    pub instance: Option<Name>,
    #[cfg(feature = "static-generate")]
    pub indices: Vec<Expr>,
    pub port: Name,
}

/// Preserve source order so a later binding can read an earlier instance output.
#[derive(Debug, Clone)]
pub enum Binding {
    Let(Name, Expr),
    #[cfg(feature = "local-types")]
    TypedLet(Name, Type, Expr),
    Instance(Instance),
    #[cfg(feature = "interfaces")]
    Connect(Box<(InterfaceEnd, InterfaceEnd)>),
    Read(ReadPort),
    /// A local group following a run of next/drive equations. The counts
    /// are exclusive ends in Block.next and Block.drives. Static expansion
    /// may change the number of bindings but never these two ranges.
    Equations {
        next: usize,
        drives: usize,
    },
    #[cfg(feature = "static-generate")]
    Generate(Box<Generate>),
}

/// A static control structure, resolved for each parameter specialization.
/// Indexed declarations remain distinct from plain source identifiers.
#[cfg(feature = "static-generate")]
#[derive(Debug, Clone)]
pub enum Generate {
    For(Name, Expr, Vec<Binding>),
    If(Expr, Vec<Binding>, Vec<Binding>),
    Indexed(Vec<Expr>, Binding),
}

#[cfg(feature = "static-generate")]
pub(crate) const INDEXED: &str = "$indexed";

/// A coordinate read after a field path, distinct from an indexed instance.
#[cfg(all(feature = "named-data", feature = "static-generate"))]
pub(crate) const ARRAY_READ: &str = "$array_read";

#[derive(Debug, Clone)]
pub enum Protocol {
    EventBridge,
    AsyncFifo { width: Expr, depth: Expr },
}

#[derive(Debug, Clone)]
pub struct Channel {
    pub name: Name,
    pub protocol: Protocol,
    pub source: Name,
    pub destination: Name,
}

#[derive(Debug, Clone)]
pub struct Endpoint {
    pub channel: Name,
    pub sending: bool,
    pub enable: Expr,
    pub payload: Option<Expr>,
}

#[derive(Debug, Clone)]
pub struct Block {
    pub domain: Option<Name>,
    pub regs: Vec<Reg>,
    pub levels: Vec<(Name, Name)>,
    pub memories: Vec<Memory>,
    pub bindings: Vec<Binding>,
    pub writes: Vec<WritePort>,
    pub endpoints: Vec<Endpoint>,
    pub next: Vec<(Name, Expr)>,
    pub drives: Vec<(Name, Expr)>,
    pub end: Span,
}

/// A decimal literal with an explicit unit. Exact conversion happens at binding.
#[derive(Debug, Clone)]
pub struct Quantity {
    pub at: Span,
    pub value: String,
    pub unit: String,
}

#[derive(Debug, Clone)]
pub enum ClockSpec {
    Period {
        value: Quantity,
        waveform: Option<(Quantity, Quantity)>,
    },
    Frequency(Quantity),
    Hertz(Name),
}

#[derive(Debug, Clone)]
pub struct IoSpec {
    pub reset: bool,
    pub at: Span,
    pub input: bool,
    pub port: Name,
    pub clock: Name,
    pub rising: bool,
    pub delay: IoDelay,
}

// Timing::Io already boxes the entire declaration. Keep its quantities
// together so the detailed form also needs only one allocation for the AST node.
#[derive(Debug, Clone)]
#[allow(clippy::large_enum_variant)]
pub enum IoDelay {
    Direct {
        min: Quantity,
        max: Quantity,
    },
    Output {
        trace_min: Quantity,
        trace_max: Quantity,
        setup: Quantity,
        hold: Quantity,
        skew_min: Quantity,
        skew_max: Quantity,
    },
}

#[derive(Debug, Clone)]
pub enum Timing {
    Io(Box<IoSpec>),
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

#[cfg(feature = "named-data")]
#[derive(Debug, Clone)]
pub struct DataDecl {
    pub name: Name,
    /// Enum labels have no payload. Struct fields have a fixed data type.
    pub fields: Vec<(Name, Option<Type>)>,
    /// Arrays have an element type and extents rather than individual fields.
    pub array: Option<ArrayDecl>,
}

#[cfg(feature = "named-data")]
#[derive(Debug, Clone)]
pub struct ArrayDecl {
    pub shape: Vec<Expr>,
    pub element: Type,
}
#[cfg(feature = "pure-functions")]
#[derive(Debug, Clone)]
pub struct Function {
    pub name: Name,
    #[cfg(feature = "named-data")]
    pub parameters: Vec<(Name, Option<Name>)>,
    pub inputs: Vec<(Name, Type)>,
    pub output: Type,
    pub locals: Vec<(Name, Option<Type>, Expr)>,
    pub result: Expr,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum ConstType {
    Nat,
    Pos,
    Bool,
}

#[derive(Debug, Clone)]
pub struct ConstFunction {
    pub name: Name,
    pub inputs: Vec<(Name, ConstType)>,
    pub output: ConstType,
    pub locals: Vec<(Name, Expr)>,
    pub result: Expr,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Phase {
    Before,
    After,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum PropertyKind {
    Assert,
    Assume,
    Cover,
}

#[derive(Debug, Clone)]
pub struct Property {
    pub name: Name,
    pub kind: PropertyKind,
    pub predicate: Expr,
    pub when: Option<Expr>,
    pub within: Option<Expr>,
}

#[derive(Debug, Clone)]
pub struct Verification {
    pub edge: Name,
    pub clock: Name,
    pub phase: Phase,
    pub reset: Option<(bool, Name)>,
    pub enable: Option<Expr>,
    pub cancel: Option<Expr>,
    pub require: Option<Expr>,
    pub rules: Vec<Property>,
}

#[derive(Debug, Clone)]
pub struct Module {
    /// First explicit payload, retained for single-parameter API consumers.
    #[cfg(feature = "named-data")]
    pub type_param: Option<Name>,
    #[cfg(feature = "named-data")]
    pub additional_type_params: Vec<Name>,
    /// Optional kind test for an explicit payload, indexed by formal name.
    #[cfg(feature = "named-data")]
    pub type_constraints: std::collections::BTreeMap<String, Name>,
    #[cfg(feature = "named-data")]
    pub data: Vec<DataDecl>,
    pub name: Name,
    pub params: Vec<(Name, Expr)>,
    /// Parameter kinds in the same declaration order as params.
    pub param_kinds: Vec<ConstType>,
    /// Private, non-overridable constants following the public parameters.
    pub derived: Vec<(Name, Expr)>,
    pub ports: Vec<Port>,
    #[cfg(feature = "interfaces")]
    pub interface_pins: std::collections::BTreeMap<String, crate::ir::InterfacePin>,
    #[cfg(feature = "interfaces")]
    pub unused_interface_types: Vec<Type>,
    /// One comparison per clause. The outer expression points to `where`.
    pub constraints: Vec<Expr>,
    /// Alternative verified configurations. Each group is a nonempty conjunction
    /// of parameter-to-literal comparisons, separate from mandatory constraints.
    pub verified: Vec<Vec<Expr>>,
    pub constants: Vec<(Name, Expr)>,
    pub const_functions: Vec<ConstFunction>,
    #[cfg(feature = "pure-functions")]
    pub functions: Vec<Function>,
    pub timing: Vec<Timing>,
    /// In the shorthand form, a single domain named "default" is synthesized.
    pub named: bool,
    pub domains: Vec<Domain>,
    pub channels: Vec<Channel>,
    pub latch: Option<Latch>,
    pub blocks: Vec<Block>,
    pub verification: Vec<Verification>,
    pub end: Span,
}

#[cfg(feature = "named-data")]
impl Module {
    pub fn type_parameters(&self) -> impl Iterator<Item = &Name> {
        self.type_param.iter().chain(&self.additional_type_params)
    }
}

#[cfg(test)]
mod tests;

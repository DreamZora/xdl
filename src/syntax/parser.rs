mod channels;
#[cfg(feature = "named-data")]
mod data;
mod functions;
#[cfg(feature = "static-generate")]
mod generate;
mod header;
#[cfg(feature = "interfaces")]
mod interfaces;
mod memory;
mod timing;
mod verification;
pub use header::{header, module_name};
pub use timing::parse_timing;

use super::lexer::{lex, Token};
use super::{
    Binding, Block, Domain, Expr, ExprKind, Instance, Latch, Module, Name, Port, Reg, Reset,
    ResetMode, Timing, Type,
};
use crate::{Error, Result, Span};

pub fn parse(source: &str) -> Result<Module> {
    let tokens = lex(source)?;
    Parser::new(&tokens).module()
}

impl Module {
    // Editor fragments need the same nominal type lookup as an entire module.
    fn fragment_len(&self, source: &str, data_type: bool) -> Result<usize> {
        let tokens = lex(source)?;
        let mut parser = Parser::new(&tokens);
        #[cfg(feature = "named-data")]
        parser.type_params.extend(
            self.type_parameters()
                .chain(self.data.iter().map(|d| &d.name))
                .map(|name| name.text.as_str()),
        );
        if data_type {
            parser.ty(false)?;
        } else {
            parser.expr()?;
        }
        let last = tokens[tokens.len() - parser.tokens.len() - 1].text;
        Ok(last.as_ptr() as usize - source.as_ptr() as usize + last.len())
    }

    /// Byte length through the final token of the first expression. This
    /// excludes comments and whitespace following an assignment, even when
    /// the next statement is on the same line.
    pub fn expression_len(&self, source: &str) -> Result<usize> {
        self.fragment_len(source, false)
    }

    /// Byte length through a data port type, excluding its domain annotation.
    pub fn data_type_len(&self, source: &str) -> Result<usize> {
        self.fragment_len(source, true)
    }
}

// A single-source compile cannot validate even an unused dependency.
pub(crate) fn parse_standalone(source: &str) -> Result<Module> {
    let tokens = lex(source)?;
    let parser = Parser::new(&tokens);
    if parser.here().text == "import" {
        return Err(Error::new(
            parser.here().at,
            "E_IMPORT",
            "imports require a complete source snapshot with Project::build",
        ));
    }
    parser.module()
}

struct Parser<'a> {
    // The last token is an end marker and is never consumed.
    tokens: &'a [Token<'a>],
    // Retain the start of the input for rename suggestions on the error path.
    all: &'a [Token<'a>],
    // A type occurrence, never an identifier or indexed signal named sint.
    signed_words: bool,
    // Header ports can refer to types declared later in the module. Only
    // build the lookahead index if a non-builtin type is actually parsed.
    #[cfg(feature = "named-data")]
    type_params: std::collections::BTreeSet<&'a str>,
    #[cfg(feature = "named-data")]
    type_names: std::cell::OnceCell<std::collections::BTreeSet<&'a str>>,
    // Keep the parsed declarations available for error hints, then move
    // them into Module. No second symbol table or speculative parsing.
    #[cfg(feature = "named-data")]
    data: Vec<super::DataDecl>,
    const_functions: Vec<super::ConstFunction>,
    #[cfg(feature = "static-generate")]
    bool_params: std::collections::BTreeSet<&'a str>,
    #[cfg(feature = "pure-functions")]
    functions: Vec<super::Function>,
    #[cfg(all(feature = "named-data", feature = "pure-functions"))]
    projected_call: Option<(&'a str, usize)>,
}

impl<'a> Parser<'a> {
    fn new(tokens: &'a [Token<'a>]) -> Self {
        Self {
            tokens,
            all: tokens,
            signed_words: false,
            #[cfg(feature = "named-data")]
            type_params: Default::default(),
            #[cfg(feature = "named-data")]
            type_names: Default::default(),
            #[cfg(feature = "named-data")]
            data: Vec::new(),
            const_functions: Vec::new(),
            #[cfg(feature = "static-generate")]
            bool_params: Default::default(),
            #[cfg(feature = "pure-functions")]
            functions: Vec::new(),
            #[cfg(all(feature = "named-data", feature = "pure-functions"))]
            projected_call: None,
        }
    }

    fn here(&self) -> Token<'a> {
        self.tokens[0]
    }

    fn take(&mut self) -> Token<'a> {
        let token = self.here();
        self.tokens = &self.tokens[1..];
        token
    }

    fn eat(&mut self, text: &str) -> bool {
        if self.here().text == text {
            self.take();
            true
        } else {
            false
        }
    }

    fn expected(&self, code: &'static str, expected: &str) -> Error {
        let token = self.here();
        let actual = if token.text.is_empty() {
            "end of file"
        } else {
            token.text
        };
        let error = Error::new(token.at, code, format!("expected {expected}, got {actual}"));
        #[cfg(all(feature = "named-data", feature = "pure-functions"))]
        if code == "E_SYNTAX" && token.text == "." {
            return self.record_field_hint(error);
        }
        error
    }

    fn need(&mut self, text: &str) -> Result<()> {
        if self.eat(text) {
            Ok(())
        } else {
            Err(self.expected("E_SYNTAX", text))
        }
    }

    fn name(&mut self) -> Result<Name> {
        if self.here().reserved() {
            let mut e = self.expected("E_NAME", "an identifier");
            e.message
                .push_str(" (reserved word). See 'xumi explain E_NAME'");
            return Err(e);
        }
        if !self.here().identifier() {
            return Err(self.expected("E_NAME", "an identifier"));
        }
        Ok(self.take().name())
    }

    fn binding_name(&mut self, public_port: bool) -> Result<Name> {
        self.name().map_err(|mut error| {
            let word = self.here();
            if word.reserved() {
                // Include later declarations and references to avoid capturing a
                // currently unresolved name. A suggestion never rewrites uses.
                let base = format!("{}_data", word.text);
                let used: std::collections::HashSet<_> = self
                    .all
                    .iter()
                    .map(|t| t.text)
                    .filter(|s| s.starts_with(&base))
                    .collect();
                let mut name = base.clone();
                let mut n = 0usize;
                while used.contains(name.as_str()) {
                    n += 1;
                    name = format!("{base}_{n}");
                }
                error.message.push_str(&format!(". Try '{name}'"));
                if public_port {
                    error.message.push_str(" and check callers of this port");
                }
            }
            error
        })
    }

    fn module(mut self) -> Result<Module> {
        let (name, _) = self.module_header()?;
        let mut params = vec![];
        let mut param_kinds = vec![];
        let mut derived = vec![];
        #[cfg(feature = "named-data")]
        let mut payloads = vec![];
        #[cfg(feature = "named-data")]
        let mut type_constraints = std::collections::BTreeMap::new();
        if self.eat("[") {
            loop {
                let is_const = self.eat("const");
                if !is_const && !derived.is_empty() {
                    return Err(self.expected("E_SYNTAX", "const after a derived constant"));
                }
                #[cfg(any(feature = "named-data", feature = "static-generate"))]
                let token = self.here();
                let param = self.name()?;
                if is_const {
                    self.need("=")?;
                    derived.push((param, self.const_initializer()?));
                } else {
                    self.need(":")?;
                    #[cfg(feature = "named-data")]
                    if self.eat("type") {
                        if let Some(kind) = self.type_parameter(token, &param)? {
                            type_constraints.insert(param.text.clone(), kind);
                        }
                        payloads.push(param);
                        if self.eat(",") {
                            continue;
                        }
                        break;
                    }
                    let kind = self.const_type()?;
                    #[cfg(feature = "static-generate")]
                    if kind == super::ConstType::Bool {
                        self.bool_params.insert(token.text);
                    }
                    param_kinds.push(kind);
                    self.need("=")?;
                    params.push((param, self.expr()?));
                }
                if !self.eat(",") {
                    break;
                }
            }
            self.need("]")?;
        }
        self.need("(")?;
        let mut timing = vec![];
        #[cfg(feature = "interfaces")]
        let ports = self.port_list(&mut timing)?;
        #[cfg(not(feature = "interfaces"))]
        let ports = {
            let mut ports = vec![self.port(&mut timing)?];
            while self.eat(",") {
                ports.push(self.port(&mut timing)?);
            }
            ports
        };
        self.need(")")?;
        let mut constraints = vec![];
        while self.here().text == "where" {
            constraints.push(self.constraint()?);
        }
        let mut verified = vec![];
        while self.at_verified() {
            verified.push(self.verified_group()?);
        }
        self.need("{")?;
        let constants = self.constants()?;
        #[cfg(feature = "named-data")]
        self.data_types()?;
        #[cfg(feature = "interfaces")]
        let interfaces::Expansion {
            ports,
            pins: interface_pins,
            unused: unused_interface_types,
        } = self.expand_interfaces(ports)?;
        #[cfg(feature = "pure-functions")]
        self.functions()?;
        #[cfg(feature = "named-data")]
        if matches!(self.here().text, "struct" | "enum")
            && self.tokens[1].identifier()
            && !self.tokens[1].reserved()
            && self.tokens.get(2).is_some_and(|t| t.text == "{")
        {
            let mut e = self.expected("E_SYNTAX", "}");
            e.message.push_str(
                ". Place struct and enum declarations after constants and before interface and fn declarations",
            );
            return Err(e);
        }
        self.timing_declarations(&mut timing)?;

        let named = self.here().text == "domain";
        let mut domains = vec![];
        let mut channels = vec![];
        let mut latch = None;
        let mut blocks = vec![];
        if named {
            while self.eat("domain") {
                let id = self.name()?;
                self.need("=")?;
                domains.push(self.domain(id, true)?);
            }
            while self.eat("channel") {
                channels.push(self.channel()?);
            }
            while self.eat("sync") {
                let id = self.name()?;
                blocks.push(self.block(Some(id), true)?);
            }
        } else if self.eat("sync") {
            let id = Name {
                text: "default".into(),
                at: self.here().at,
            };
            domains.push(self.domain(id.clone(), false)?);
            blocks.push(self.block(Some(id), false)?);
        } else if self.eat("latch") {
            latch = Some(Latch {
                at: self.here().at,
                high: self.polarity()?,
                gate: self.control()?,
            });
            self.need("{")?;
            blocks.push(Block {
                domain: None,
                regs: vec![],
                levels: vec![],
                memories: vec![],
                bindings: self.bindings(false)?,
                writes: vec![],
                endpoints: vec![],
                next: vec![],
                drives: self.equations("follow")?,
                end: self.here().at,
            });
            self.need("}")?;
        } else {
            blocks.push(self.block(None, false)?);
        }
        let mixed_body = match self.here().text {
            "sync" => domains.is_empty() && latch.is_none(),
            "let" | "inst" | "drive" => !domains.is_empty(),
            #[cfg(feature = "static-generate")]
            "if" | "for" => !domains.is_empty(),
            _ => false,
        };
        if mixed_body {
            let mut e = self.expected("E_SYNTAX", "}");
            e.message.push_str(
                ". Put bindings inside sync after registers, not beside it; see xumi explain sync",
            );
            return Err(e);
        }
        let mut verification = Vec::new();
        while self.eat("verify") {
            verification.push(self.verification()?);
        }
        let end = self.here().at;
        self.need("}")?;
        if !self.here().text.is_empty() {
            return Err(self.expected("E_SYNTAX", "end of file"));
        }
        // Old, unsigned-only modules may already define these functions.
        // Migrating such a module must not silently shadow a bitcast.
        if self.signed_words {
            let check = |name: &Name| {
                if matches!(name.text.as_str(), "as_uint" | "as_sint") {
                    return Err(Error::new(name.at, "E_NAME",
                        format!("{} conflicts with a signed conversion; rename this declaration and its callers before using sint", name.text)));
                }
                Ok(())
            };
            for f in &self.const_functions {
                check(&f.name)?;
            }
            #[cfg(feature = "pure-functions")]
            for f in &self.functions {
                check(&f.name)?;
            }
            #[cfg(feature = "named-data")]
            for t in &self.data {
                check(&t.name)?;
            }
        }
        #[cfg(feature = "named-data")]
        let mut payloads = payloads.into_iter();
        Ok(Module {
            #[cfg(feature = "named-data")]
            type_param: payloads.next(),
            #[cfg(feature = "named-data")]
            additional_type_params: payloads.collect(),
            #[cfg(feature = "named-data")]
            type_constraints,
            #[cfg(feature = "named-data")]
            data: self.data,
            name,
            params,
            param_kinds,
            derived,
            ports,
            #[cfg(feature = "interfaces")]
            interface_pins,
            #[cfg(feature = "interfaces")]
            unused_interface_types,
            constraints,
            verified,
            constants,
            const_functions: self.const_functions,
            #[cfg(feature = "pure-functions")]
            functions: self.functions,
            timing,
            named,
            domains,
            channels,
            latch,
            blocks,
            verification,
            end,
        })
    }

    fn constraint(&mut self) -> Result<Expr> {
        let at = self.take().at;
        // Parse each side above comparison precedence. The elaborator
        // checks the operand kinds, including bool equality.
        let invalid = || {
            Error::new(
                at,
                "E_CONSTRAINT",
                "expected one comparison per where clause",
            )
        };
        let operand = |p: &mut Self| {
            p.expression(6, 1)
                .map_err(|e| if e.code == "E_LIMIT" { e } else { invalid() })
        };
        let (left, lh) = operand(self)?;
        if !self.here().comparison() {
            return Err(invalid());
        }
        let op = self.take();
        let (right, rh) = operand(self)?;
        if !matches!(self.here().text, "where" | "{") && !self.at_verified() {
            return Err(invalid());
        }
        check_depth(at, 1 + lh.max(rh))?;
        Ok(Expr {
            at,
            kind: ExprKind::Binary(op.text.into(), Box::new(left), Box::new(right)),
        })
    }

    fn at_verified(&self) -> bool {
        self.here().text == "@" && self.tokens[1].text == "verified"
    }

    fn verified_group(&mut self) -> Result<Vec<Expr>> {
        self.need("@")?;
        self.need("verified")?;
        if !self.eat("(") {
            return Err(self.expected("E_VERIFIED", "( after @verified"));
        }
        let mut group = Vec::new();
        loop {
            // Keep matching total. Operations like subtraction or exact_div
            // could otherwise fail for a legal but unverified configuration.
            let param = self.here();
            if !param.identifier() || param.reserved() {
                return Err(self.expected("E_VERIFIED", "a parameter name in @verified"));
            }
            self.take();
            if !self.here().comparison() {
                return Err(self.expected("E_VERIFIED", "a comparison operator in @verified"));
            }
            let op = self.take();
            let value = self.here();
            if !decimal(value.text) && !matches!(value.text, "true" | "false") {
                return Err(self.expected("E_VERIFIED", "a natural number or bool in @verified"));
            }
            self.take();
            let left = Expr {
                at: param.at,
                kind: ExprKind::Ref(param.text.into()),
            };
            let right = Expr {
                at: value.at,
                kind: if decimal(value.text) {
                    ExprKind::Number(value.text.replace('_', ""))
                } else {
                    ExprKind::Ref(value.text.into())
                },
            };
            group.push(Expr {
                at: op.at,
                kind: ExprKind::Binary(op.text.into(), Box::new(left), Box::new(right)),
            });
            if self.eat(")") {
                return Ok(group);
            }
            if !self.eat(",") {
                return Err(self.expected("E_VERIFIED", "a comma or ) in @verified"));
            }
        }
    }

    fn port(&mut self, timing: &mut Vec<Timing>) -> Result<Port> {
        let input = self.eat("in");
        if !input {
            self.need("out")?;
        }
        let name = self.binding_name(true)?;
        self.need(":")?;
        let ty = self.ty(input)?;
        let domain = self.annotations(&name, &ty, timing)?;
        Ok(Port {
            name,
            input,
            ty,
            domain,
        })
    }

    fn ty(&mut self, allow_control: bool) -> Result<Type> {
        if allow_control && self.eat("clock") {
            return Ok(Type::Clock);
        }
        if allow_control && self.eat("reset") {
            return Ok(Type::Reset);
        }
        if let Some((ty, _)) = self.data_type(0)? {
            return Ok(ty);
        }
        let choices = if allow_control {
            "clock, reset, bit, uint[width] or sint[width]"
        } else {
            "bit, uint[width] or sint[width]"
        };
        let error = self.expected("E_SYNTAX", choices);
        #[cfg(feature = "named-data")]
        let error = self.type_name_hint(error);
        Err(error)
    }

    // A layout query can itself occur inside a width. Thread recursion
    // depth into uint[...] and return its AST height to the enclosing call.
    fn data_type(&mut self, depth: usize) -> Result<Option<(Type, usize)>> {
        if self.eat("bit") {
            return Ok(Some((Type::Bit, 0)));
        }
        #[cfg(feature = "named-data")]
        if self.here().identifier()
            && !self.here().reserved()
            && self.tokens[1].text != "["
            && (self.type_params.contains(self.here().text)
                || self
                    .type_names
                    .get_or_init(|| {
                        self.all
                            .windows(3)
                            .filter(|t| {
                                matches!(t[0].text, "struct" | "enum") && t[2].text == "{"
                                    || cfg!(feature = "static-generate")
                                        && t[0].text == "array"
                                        && t[2].text == "["
                            })
                            .map(|t| t[1].text)
                            .collect()
                    })
                    .contains(self.here().text))
        {
            return Ok(Some((Type::Named(self.name()?), 0)));
        }
        let signed = self.here().text == "sint" && self.tokens[1].text == "[";
        if signed {
            self.signed_words = true;
            self.take();
        } else if !self.eat("uint") {
            return Ok(None);
        }
        self.need("[")?;
        let (width, height) = self.expression(1, depth)?;
        self.need("]")?;
        let ty = if signed {
            Type::Sint(width)
        } else {
            Type::Uint(width)
        };
        Ok(Some((ty, height)))
    }

    fn domain(&mut self, name: Name, named: bool) -> Result<Domain> {
        if !matches!(self.here().text, "rising" | "falling" | "both") {
            return Err(self.expected("E_CLOCK", "rising, falling or both"));
        }
        let edge = self.take().name();
        let clock = self.control()?;
        self.need("reset")?;
        let reset = if named && self.eat("none") {
            None
        } else {
            let mode = if !named {
                ResetMode::Sync
            } else if self.eat("async_sync") {
                ResetMode::AsyncSync
            } else if self.eat("async") {
                ResetMode::Async
            } else {
                self.need("sync")?;
                ResetMode::Sync
            };
            Some(Reset {
                mode,
                active_high: self.polarity()?,
                signal: self.control()?,
            })
        };
        Ok(Domain {
            name,
            edge,
            clock,
            reset,
        })
    }

    fn polarity(&mut self) -> Result<bool> {
        if self.eat("high") {
            Ok(true)
        } else if self.eat("low") {
            Ok(false)
        } else {
            Err(self.expected("E_SYNTAX", "high or low"))
        }
    }

    fn control(&mut self) -> Result<Name> {
        self.need("(")?;
        let name = self.name()?;
        self.need(")")?;
        Ok(name)
    }

    fn block(&mut self, domain: Option<Name>, named: bool) -> Result<Block> {
        let clocked = domain.is_some();
        if clocked {
            self.need("{")?;
        }
        let mut regs = vec![];
        while clocked && self.eat("reg") {
            let name = self.binding_name(false)?;
            self.need(":")?;
            let ty = self.ty(false)?;
            let init = if self.eat("=") {
                Some(self.expr()?)
            } else {
                None
            };
            regs.push(Reg { name, ty, init });
        }
        let first_after_regs = self.here();
        let mut levels = vec![];
        while named && self.eat("sync_level") {
            let name = self.name()?;
            self.need("=")?;
            levels.push((name, self.name()?));
        }
        let first_after_levels = self.here();
        let memories = if clocked { self.memories()? } else { vec![] };
        let first_binding = self.here();
        let mut bindings = self.bindings(clocked)?;
        let first_statement = self.here();
        let writes = if clocked { self.writes()? } else { vec![] };
        let first_after_writes = self.here();
        let mut endpoints = vec![];
        while named && matches!(self.here().text, "send" | "accept") {
            endpoints.push(self.endpoint()?);
        }
        let first_after_endpoints = self.here();
        let mut next = vec![];
        let mut drives = vec![];
        while self.here().text == "drive" || clocked && self.here().text == "next" {
            let keyword = self.take().text;
            let target = if keyword == "drive" {
                &mut drives
            } else {
                &mut next
            };
            target.push(self.equation(keyword)?);

            // Record a boundary only when another declaration follows.
            // Never hoist a local across an equation that could read it.
            if let Some(first) = self.local_binding(0)? {
                bindings.push(Binding::Equations {
                    next: next.len(),
                    drives: drives.len(),
                });
                bindings.push(first);
                while let Some(item) = self.local_binding(0)? {
                    bindings.push(item);
                }
            }
        }
        let late = self.here();
        // Check scope before suggesting reordering. Moving a state equation
        // ahead of a drive cannot make it legal in a combinational module.
        if !clocked {
            match late.text {
                "reg" | "next" => return Err(self.expected("E_CLOCK", "a sync block for state")),
                "ram" | "rom" | "port" | "write" => {
                    return Err(self.expected("E_RAM", "a sync block for memory access"));
                }
                _ => (),
            }
        }
        let boundary = match late.text {
            "reg" => Some(first_after_regs),
            "sync_level" if named => Some(first_after_levels),
            "ram" | "rom" => Some(first_binding),
            "let" | "inst" | "port" => Some(first_statement),
            #[cfg(feature = "interfaces")]
            "connect" => Some(first_statement),
            #[cfg(feature = "static-generate")]
            "if" | "for" => Some(first_statement),
            "write" => Some(first_after_writes),
            "send" | "accept" if named => Some(first_after_endpoints),
            _ => None,
        };
        if let Some(first) = boundary {
            let mut e = self.expected("E_SYNTAX", "}");
            e.message.push_str(&format!(
                ". Move {} before {} at {}:{}",
                late.text, first.text, first.at.line, first.at.column
            ));
            return Err(e);
        }
        let end = self.here().at;
        if clocked {
            self.need("}")?;
        }
        Ok(Block {
            domain,
            regs,
            levels,
            memories,
            bindings,
            writes,
            endpoints,
            next,
            drives,
            end,
        })
    }

    fn bindings(&mut self, clocked: bool) -> Result<Vec<Binding>> {
        self.binding_list(clocked, 0)
    }

    fn binding_list(&mut self, clocked: bool, depth: usize) -> Result<Vec<Binding>> {
        let mut bindings = vec![];
        loop {
            #[cfg(feature = "interfaces")]
            if self.eat("connect") {
                let from = self.interface_end()?;
                self.arrow("the destination interface")?;
                let to = self.interface_end()?;
                bindings.push(Binding::Connect(Box::new((from, to))));
                continue;
            }
            if self.here().text == "port" {
                let keyword = self.take();
                let name = self.binding_name(false)?;
                if depth != 0 {
                    return Err(Error::new(
                        keyword.at,
                        "E_SYNTAX",
                        "generate accepts only let, inst, for and if",
                    ));
                }
                // Diagnose malformed port declarations before checking scope.
                self.need("=")?;
                if !clocked {
                    return Err(Error::new(
                        keyword.at,
                        "E_RAM",
                        "expected a sync block for memory access, got port",
                    ));
                }
                bindings.push(Binding::Read(self.read_port(name)?));
            } else if let Some(item) = self.local_binding(depth)? {
                bindings.push(item);
            } else {
                break;
            }
        }
        Ok(bindings)
    }

    fn local_binding(&mut self, _depth: usize) -> Result<Option<Binding>> {
        #[cfg(feature = "static-generate")]
        if matches!(self.here().text, "for" | "if") {
            return self.generate(_depth).map(Some);
        }
        if !matches!(self.here().text, "let" | "inst") {
            return Ok(None);
        }
        let keyword = self.take();
        let name = self.binding_name(false)?;
        #[cfg(feature = "static-generate")]
        let indices = self.indices(0)?.0;
        let item = self.binding(keyword, name)?;
        #[cfg(feature = "static-generate")]
        if !indices.is_empty() {
            return Ok(Some(Binding::Generate(Box::new(super::Generate::Indexed(
                indices, item,
            )))));
        }
        Ok(Some(item))
    }

    fn binding(&mut self, keyword: Token<'_>, name: Name) -> Result<Binding> {
        #[cfg(feature = "local-types")]
        if keyword.text == "let" && self.eat(":") {
            let ty = self.ty(false)?;
            self.need("=")?;
            return Ok(Binding::TypedLet(name, ty, self.expr()?));
        }
        self.need("=")?;
        if keyword.text == "let" {
            Ok(Binding::Let(name, self.expr()?))
        } else {
            let mut module = self.name()?;
            if self.eat(".") {
                module.append_segment(&self.name()?);
            }
            let params = if self.eat("[") {
                self.arguments("]")?
            } else {
                vec![]
            };
            self.need("(")?;
            let inputs = self.arguments(")")?;
            Ok(Binding::Instance(Instance {
                name,
                module,
                params,
                inputs,
            }))
        }
    }

    fn arguments(&mut self, close: &str) -> Result<Vec<(Name, Expr)>> {
        let mut args = vec![];
        // Only port lists may be empty or have a trailing comma.
        while close != ")" || self.here().text != ")" {
            let name = self.name()?;
            #[cfg(feature = "interfaces")]
            let name = self.field_name(name, close == ")")?;
            self.need("=")?;
            #[cfg(feature = "named-data")]
            let word = close == "]"
                && (matches!(self.here().text, "bit" | "uint")
                    || self.here().text == "sint" && self.tokens[1].text == "[");
            #[cfg(feature = "named-data")]
            let arg = if word {
                Expr {
                    at: self.here().at,
                    kind: ExprKind::WordArgument(Box::new(self.ty(false)?)),
                }
            } else {
                self.expr()?
            };
            #[cfg(not(feature = "named-data"))]
            let arg = self.expr()?;
            args.push((name, arg));
            if !self.eat(",") {
                break;
            }
        }
        self.need(close)?;
        Ok(args)
    }

    fn equations(&mut self, keyword: &str) -> Result<Vec<(Name, Expr)>> {
        let mut assignments = vec![];
        while self.eat(keyword) {
            assignments.push(self.equation(keyword)?);
        }
        Ok(assignments)
    }

    fn equation(&mut self, _keyword: &str) -> Result<(Name, Expr)> {
        let name = self.name()?;
        #[cfg(feature = "interfaces")]
        let name = self.field_name(name, matches!(_keyword, "drive" | "follow"))?;
        self.need("=")?;
        Ok((name, self.expr()?))
    }

    fn expr(&mut self) -> Result<Expr> {
        Ok(self.expression(1, 0)?.0)
    }

    // Bound parser recursion (including redundant parentheses) and tree height
    // separately. A long left-associative chain uses little parser stack but
    // subsequent AST visitors and Drop traverse every link in the tree.
    fn expression(&mut self, minimum: u8, depth: usize) -> Result<(Expr, usize)> {
        check_depth(self.here().at, depth)?;
        // A type argument can contain a nested expression. Dispatch it before
        // entering atom so a width query and a call don't stack both frames.
        #[cfg(all(feature = "pure-functions", feature = "named-data"))]
        let atom = if self.here().identifier()
            && !self.here().reserved()
            && self.tokens[1].text == "["
            && self.tokens.get(3).is_some_and(|t| t.text == "=")
        {
            let token = self.take();
            self.generic_call(token, depth + 1)?
        } else {
            self.atom(depth + 1)?
        };
        #[cfg(not(all(feature = "pure-functions", feature = "named-data")))]
        let atom = self.atom(depth + 1)?;
        let (mut lhs, mut height) = atom;
        loop {
            let precedence = match self.here().text {
                "|" => 2,
                "^" => 3,
                "&" => 4,
                _ if self.here().comparison() => 5,
                "+" | "-" | "+&" | "+%" | "-%" => 6,
                "*" | "/" => 7,
                _ => break,
            };
            if precedence < minimum {
                break;
            }
            let op = self.take();
            #[cfg(feature = "word-ops")]
            if matches!(op.text, "<" | ">") && self.here().text == op.text {
                let mut error = self.expected("E_SYNTAX", "an expression");
                error.message.push_str(if op.text == ">" {
                    "; use shr(word, amount) for a logical shift or bit_at(word, index) for one fixed bit"
                } else {
                    "; use shl(word, amount) for a left shift"
                });
                return Err(error);
            }
            let (rhs, right_height) = self.expression(precedence + 1, depth + 1)?;
            height = height.max(right_height) + 1;
            check_depth(op.at, height)?;
            lhs = Expr {
                at: op.at,
                kind: ExprKind::Binary(op.text.into(), Box::new(lhs), Box::new(rhs)),
            };
        }
        let at = self.here().at;
        if minimum == 1 && self.eat("?") {
            let (yes, yh) = self.expression(1, depth + 1)?;
            self.need(":")?;
            let (no, nh) = self.expression(1, depth + 1)?;
            height = height.max(yh).max(nh) + 1;
            check_depth(at, height)?;
            lhs = Expr {
                at,
                kind: ExprKind::Mux(Box::new(lhs), Box::new(yes), Box::new(no)),
            };
        }
        Ok((lhs, height))
    }

    fn atom(&mut self, depth: usize) -> Result<(Expr, usize)> {
        let token = self.here();
        let mut at = token.at;
        let mut height = 0;
        let kind = if self.eat("(") {
            let inner = self.expression(1, depth)?;
            self.need(")")?;
            return Ok(inner);
        } else if self.eat("!") {
            let (arg, h) = self.expression(8, depth)?;
            height = h + 1;
            ExprKind::Not(Box::new(arg))
        } else if self.eat("-") {
            let n = self.here();
            if !decimal(n.text) {
                return Err(self.expected("E_SYNTAX", "decimal digits after unary minus"));
            }
            if n.at.line == at.line {
                at.end_column = n.at.end_column;
            }
            self.take();
            ExprKind::Number(format!("-{}", n.text.replace('_', "")))
        } else if token.text.starts_with(|c: char| c.is_ascii_digit()) {
            if !decimal(token.text) {
                return Err(Error::new(
                    at,
                    "E_SYNTAX",
                    format!("invalid decimal integer '{}'", token.text),
                ));
            }
            self.take();
            ExprKind::Number(token.text.replace('_', ""))
        } else if self.eat("$packed_width") {
            self.need("(")?;
            let Some((ty, h)) = self.data_type(depth)? else {
                return Err(self.expected("E_TYPE", "a packed data type in $packed_width"));
            };
            self.need(")")?;
            height = h + 1;
            ExprKind::PackedWidth(Box::new(ty))
        } else if token.identifier() || token.text.starts_with('$') {
            // Only documented calls may enter through '$'. Internal tags
            // such as the generated-index marker are not source functions.
            if token.text.starts_with('$') {
                if super::list_transform(token.text) {
                    return Err(self.expected(
                        "E_CALL",
                        "a scalar expression; bind the collection to a separate const",
                    ));
                }
                if !super::constant_builtin(token.text) {
                    return Err(self.expected(
                        "E_CALL",
                        "$uint_bits, $bits, $packed_width, $floor_div, $ceil_div, $len, $at, $sum, $offset or $index",
                    ));
                }
                if self.tokens[1].text != "(" {
                    return Err(self.expected("E_SYNTAX", "a compile-time function call"));
                }
            }
            // There are no statement separators. Never consume the next
            // statement's keyword as the last operand of this expression.
            if token.reserved() && !(token.expression_builtin() && self.tokens[1].text == "(") {
                return Err(self.expected("E_SYNTAX", "an expression"));
            }
            self.take();
            #[cfg(feature = "named-data")]
            if token.identifier()
                && self.here().text == "("
                && self.tokens.get(2).is_some_and(|t| t.text == "=")
            {
                return self.constructor(token, depth);
            }
            #[cfg(feature = "static-generate")]
            if self.here().text == "[" {
                return self.indexed_ref(token, depth);
            }
            if self.eat("(") {
                let mut args = vec![];
                loop {
                    let (arg, h) = self.expression(1, depth)?;
                    height = height.max(h + 1);
                    args.push(arg);
                    if !self.eat(",") {
                        break;
                    }
                }
                self.need(")")?;
                // A dot cannot continue a call. Let the enclosing production
                // choose the first diagnostic and its location as usual.
                #[cfg(all(feature = "named-data", feature = "pure-functions"))]
                if self.here().text == "." {
                    self.projected_call = Some((token.text, args.len()));
                }
                ExprKind::Call(token.text.into(), args)
            } else if self.eat(".") {
                let port = self.name()?;
                #[cfg(feature = "interfaces")]
                let port = self.field_name(port, true)?;
                at = port.at;
                let mut path = format!("{}.{}", token.text, port.text);
                let mut parts = 2;
                while cfg!(feature = "named-data") && self.eat(".") {
                    parts += 1;
                    if parts > 18 {
                        return Err(self.expected("E_LIMIT", "at most 18 path components"));
                    }
                    let part = self.name()?;
                    at = part.at;
                    path.push('.');
                    path.push_str(&part.text);
                }
                #[cfg(all(feature = "named-data", feature = "static-generate"))]
                if self.here().text == "[" {
                    let (mut args, height) = self.indices(depth)?;
                    check_depth(at, height)?;
                    args.insert(
                        0,
                        Expr {
                            at,
                            kind: ExprKind::Ref(path),
                        },
                    );
                    return Ok((
                        Expr {
                            at,
                            kind: ExprKind::Call(super::ARRAY_READ.into(), args),
                        },
                        height,
                    ));
                }
                ExprKind::Ref(path)
            } else {
                ExprKind::Ref(token.text.into())
            }
        } else {
            let mut e = self.expected("E_SYNTAX", "an expression");
            if token.text == "~" {
                e.message.push_str(super::inversion_hint());
            }
            return Err(e);
        };
        check_depth(at, height)?;
        Ok((Expr { at, kind }, height))
    }
}

impl Name {
    fn append_segment(&mut self, segment: &Self) {
        // Spans cannot cross lines. Keep the first line of a split name.
        if self.at.line == segment.at.line {
            self.at.end_column = segment.at.end_column;
        }
        self.text.push('.');
        self.text.push_str(&segment.text);
    }
}

impl Token<'_> {
    fn comparison(self) -> bool {
        matches!(self.text, "==" | "!=" | "<" | "<=" | ">" | ">=")
    }

    fn name(self) -> Name {
        Name {
            text: self.text.to_owned(),
            at: self.at,
        }
    }
}

/// Decimal separators are only allowed between digits.
fn decimal(text: &str) -> bool {
    text.split('_')
        .all(|part| !part.is_empty() && part.bytes().all(|b| b.is_ascii_digit()))
}

fn check_depth(at: Span, depth: usize) -> Result<()> {
    if depth > 96 {
        return Err(Error::new(at, "E_LIMIT", "expression exceeds 96 levels"));
    }
    Ok(())
}

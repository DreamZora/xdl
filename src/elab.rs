//! Resolve constants and checked hardware expressions before exporting any RTL.
#[cfg(all(feature = "named-data", feature = "static-generate"))]
mod array;
#[cfg(all(feature = "named-data", feature = "static-generate"))]
pub(crate) use array::combine::Views;
mod channels;
mod clocks;
#[cfg(feature = "interfaces")]
mod connect;
pub(crate) mod constant;
#[cfg(feature = "named-data")]
mod data;
#[cfg(feature = "named-data")]
mod payload;
#[cfg(feature = "named-data")]
pub(crate) use payload::publish;
mod expr;
#[cfg(feature = "pure-functions")]
mod functions;
#[cfg(feature = "static-generate")]
pub(crate) mod generate;
mod instances;
mod layout_order;
mod lists;
mod memory;
mod verification;
#[cfg(feature = "word-ops")]
mod word_ops;

use crate::ir::{Design, Id, Op, Role, Signal, Type};
use crate::syntax::{self, Binding, Expr, Module, Name};
use crate::{Error, Parameter, Parameters, Result, Span};
use num_bigint::BigUint;
use num_traits::{ToPrimitive, Zero};
use std::collections::{BTreeMap, BTreeSet};

pub fn build(
    source: &str,
    module: &Module,
    overrides: &Parameters,
) -> Result<(Design, BTreeMap<String, BigUint>, bool)> {
    let mut b = Builder::start(source, module, overrides)?;
    b.prepare(module)?;
    #[cfg(feature = "static-generate")]
    let expanded = b.expand(module, &module.name.text, &mut generate::Budget::default())?;
    #[cfg(feature = "static-generate")]
    let module = expanded.as_ref().map_or(module, |e| &e.module);
    #[cfg(feature = "interfaces")]
    let linked = b.connect(module, &BTreeMap::new()).map_err(|e| {
        b.context(e)
            .in_instance(&module.name.text, &b.design.parameter_values())
    })?;
    #[cfg(feature = "interfaces")]
    let module = linked.as_deref().unwrap_or(module);
    let unverified = b.unverified;
    let Checked {
        design, constants, ..
    } = b.finish(module, &module.name.text, &BTreeMap::new(), false)?;
    Ok((design, constants, unverified))
}

#[derive(Default)]
pub(crate) struct Arguments {
    pub values: Parameters,
    #[cfg(feature = "named-data")]
    // Keep numeric-only calls small: projects can have 65,536 of them.
    pub payloads: Option<Box<Payloads>>,
}

#[cfg(feature = "named-data")]
pub(crate) type Payloads = BTreeMap<String, crate::ir::SharedLayout>;
pub(crate) struct Checked {
    #[cfg(all(feature = "named-data", feature = "static-generate"))]
    pub views: Views,
    pub design: Design,
    pub constants: BTreeMap<String, BigUint>,
    pub eval_cost: constant::Cost,
    pub verification: Vec<crate::verification::Block>,
}

pub(crate) struct Builder {
    #[cfg(feature = "named-data")]
    forwarded: BTreeMap<String, Payloads>,
    #[cfg(feature = "named-data")]
    types: BTreeMap<String, crate::ir::SharedLayout>,
    #[cfg(all(feature = "named-data", feature = "static-generate"))]
    array_pieces: usize,
    #[cfg(all(feature = "named-data", feature = "static-generate"))]
    updates: Vec<array::combine::Update>,
    #[cfg(all(feature = "named-data", feature = "static-generate"))]
    update_reads: Vec<u8>,
    pub(crate) design: Design,
    pub(crate) unverified: bool,
    pub(crate) images: std::sync::Arc<BTreeMap<String, String>>,
    names: BTreeMap<String, Span>,
    constants: BTreeMap<String, BigUint>,
    lists: BTreeMap<String, lists::List>,
    // A local callable owns its bare name throughout the module, including
    // header expressions evaluated before function templates are built.
    callables: BTreeSet<String>,
    program: Option<std::rc::Rc<constant::Program>>,
    meter: constant::Meter,
    index: BTreeMap<String, usize>,
    let_domains: BTreeMap<String, String>,
    owner: Option<String>,
    multi: BTreeMap<String, instances::Bindings>,
    #[cfg(feature = "pure-functions")]
    functions: functions::Functions,
    // No unassigned output or register may leave elaboration.
    pending: BTreeSet<String>,
}

impl Builder {
    fn declare(&mut self, name: &Name) -> Result<()> {
        if let Some(previous) = self.names.insert(name.text.clone(), name.at) {
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("duplicate declaration of {}", name.text),
            )
            .related(&self.design.source, previous));
        }
        Ok(())
    }

    fn signal(&mut self, name: &Name, ty: Type, role: Role) -> Result<()> {
        self.declare(name)?;
        self.index
            .insert(name.text.clone(), self.design.signals.len());
        self.design.signals.push(Signal {
            name: name.text.clone(),
            at: name.at,
            ty,
            domain: self.owner.clone(),
            role,
        });
        Ok(())
    }

    fn ty(&self, ty: &syntax::Type) -> Result<Type> {
        Ok(match ty {
            syntax::Type::Uint(expr) | syntax::Type::Sint(expr) => {
                let w = self.natural(expr)?;
                let width = w.to_usize().filter(|n| *n > 0).ok_or_else(|| {
                    Error::new(
                        expr.at,
                        "E_RANGE",
                        format!(
                            "invalid {} width {w}",
                            if matches!(ty, syntax::Type::Sint(_)) {
                                "sint"
                            } else {
                                "uint"
                            }
                        ),
                    )
                })?;
                if matches!(ty, syntax::Type::Sint(_)) {
                    expr::signed_width(width, 0, expr.at)?
                } else {
                    Type::Uint(width)
                }
            }
            #[cfg(feature = "named-data")]
            syntax::Type::Named(name) => self.layout(name)?.carrier(),
            syntax::Type::Bit => Type::Bit,
            syntax::Type::Clock => Type::Clock,
            syntax::Type::Reset => Type::Reset,
        })
    }

    pub(crate) fn start(source: &str, module: &Module, overrides: &Parameters) -> Result<Self> {
        Self::start_in(
            source,
            module,
            overrides,
            #[cfg(feature = "named-data")]
            None,
            &mut constant::Programs::default(),
            &constant::Checked::new(),
        )
    }

    pub(crate) fn start_in(
        source: &str,
        module: &Module,
        overrides: &Parameters,
        #[cfg(feature = "named-data")] payloads: Option<&Payloads>,
        programs: &mut constant::Programs,
        checked: &constant::Checked,
    ) -> Result<Self> {
        let mut b = Self {
            #[cfg(feature = "named-data")]
            forwarded: Default::default(),
            #[cfg(feature = "named-data")]
            types: Default::default(),
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            array_pieces: 0,
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            updates: Vec::new(),
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            update_reads: Vec::new(),
            unverified: false,
            design: Design {
                #[cfg(feature = "interfaces")]
                interface_pins: module.interface_pins.clone(),
                source: source.to_owned(),
                module: module.name.text.clone(),
                at: module.name.at,
                parameters: BTreeMap::new(),
                bool_parameters: BTreeMap::new(),
                latch: None,
                domains: BTreeMap::new(),
                signals: vec![],
                nodes: vec![],
                instances: vec![],
                #[cfg(feature = "named-data")]
                layouts: Default::default(),
                memories: vec![],
            },
            images: Default::default(),
            names: BTreeMap::new(),
            constants: BTreeMap::new(),
            lists: BTreeMap::new(),
            callables: BTreeSet::new(),
            program: None,
            meter: Default::default(),
            index: BTreeMap::new(),
            let_domains: BTreeMap::new(),
            pending: BTreeSet::new(),
            owner: None,
            multi: BTreeMap::new(),
            #[cfg(feature = "pure-functions")]
            functions: Default::default(),
        };

        #[cfg(feature = "pure-functions")]
        b.callables
            .extend(module.functions.iter().map(|f| f.name.text.clone()));
        #[cfg(feature = "named-data")]
        b.callables
            .extend(module.data.iter().map(|d| d.name.text.clone()));

        #[cfg(feature = "named-data")]
        b.bind_payloads(module, payloads)?;
        programs.for_module(module, &mut b, checked)?;
        b.parameters(module, overrides).map_err(|e| {
            let mut e = b.context(e);
            // Retain invalid overrides as well as already evaluated defaults.
            let mut attempted = b.design.parameter_values();
            attempted.extend(overrides.clone());
            e.context_mut().parameters = Some(attempted);
            e
        })?;
        Ok(b)
    }

    fn context(&self, mut err: Error) -> Error {
        err.message.push_str(&format!(
            " in {} {:?}",
            self.design.module,
            self.design.parameter_values()
        ));
        err
    }

    fn parameters(&mut self, m: &Module, overrides: &Parameters) -> Result<()> {
        use syntax::ConstType;
        for ((name, expr), kind) in m.params.iter().zip(&m.param_kinds) {
            self.declare(name)?;
            let supplied = overrides.get(&name.text);
            let wrong = |expected: &str, got: &Parameter| {
                Error::new(
                    name.at,
                    "E_PARAM",
                    format!("expected {expected} for {}, got {got}", name.text),
                )
            };
            if *kind == ConstType::Bool {
                let default = self.static_condition(expr)?;
                let value = match supplied {
                    Some(Parameter::Bool(b)) => *b,
                    Some(n) => return Err(wrong("bool", n)),
                    None => default,
                };
                self.design.bool_parameters.insert(name.text.clone(), value);
            } else {
                let default = self.natural(expr)?;
                let value = match supplied {
                    Some(Parameter::Natural(n)) => n,
                    Some(b) => {
                        return Err(wrong(
                            if *kind == ConstType::Pos {
                                "pos"
                            } else {
                                "nat"
                            },
                            b,
                        ))
                    }
                    None => &default,
                };
                self.meter.value(value, name.at)?;
                if *kind == ConstType::Pos && (default.is_zero() || value.is_zero()) {
                    return Err(Error::new(
                        name.at,
                        "E_PARAM",
                        format!(
                            "expected positive {}, got {value} (default {default})",
                            name.text
                        ),
                    ));
                }
                self.constants.insert(name.text.clone(), value.clone());
                self.design
                    .parameters
                    .insert(name.text.clone(), value.clone());
            }
        }
        if let Some(extra) = overrides.keys().find(|k| {
            !self.constants.contains_key(*k) && !self.design.bool_parameters.contains_key(*k)
        }) {
            if let Some((name, _)) = m.derived.iter().find(|(n, _)| n.text == *extra) {
                return Err(Error::new(
                    name.at,
                    "E_PARAM",
                    format!("cannot override derived constant {extra}; pass its input parameters instead"),
                ));
            }
            return Err(Error::new(
                m.name.at,
                "E_PARAM",
                format!("unknown parameter {extra}"),
            ));
        }
        Ok(())
    }

    pub(crate) fn prepare(&mut self, m: &Module) -> Result<()> {
        self.interface(m).map_err(|e| {
            let mut e = self.context(e);
            e.context_mut().parameters = Some(self.design.parameter_values());
            e
        })
    }

    fn interface(&mut self, m: &Module) -> Result<()> {
        let ordered = self.prepare_layouts(m)?;
        // Computing a layout can require body constants. Keep their values
        // out of the public header scope, even for nested width expressions.
        let mut body_constants = Vec::new();
        let mut body_lists = Vec::new();
        if ordered {
            for (name, _) in &m.constants {
                if let Some(pair) = self.lists.remove_entry(&name.text) {
                    body_lists.push(pair);
                    continue;
                }
                body_constants.push(
                    self.constants
                        .remove_entry(&name.text)
                        .expect("ordered constant"),
                );
            }
        } else {
            self.define_constants(&m.derived)?;
        }
        for constraint in &m.constraints {
            self.constraint(constraint)?;
        }
        if !m.verified.is_empty() {
            self.unverified = !self.covered(m)?;
        }
        // Header widths see parameters only. Layout and interface fields
        // are declared in the body and can additionally use local constants.
        #[cfg(feature = "interfaces")]
        let groups = !m.interface_pins.is_empty();
        #[cfg(not(feature = "interfaces"))]
        let groups = false;
        #[cfg(feature = "named-data")]
        let groups = groups || !m.data.is_empty();
        let grouped = groups && !m.constants.is_empty();
        let mut header_types = BTreeMap::new();
        if grouped {
            for p in &m.ports {
                #[cfg(feature = "interfaces")]
                if m.interface_pins.contains_key(&p.name.text) {
                    continue;
                }
                #[cfg(feature = "named-data")]
                if matches!(p.ty, syntax::Type::Named(_)) {
                    continue;
                }
                header_types.insert(&p.name.text, self.ty(&p.ty)?);
            }
            if ordered {
                self.constants.extend(body_constants);
                self.lists.extend(body_lists);
            } else {
                self.define_constants(&m.constants)?;
            }
        }
        #[cfg(feature = "named-data")]
        if !ordered && !m.data.is_empty() {
            self.data_types(m)?;
        }
        #[cfg(feature = "interfaces")]
        let mut endpoints = BTreeSet::new();
        for port in &m.ports {
            #[cfg(feature = "interfaces")]
            if let Some(pin) = m.interface_pins.get(&port.name.text) {
                let (base, _) = pin.path.split_once('.').expect("declared field");
                if endpoints.insert(base) {
                    self.declare(&Name {
                        text: base.into(),
                        at: port.name.at,
                    })?;
                }
            }
            #[cfg(feature = "named-data")]
            self.tag(&port.name, &port.ty)?;
            let ty = match header_types.get(&port.name.text) {
                Some(&ty) => ty,
                None => self.ty(&port.ty)?,
            };

            if let Some(owner) = port.domain.as_ref().filter(|_| !m.named) {
                return Err(Error::new(
                    owner.at,
                    "E_DOMAIN",
                    "expected a named clock domain",
                ));
            }
            let role = if port.input {
                Role::Input
            } else {
                self.pending
                    .insert(self.design.port_path(&port.name.text).to_owned());
                Role::Output { drive: Id::MAX }
            };
            self.signal(&port.name, ty, role)?;
            #[cfg(feature = "interfaces")]
            if let Some(pin) = m.interface_pins.get(&port.name.text) {
                self.rename_pin(&port.name.text, pin.path.clone());
            }
        }
        if !grouped {
            self.define_constants(&m.constants)?;
        }
        #[cfg(feature = "pure-functions")]
        if !m.functions.is_empty() {
            self.check_functions(&m.functions)?;
        }
        #[cfg(feature = "interfaces")]
        for ty in &m.unused_interface_types {
            self.ty(ty)?;
        }
        self.clocks(m)
    }

    #[cfg(feature = "interfaces")]
    fn rename_pin(&mut self, flat: &str, path: String) {
        // Keep the flattened name reserved in declarations but only expose
        // its logical path to expression resolution.
        let index = self.index.remove(flat).expect("declared port");
        self.index.insert(path, index);
    }

    fn define_constants(&mut self, items: &[(Name, Expr)]) -> Result<()> {
        for (name, expr) in items {
            self.declare(name)?;
            if let syntax::ExprKind::Call(tag, entries) = &expr.kind {
                if matches!(tag.as_str(), syntax::LIST_LITERAL | syntax::TABLE_LITERAL)
                    || syntax::list_transform(tag)
                {
                    self.define_list(name, tag, entries, expr.at)?;
                    continue;
                }
            }
            let value = self.natural(expr)?;
            self.constants.insert(name.text.clone(), value);
        }
        Ok(())
    }

    pub(crate) fn finish(
        mut self,
        m: &Module,
        path: &str,
        children: &BTreeMap<String, (&str, &Design)>,
        _source_bindings: bool,
    ) -> Result<Checked> {
        // Pure function templates have their own local node indices.
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        {
            self.updates.clear();
            self.update_reads.clear();
        }
        let verification = self
            .body(m, path, children)
            .and_then(|()| self.verification(&m.verification))
            .map_err(|e| {
                self.context(e)
                    .in_instance(path, &self.design.parameter_values())
            })?;
        Ok(Checked {
            #[cfg(all(feature = "named-data", feature = "static-generate"))]
            views: if _source_bindings {
                Views::default()
            } else {
                self.combine_updates()
            },
            design: self.design,
            constants: self.constants,
            eval_cost: self.meter.cost(),
            verification,
        })
    }

    fn body(
        &mut self,
        m: &Module,
        path: &str,
        children: &BTreeMap<String, (&str, &Design)>,
    ) -> Result<()> {
        // Skip empty declaration passes while retaining the original
        // register / crossing / memory order and all use-site diagnostics.
        let mut levels = false;
        let mut banks = false;
        for block in &m.blocks {
            levels |= !block.levels.is_empty();
            banks |= !block.memories.is_empty();
            if block.regs.is_empty() {
                continue;
            }
            self.owner = block.domain.as_ref().map(|d| d.text.clone());
            for reg in &block.regs {
                #[cfg(feature = "named-data")]
                self.tag(&reg.name, &reg.ty)?;
                let ty = self.ty(&reg.ty)?;
                let domain = &self.design.domains[self.owner.as_ref().expect("sync block")];
                let reset = match (domain.reset.is_some(), &reg.init) {
                    (false, None) => None,
                    #[cfg(feature = "named-data")]
                    (true, Some(init)) if matches!(&reg.ty, syntax::Type::Named(_)) => {
                        let layout = self.design.layouts[&reg.name.text].clone();
                        let bits = self.packed_init(init, &layout)?;
                        Some(self.node(init.at, ty, Op::Const(bits)))
                    }
                    (true, Some(init)) => {
                        let value = self.constant_bits(init, ty)?;
                        Some(self.node(init.at, ty, Op::Const(value)))
                    }
                    (false, Some(init)) => {
                        return Err(Error::new(
                            init.at,
                            "E_RESET",
                            "reset none forbids a register reset value",
                        ))
                    }
                    (true, None) => {
                        return Err(Error::new(
                            reg.name.at,
                            "E_RESET",
                            "expected register reset value",
                        ))
                    }
                };
                self.signal(
                    &reg.name,
                    ty,
                    Role::Reg {
                        reset,
                        next: Id::MAX,
                    },
                )?;
                self.pending.insert(reg.name.text.clone());
            }
        }
        if levels {
            self.levels(m)?;
        }
        // An undeclared endpoint, read or write must still encounter the
        // ordinary lookup failure, even if there are no declarations.
        let mut channels = if m.channels.is_empty() {
            channels::Ports::default()
        } else {
            channels::Ports::collect(self, m)?
        };
        let mut memories = if banks {
            memory::Ports::collect(self, m)?
        } else {
            memory::Ports::default()
        };
        // Only ownership is visible ahead of a let. Preserve normal declaration
        // order inside the block while diagnosing crossings in either order.
        if self.design.domains.len() > 1 {
            for block in &m.blocks {
                if let Some(domain) = &block.domain {
                    for binding in &block.bindings {
                        let name = match binding {
                            Binding::Let(name, _) => name,
                            #[cfg(feature = "local-types")]
                            Binding::TypedLet(name, ..) => name,
                            Binding::Read(read) => &read.name,
                            Binding::Instance(_) | Binding::Equations { .. } => continue,
                            #[cfg(feature = "interfaces")]
                            Binding::Connect(_) => continue,
                            #[cfg(feature = "static-generate")]
                            Binding::Generate(_) => continue,
                        };
                        self.let_domains
                            .insert(name.text.clone(), domain.text.clone());
                    }
                }
            }
        }
        if !children.is_empty() {
            self.prepare_instances(m, children)?;
        }
        for block in &m.blocks {
            self.owner = block.domain.as_ref().map(|d| d.text.clone());
            // A static block may expand into many locals, or none. The
            // equation boundaries survive both expansion and connect lowering.
            // Equations in a group see the same old state and visible locals.
            let end = Binding::Equations {
                next: block.next.len(),
                drives: block.drives.len(),
            };
            let (mut next_start, mut drive_start) = (0, 0);
            for binding in block.bindings.iter().chain([&end]) {
                match binding {
                    Binding::Equations { next, drives } => {
                        if next_start == 0 && drive_start == 0 {
                            for write in &block.writes {
                                memories.write(self, write)?;
                            }
                            memories.check_block(block)?;
                            for endpoint in &block.endpoints {
                                channels.bind(self, endpoint)?;
                            }
                        }
                        for (name, expr) in &block.next[next_start..*next] {
                            self.assign(name, expr, true)?;
                        }
                        for (name, expr) in &block.drives[drive_start..*drives] {
                            self.assign(name, expr, false)?;
                        }
                        next_start = *next;
                        drive_start = *drives;
                    }
                    Binding::Let(name, expr) => {
                        let value = self.expr(expr, None)?;
                        #[cfg(feature = "named-data")]
                        let value = self.infer_layout(name, value);
                        let bind = value.node(expr.at)?;
                        self.signal(name, self.design.nodes[bind].ty, Role::Let { bind })?;
                    }
                    #[cfg(feature = "local-types")]
                    Binding::TypedLet(name, annotation, expr) => {
                        let ty = self.ty(annotation)?;
                        #[cfg(feature = "named-data")]
                        self.tag(name, annotation)?;
                        let bind = self.destination(name, expr, ty)?;
                        self.signal(name, ty, Role::Let { bind })?;
                    }
                    Binding::Read(read) => memories.read(self, read)?,
                    #[cfg(feature = "interfaces")]
                    Binding::Connect(_) => unreachable!("all connects are lowered before binding"),
                    #[cfg(feature = "static-generate")]
                    Binding::Generate(_) => {
                        return Err(Error::new(
                            m.name.at,
                            "E_SYNTAX",
                            "unexpanded static binding",
                        ))
                    }
                    Binding::Instance(call) => {
                        let &(symbol, child) = children.get(&call.name.text).ok_or_else(|| {
                            let name = &call.module.text;
                            let instance = format!("{path}.{}", call.name.text);
                            if name == &m.name.text {
                                Error::new(
                                    call.name.at,
                                    "E_CYCLE",
                                    format!("recursive instance {instance} -> {name}"),
                                )
                            } else {
                                Error::new(
                                    call.module.at,
                                    "E_MODULE",
                                    format!(
                                        "unknown module {name} at {instance}, supply it with --lib"
                                    ),
                                )
                            }
                        })?;
                        self.bind_instance(call, symbol, child).map_err(|mut e| {
                            e.message.push_str(&format!(
                                " binding {path}.{} to {symbol} ({}:{}:{})",
                                call.name.text, child.source, child.at.line, child.at.column
                            ));
                            e.related(&child.source, child.at).in_instance(
                                &format!("{path}.{}", call.name.text),
                                &child.parameter_values(),
                            )
                        })?;
                    }
                }
            }
        }
        memories.finish(&mut self.design)?;
        if !m.channels.is_empty() {
            channels.finish(self)?;
        }
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        self.check_array_names()?;
        if !self.pending.is_empty() {
            return Err(Error::new(
                m.blocks.last().map_or(m.end, |b| b.end),
                "E_MISSING",
                format!("missing definition for {:?}", self.pending),
            ));
        }
        Ok(())
    }

    // An explicit destination types unsized constants and mux branches. The
    // result of a hardware expression must still match that type exactly.
    fn operand(&mut self, expr: &Expr, ty: Type) -> Result<Id> {
        let value = self.expr(expr, Some(ty))?;
        self.fit(value, ty, expr.at)
    }

    fn destination(&mut self, _name: &Name, expr: &Expr, ty: Type) -> Result<Id> {
        #[cfg(feature = "named-data")]
        if let Some(layout) = self.signal_layout(&_name.text).cloned() {
            return self.packed_operand(expr, &layout);
        }
        self.operand(expr, ty)
    }

    fn assign(&mut self, name: &Name, expr: &Expr, register: bool) -> Result<()> {
        let expected = if register { "register" } else { "output" };
        let wrong = || {
            Error::new(
                name.at,
                "E_NAME",
                format!("expected {expected}, got {}", name.text),
            )
        };
        let &i = self.index.get(&name.text).ok_or_else(wrong)?;
        let s = &self.design.signals[i];
        if !matches!(
            (&s.role, register),
            (Role::Output { .. }, false) | (Role::Reg { .. }, true)
        ) {
            return Err(wrong());
        }
        self.check_owner(s, name.at)?;
        if !self.pending.remove(&name.text) {
            let previous = match s.role {
                Role::Reg { next: id, .. } | Role::Output { drive: id } => self.design.nodes[id].at,
                _ => unreachable!("checked assignment target"),
            };
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("multiple definitions of {}", name.text),
            )
            .related(&self.design.source, previous));
        }
        let id = self.destination(name, expr, s.ty)?;
        match &mut self.design.signals[i].role {
            Role::Reg { next, .. } => *next = id,
            Role::Output { drive } => *drive = id,
            _ => unreachable!("checked assignment target"),
        }
        Ok(())
    }

    fn reference(&mut self, name: &str, at: Span) -> Result<Id> {
        let unreadable = || Error::new(at, "E_NAME", format!("unknown or unreadable value {name}"));
        let Some(&i) = self.index.get(name) else {
            if let Some(owner) = self.let_domains.get(name) {
                self.check_domain(name, Some(owner), at)?;
            }
            return Err(unreadable());
        };
        let s = &self.design.signals[i];
        if matches!(s.role, Role::Output { .. }) {
            return Err(unreadable());
        }
        match s.ty {
            Type::Clock => return Err(Error::new(at, "E_CLOCK", "clock used as data")),
            Type::Reset => return Err(Error::new(at, "E_RESET", "reset used as data")),
            _ => (),
        }
        if self
            .design
            .domains
            .values()
            .any(|d| d.reset.as_deref() == Some(name))
        {
            return Err(Error::new(at, "E_RESET", "reset used as data"));
        }
        self.check_domain(name, s.domain.as_deref(), at)?;
        // Each possible predecessor was declared after its static update.
        // Count uses by local signal ID while name resolution has it to hand.
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        if !self.updates.is_empty() && matches!(s.role, Role::Let { .. }) {
            if i >= self.update_reads.len() {
                self.update_reads.resize(self.design.signals.len(), 0);
            }
            self.update_reads[i] = self.update_reads[i].saturating_add(1);
        }
        // Channel fields have source aliases (link.ready) distinct from
        // their local graph names (link$ready) and from instance outputs.
        Ok(self.node(at, s.ty, Op::Ref(s.name.clone())))
    }
}

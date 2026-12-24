//! Resolve constants and checked hardware expressions before exporting any RTL.
mod clocks;
mod expr;

use crate::ir::{Design, Id, Op, Role, Signal, Type};
use crate::syntax::{self, Expr, Module, Name};
use crate::{Error, Result, Span};
use num_bigint::BigUint;
use num_traits::{ToPrimitive, Zero};
use std::collections::{BTreeMap, BTreeSet};

pub fn build(
    source: &str,
    module: &Module,
    overrides: &BTreeMap<String, BigUint>,
) -> Result<(Design, BTreeMap<String, BigUint>)> {
    let mut b = Builder {
        design: Design {
            source: source.to_owned(),
            module: module.name.text.clone(),
            at: module.name.at,
            parameters: BTreeMap::new(),
            latch: None,
            domains: BTreeMap::new(),
            signals: vec![],
            nodes: vec![],
        },
        names: BTreeSet::new(),
        constants: BTreeMap::new(),
        index: BTreeMap::new(),
        let_domains: BTreeMap::new(),
        pending: BTreeSet::new(),
        owner: None,
    };
    if let Err(mut err) = b.module(module, overrides) {
        err.message.push_str(&format!(
            " in {} {:?}",
            module.name.text, b.design.parameters
        ));
        return Err(err);
    }
    Ok((b.design, b.constants))
}

struct Builder {
    design: Design,
    names: BTreeSet<String>,
    constants: BTreeMap<String, BigUint>,
    index: BTreeMap<String, usize>,
    let_domains: BTreeMap<String, String>,
    owner: Option<String>,
    // No unassigned output or register may leave elaboration.
    pending: BTreeSet<String>,
}

impl Builder {
    fn declare(&mut self, name: &Name) -> Result<()> {
        if self.names.insert(name.text.clone()) {
            return Ok(());
        }
        Err(Error::new(
            name.at,
            "E_DUP",
            format!("duplicate declaration of {}", name.text),
        ))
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

    fn ty(&mut self, ty: &syntax::Type) -> Result<Type> {
        Ok(match ty {
            syntax::Type::Uint(expr) => {
                let w = self.natural(expr)?;
                let width = w.to_usize().filter(|n| *n > 0).ok_or_else(|| {
                    Error::new(expr.at, "E_RANGE", format!("invalid uint width {w}"))
                })?;
                Type::Uint(width)
            }
            syntax::Type::Bit => Type::Bit,
            syntax::Type::Clock => Type::Clock,
            syntax::Type::Reset => Type::Reset,
        })
    }

    fn module(&mut self, m: &Module, overrides: &BTreeMap<String, BigUint>) -> Result<()> {
        for (name, expr) in &m.params {
            self.declare(name)?;
            let default = self.natural(expr)?;
            let value = overrides.get(&name.text).unwrap_or(&default);
            if default.is_zero() || value.is_zero() {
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
        if let Some(extra) = overrides.keys().find(|k| !self.constants.contains_key(*k)) {
            return Err(Error::new(
                m.name.at,
                "E_PARAM",
                format!("unknown parameter {extra}"),
            ));
        }
        for port in &m.ports {
            let ty = self.ty(&port.ty)?;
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
                self.pending.insert(port.name.text.clone());
                Role::Output { drive: Id::MAX }
            };
            self.signal(&port.name, ty, role)?;
        }
        for (name, expr) in &m.constants {
            self.declare(name)?;
            let value = self.natural(expr)?;
            self.constants.insert(name.text.clone(), value);
        }
        self.clocks(m)?;
        // All old register values exist before checking any update equation.
        for block in &m.blocks {
            self.owner = block.domain.as_ref().map(|d| d.text.clone());
            for reg in &block.regs {
                let ty = self.ty(&reg.ty)?;
                let domain = &self.design.domains[self.owner.as_ref().expect("sync block")];
                let reset = match (domain.reset.is_some(), &reg.init) {
                    (false, None) => None,
                    (true, Some(init)) => {
                        let value = self.natural(init)?;
                        Some(self.fit(expr::Value::Natural(value, init.at), ty, init.at)?)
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
        self.levels(m)?;
        // Only ownership is visible ahead of a let. Preserve normal declaration
        // order inside the block while diagnosing crossings in either order.
        if self.design.domains.len() > 1 {
            for block in &m.blocks {
                if let Some(domain) = &block.domain {
                    for (name, _) in &block.lets {
                        self.let_domains
                            .insert(name.text.clone(), domain.text.clone());
                    }
                }
            }
        }
        for block in &m.blocks {
            self.owner = block.domain.as_ref().map(|d| d.text.clone());
            for (name, expr) in &block.lets {
                let bind = self.expr(expr, None)?.node(expr.at)?;
                self.signal(name, self.design.nodes[bind].ty, Role::Let { bind })?;
            }
            for (name, expr) in &block.next {
                self.assign(name, expr, true)?;
            }
            for (name, expr) in &block.drives {
                self.assign(name, expr, false)?;
            }
        }
        if !self.pending.is_empty() {
            return Err(Error::new(
                m.blocks.last().map_or(m.end, |b| b.end),
                "E_MISSING",
                format!("missing definition for {:?}", self.pending),
            ));
        }
        Ok(())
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
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("multiple definitions of {}", name.text),
            ));
        }
        let ty = s.ty;
        let value = self.expr(expr, Some(ty))?;
        let id = self.fit(value, ty, expr.at)?;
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
        self.check_owner(s, at)?;
        Ok(self.node(at, s.ty, Op::Ref(name.to_owned())))
    }
}

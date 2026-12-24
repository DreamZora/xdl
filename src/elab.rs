//! Resolve constants and checked hardware expressions before exporting any RTL.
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
) -> Result<Design> {
    let mut b = Builder {
        design: Design {
            source: source.to_owned(),
            module: module.name.text.clone(),
            at: module.name.at,
            parameters: BTreeMap::new(),
            domains: BTreeMap::new(),
            signals: vec![],
            nodes: vec![],
        },
        names: BTreeSet::new(),
        constants: BTreeMap::new(),
        index: BTreeMap::new(),
        pending: BTreeSet::new(),
    };
    if let Err(mut err) = b.module(module, overrides) {
        err.message.push_str(&format!(
            " in {} {:?}",
            module.name.text, b.design.parameters
        ));
        return Err(err);
    }
    Ok(b.design)
}

struct Builder {
    design: Design,
    names: BTreeSet<String>,
    constants: BTreeMap<String, BigUint>,
    index: BTreeMap<String, usize>,
    // Only during elaboration. Every output must receive exactly one definition.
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
            domain: None,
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
            if let Some(owner) = &port.domain {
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
        if !m.domains.is_empty() {
            return Err(Error::new(
                m.domains[0].edge.at,
                "E_TARGET",
                "expected combinational module",
            ));
        }
        for block in &m.blocks {
            for (name, expr) in &block.lets {
                let bind = self.expr(expr, None)?.node(expr.at)?;
                self.signal(name, self.design.nodes[bind].ty, Role::Let { bind })?;
            }
            if let Some((name, _)) = block.next.first() {
                return Err(Error::new(name.at, "E_CLOCK", "next requires a register"));
            }
            for (name, expr) in &block.drives {
                self.assign(name, expr)?;
            }
        }
        if !self.pending.is_empty() {
            return Err(Error::new(
                m.end,
                "E_MISSING",
                format!("missing definition for {:?}", self.pending),
            ));
        }
        Ok(())
    }

    fn assign(&mut self, name: &Name, expr: &Expr) -> Result<()> {
        let &i = self.index.get(&name.text).ok_or_else(|| {
            Error::new(name.at, "E_NAME", format!("unknown output {}", name.text))
        })?;
        let s = &self.design.signals[i];
        if !matches!(s.role, Role::Output { .. }) {
            return Err(Error::new(
                name.at,
                "E_NAME",
                format!("{} is not an output", name.text),
            ));
        }
        if !self.pending.remove(&name.text) {
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("multiple definitions of {}", name.text),
            ));
        }
        let ty = s.ty;
        let value = self.expr(expr, Some(ty))?;
        let drive = self.fit(value, ty, expr.at)?;
        self.design.signals[i].role = Role::Output { drive };
        Ok(())
    }

    fn reference(&mut self, name: &str, at: Span) -> Result<Id> {
        let unreadable = || Error::new(at, "E_NAME", format!("unknown or unreadable value {name}"));
        let &i = self.index.get(name).ok_or_else(unreadable)?;
        let s = &self.design.signals[i];
        if matches!(s.role, Role::Output { .. }) {
            return Err(unreadable());
        }
        match s.ty {
            Type::Clock => return Err(Error::new(at, "E_CLOCK", "clock used as data")),
            Type::Reset => return Err(Error::new(at, "E_RESET", "reset used as data")),
            _ => (),
        }
        Ok(self.node(at, s.ty, Op::Ref(name.to_owned())))
    }
}

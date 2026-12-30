//! Specialize the parsed template before resolving any generated child.
//! Each selected binding retains its source spans. Static coordinates are
//! encoded in the name so instance paths survive all downstream passes.
use super::*;
use crate::syntax::{ExprKind, Generate, INDEXED};
use std::fmt::Write;

#[derive(Clone, Copy, Debug, Default)]
pub(crate) struct Budget {
    iterations: usize,
    bindings: usize,
    expressions: usize,
    bytes: usize,
}

impl Budget {
    pub(crate) fn charge(&mut self, used: Self, at: Span) -> Result<()> {
        fn add(total: &mut usize, n: usize, limit: usize, at: Span, unit: &str) -> Result<()> {
            if n > limit - *total {
                return Err(Error::new(
                    at,
                    "E_LIMIT",
                    format!("static generation exceeds {limit} {unit}"),
                ));
            }
            *total += n;
            Ok(())
        }
        add(
            &mut self.iterations,
            used.iterations,
            65536,
            at,
            "iterations",
        )?;
        add(&mut self.bindings, used.bindings, 65536, at, "bindings")?;
        add(
            &mut self.expressions,
            used.expressions,
            1 << 20,
            at,
            "expression nodes",
        )?;
        add(
            &mut self.bytes,
            used.bytes,
            1 << 24,
            at,
            "identifier and literal bytes",
        )
    }
}

#[derive(Debug)]
pub(crate) struct Expanded {
    pub module: Box<Module>,
    pub used: Budget,
}

struct Expansion<'a> {
    builder: &'a Builder,
    active: BTreeMap<String, usize>,
    visible: BTreeSet<String>,
    used: Budget,
}

impl Builder {
    pub(crate) fn expand(
        &self,
        module: &Module,
        path: &str,
        budget: &mut Budget,
    ) -> Result<Option<Expanded>> {
        if !module
            .blocks
            .iter()
            .flat_map(|b| &b.bindings)
            .any(|b| matches!(b, Binding::Generate(_)))
        {
            return Ok(None);
        }
        // Hardware declarations are registered later by body(). Reserve
        // their names now so a loop cannot silently capture a signal use.
        let mut visible: BTreeSet<_> = self.names.keys().cloned().collect();
        visible.extend(module.channels.iter().map(|c| c.name.text.clone()));
        for block in &module.blocks {
            visible.extend(block.regs.iter().map(|r| r.name.text.clone()));
            visible.extend(block.memories.iter().map(|m| m.name.text.clone()));
            visible.extend(block.levels.iter().map(|(name, _)| name.text.clone()));
        }
        let mut generated = Expansion {
            visible,
            builder: self,
            active: BTreeMap::new(),
            used: Budget::default(),
        };
        let mut expanded = Box::new(module.clone());
        for block in &mut expanded.blocks {
            let original = std::mem::take(&mut block.bindings);
            generated
                .bindings(&original, &mut block.bindings, false)
                .map_err(|e| {
                    self.context(e)
                        .in_instance(path, &self.design.parameter_values())
                })?;
        }
        budget.charge(generated.used, module.name.at).map_err(|e| {
            self.context(e)
                .in_instance(path, &self.design.parameter_values())
        })?;
        Ok(Some(Expanded {
            module: expanded,
            used: generated.used,
        }))
    }

    pub(super) fn indexed_name(&self, base: &str, args: &[Expr]) -> Result<String> {
        let (stem, field) = base
            .split_once('.')
            .map_or((base, None), |(a, b)| (a, Some(b)));
        // One '$' and up to five digits covers the full iteration budget
        // per axis. Larger calculated coordinates grow normally.
        let mut name = String::with_capacity(base.len() + 4 + 6 * args.len());
        name.push_str(stem);
        name.push_str("$gen");
        for arg in args {
            let value = self.natural(arg)?.to_usize().ok_or_else(|| {
                Error::new(
                    arg.at,
                    "E_RANGE",
                    "static index does not fit the host index width",
                )
            })?;
            write!(&mut name, "${value}").unwrap();
        }
        if let Some(field) = field {
            write!(&mut name, ".{field}").unwrap();
        }
        Ok(name)
    }

    fn suggest_bit_select(&self, name: &str, error: &mut Error) {
        let Some(&index) = self.index.get(name) else {
            return;
        };
        let signal = &self.design.signals[index];
        if matches!(signal.role, Role::Output { .. })
            || !matches!(signal.ty, Type::Uint(_) | Type::Sint(_))
        {
            return;
        }
        #[cfg(feature = "named-data")]
        if self.design.layouts.contains_key(name) {
            return;
        }
        error.message.push_str(&format!(
            "; for a bit of this {}-bit word use bit_at({name}, index) with a compile-time index",
            signal.ty.width()
        ));
    }

    pub(super) fn indexed_ref(&mut self, at: Span, args: &[Expr]) -> Result<expr::Value> {
        let [Expr {
            kind: ExprKind::Ref(name),
            ..
        }, indices @ ..] = args
        else {
            return Err(Error::new(at, "E_NAME", "invalid indexed reference"));
        };
        #[cfg(feature = "named-data")]
        {
            let base = name.split('.').next().unwrap();
            if self.design.layouts.get(base).is_some_and(|l| {
                matches!(l.body, crate::ir::LayoutBody::Array { .. }) || self.payload(l)
            }) {
                let prefix;
                let source = if base == name {
                    &args[0]
                } else {
                    prefix = Expr {
                        at: args[0].at,
                        kind: ExprKind::Ref(base.into()),
                    };
                    &prefix
                };
                let element = self.array_access(source, indices, false, at)?;
                return self.fields(element, &name[base.len()..], name, at);
            }
        }
        let name = self.indexed_name(name, indices)?;
        #[cfg(feature = "named-data")]
        if let Some(value) = self.data_reference(&name, at)? {
            return Ok(value);
        }
        self.reference(&name, at)
            .map(expr::Value::Hardware)
            .map_err(|mut e| {
                if let Some((base, tail)) = name.split_once("$gen$") {
                    let (coords, field) = tail
                        .split_once('.')
                        .map_or((tail, ""), |(c, _)| (c, &tail[c.len()..]));
                    let coords = coords.replace('$', "][");
                    e.message
                        .push_str(&format!(" (source {base}[{coords}]{field})"));
                    // Only suggest a bit select for a real word, not a missing
                    // generated element, packed record or instance output.
                    if indices.len() == 1 && field.is_empty() && e.code == "E_NAME" {
                        self.suggest_bit_select(base, &mut e);
                    }
                }
                e
            })
    }
}

impl Expansion<'_> {
    fn substitute(&mut self, expr: &mut Expr) -> Result<()> {
        let mut bytes = 0;
        match &mut expr.kind {
            ExprKind::Number(s) => bytes = s.len(),
            #[cfg(feature = "named-data")]
            ExprKind::WordArgument(ty) => {
                if let syntax::Type::Uint(width) | syntax::Type::Sint(width) = ty.as_mut() {
                    self.substitute(width)?;
                }
            }
            ExprKind::PackedWidth(ty) => match ty.as_mut() {
                syntax::Type::Uint(n) | syntax::Type::Sint(n) => self.substitute(n)?,
                #[cfg(feature = "named-data")]
                syntax::Type::Named(t) => bytes = t.text.len(),
                _ => (),
            },
            ExprKind::Ref(name) => {
                if let Some(index) = self.active.get(name) {
                    let n = index.to_string();
                    bytes = n.len();
                    expr.kind = ExprKind::Number(n);
                } else {
                    bytes = name.len();
                }
            }
            #[cfg(all(feature = "pure-functions", feature = "named-data"))]
            ExprKind::GenericCall(call) => {
                bytes = call.name.len();
                for (key, ty) in &mut call.types {
                    bytes += key.text.len();
                    match ty {
                        syntax::Type::Uint(w) | syntax::Type::Sint(w) => self.substitute(w)?,
                        syntax::Type::Named(t) => bytes += t.text.len(),
                        _ => (),
                    }
                }
                for arg in &mut call.args {
                    self.substitute(arg)?;
                }
            }
            ExprKind::Call(name, args) => {
                bytes = name.len();
                let start = usize::from(name == INDEXED);
                if start == 1 {
                    if let ExprKind::Ref(s) = &args[0].kind {
                        bytes += s.len();
                    }
                }
                for arg in &mut args[start..] {
                    self.substitute(arg)?;
                }
            }
            ExprKind::Not(child) => self.substitute(child)?,
            ExprKind::Binary(_, a, b) => {
                self.substitute(a)?;
                self.substitute(b)?;
            }
            ExprKind::Mux(c, a, b) => {
                self.substitute(c)?;
                self.substitute(a)?;
                self.substitute(b)?;
            }
        }
        self.used.charge(
            Budget {
                expressions: 1,
                bytes,
                ..Budget::default()
            },
            expr.at,
        )
    }

    fn substituted(&mut self, expr: &Expr) -> Result<Expr> {
        let mut next = expr.clone();
        self.substitute(&mut next)?;
        Ok(next)
    }

    fn bindings(
        &mut self,
        items: &[Binding],
        result: &mut Vec<Binding>,
        generated: bool,
    ) -> Result<()> {
        for item in items {
            if let Binding::Generate(control) = item {
                match &**control {
                    Generate::For(index, bound, body) => {
                        if self.visible.contains(&index.text)
                            || self.active.contains_key(&index.text)
                        {
                            return Err(Error::new(
                                index.at,
                                "E_DUP",
                                format!("shadowed loop index {}", index.text),
                            ));
                        }
                        let bound = self.substituted(bound)?;
                        let count = self
                            .builder
                            .natural(&bound)?
                            .to_usize()
                            .unwrap_or(usize::MAX);
                        self.used.charge(
                            Budget {
                                iterations: count,
                                ..Budget::default()
                            },
                            bound.at,
                        )?;
                        self.active.insert(index.text.clone(), 0);
                        for i in 0..count {
                            *self.active.get_mut(&index.text).unwrap() = i;
                            self.bindings(body, result, true).map_err(|mut e| {
                                e.message.push_str(&format!(" at {}={i}", index.text));
                                e
                            })?;
                        }
                        self.active.remove(&index.text);
                    }
                    Generate::If(guard, yes, no) => {
                        let guard = self.substituted(guard)?;
                        let selected = self.builder.static_condition(&guard)?;
                        self.bindings(if selected { yes } else { no }, result, true)?;
                    }
                    Generate::Indexed(indices, binding) => {
                        result.push(self.binding(binding, indices)?)
                    }
                }
            } else if generated {
                result.push(self.binding(item, &[])?);
            } else {
                let name = match item {
                    Binding::Let(name, _) | Binding::TypedLet(name, ..) => name,
                    Binding::Instance(call) => &call.name,
                    Binding::Read(read) => &read.name,
                    Binding::Equations { .. } => {
                        result.push(item.clone());
                        continue;
                    }
                    #[cfg(feature = "interfaces")]
                    Binding::Connect(_) => {
                        result.push(item.clone());
                        continue;
                    }
                    Binding::Generate(_) => unreachable!(),
                };
                self.visible.insert(name.text.clone());
                result.push(item.clone());
            }
        }
        Ok(())
    }

    fn binding(&mut self, item: &Binding, indices: &[Expr]) -> Result<Binding> {
        let mut item = item.clone();
        let mut bytes = 0;
        let name = match &mut item {
            Binding::Let(name, e) => {
                self.substitute(e)?;
                name
            }
            Binding::TypedLet(name, ty, e) => {
                if let syntax::Type::Uint(width) | syntax::Type::Sint(width) = ty {
                    self.substitute(width)?;
                }
                self.substitute(e)?;
                name
            }
            #[cfg(feature = "interfaces")]
            Binding::Connect(link) => {
                for end in [&mut link.0, &mut link.1] {
                    bytes +=
                        end.port.text.len() + end.instance.as_ref().map_or(0, |n| n.text.len());
                    for index in &mut end.indices {
                        self.substitute(index)?;
                    }
                }
                self.used.charge(
                    Budget {
                        bindings: 1,
                        bytes,
                        ..Budget::default()
                    },
                    link.0.port.at,
                )?;
                return Ok(item);
            }
            Binding::Instance(call) => {
                bytes += call.module.text.len();
                for (pin, arg) in call.params.iter_mut().chain(&mut call.inputs) {
                    bytes += pin.text.len();
                    self.substitute(arg)?;
                }
                &mut call.name
            }
            _ => {
                return Err(Error::new(
                    self.builder.design.at,
                    "E_SYNTAX",
                    "only let and inst can be generated",
                ))
            }
        };
        if self.active.contains_key(&name.text) {
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("binding shadows loop index {}", name.text),
            ));
        }
        if !indices.is_empty() && self.builder.const_id(&name.text).is_some() {
            return Err(Error::new(
                name.at,
                "E_DUP",
                format!("generated binding {} conflicts with const fn", name.text),
            ));
        }
        self.visible.insert(name.text.clone());
        if let [index] = indices {
            let index = self.substituted(index)?;
            name.text = self.builder.indexed_name(&name.text, &[index])?;
        } else if !indices.is_empty() {
            let indices = indices
                .iter()
                .map(|e| self.substituted(e))
                .collect::<Result<Vec<_>>>()?;
            name.text = self.builder.indexed_name(&name.text, &indices)?;
        }
        self.used.charge(
            Budget {
                bindings: 1,
                bytes: bytes + name.text.len(),
                ..Budget::default()
            },
            name.at,
        )?;
        Ok(item)
    }
}

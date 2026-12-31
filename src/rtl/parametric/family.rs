//! Lower dense indexed lets to disjoint slices. The constant prefix plus one
//! affine loop guarantees a single writer, even with zero tail iterations.
use super::hardware::Wire;
use super::*;

pub(super) struct Family {
    pub at: Span,
    prefix: Vec<(Span, Wire)>,
    tail: Option<Tail>,
}

struct Tail {
    at: Span,
    axis: String,
    count: String,
    value: Wire,
}

fn generated(binding: &Binding) -> Option<&Generate> {
    if let Binding::Generate(g) = binding {
        Some(g)
    } else {
        None
    }
}

fn item(binding: &Binding, at: Span) -> Result<(&Name, Option<&Expr>, &Expr)> {
    match binding {
        Binding::Let(name, e) => Ok((name, None, e)),
        _ => match generated(binding) {
            Some(Generate::Indexed(indices, Binding::Let(name, e))) if indices.len() == 1 => {
                Ok((name, Some(&indices[0]), e))
            }
            _ => Err(unsupported(at, "expected one plain or indexed let")),
        },
    }
}

fn offset(e: &Expr, axis: Option<&str>) -> Option<usize> {
    match (&e.kind, axis) {
        (ExprKind::Number(n), None) => n.parse().ok(),
        (ExprKind::Ref(name), Some(i)) if name == i => Some(0),
        (ExprKind::Binary(op, a, b), Some(i))
            if op == "+" && matches!(&a.kind,ExprKind::Ref(name) if name==i) =>
        {
            offset(b, None)
        }
        _ => None,
    }
}

impl Emitter {
    fn declare(&mut self, name: &Name, value: Wire) -> Result<()> {
        if value.kind == Kind::Natural || self.signals.contains_key(&name.text) {
            return Err(unsupported(name.at, "expected a unique hardware binding"));
        }
        self.body.push((
            name.at,
            format!(
                "  wire {}{} = {};",
                value.kind.range(),
                ident(&name.text),
                value.sv
            ),
        ));
        self.signals.insert(name.text.clone(), value.kind);
        Ok(())
    }

    fn append(&mut self, name: &Name, index: &Expr, value: Wire) -> Result<()> {
        let family = self
            .families
            .entry(name.text.clone())
            .or_insert_with(|| Family {
                at: name.at,
                prefix: vec![],
                tail: None,
            });
        let position = offset(index, self.axis.as_ref().map(|(axis, _)| axis.as_str()));
        if position != Some(family.prefix.len())
            || family.tail.is_some()
            || value.kind == Kind::Natural
        {
            return Err(unsupported(
                index.at,
                "expected dense indexed lets followed by at most one consecutive loop",
            ));
        }
        if let Some((axis, count)) = &self.axis {
            family.tail = Some(Tail {
                at: name.at,
                axis: axis.clone(),
                count: count.clone(),
                value,
            });
        } else {
            family.prefix.push((name.at, value));
        }
        Ok(())
    }

    fn collect(&mut self, name: &Name, array: &Expr, family: &Expr) -> Result<()> {
        let (ExprKind::Ref(target), ExprKind::Ref(base)) = (&array.kind, &family.kind) else {
            return Err(unsupported(
                array.at,
                "expected array type and indexed family",
            ));
        };
        let Array {
            element,
            count,
            packed,
        } = self
            .arrays
            .get(target)
            .cloned()
            .ok_or_else(|| unsupported(array.at, "expected known array layout"))?;
        let items = self
            .families
            .remove(base)
            .ok_or_else(|| unsupported(family.at, "expected a complete generated family"))?;
        let n = items.prefix.len();
        let tail = items.tail.as_ref().map_or("0", |t| t.count.as_str());
        self.require(
            family.at,
            "SHAPE",
            format!("{count} <= 65536 && {count} == {n} + {tail}"),
        );
        let out = ident(&name.text);
        self.body
            .push((name.at, format!("  wire {}{out};", packed.range())));
        let w = element.width();
        for (i, (at, value)) in items.prefix.into_iter().enumerate() {
            let value = self.fit(value, &element, at)?;
            self.body
                .push((at, format!("  assign {out}[{i} * {w} +: {w}] = {value};")));
        }
        if let Some(Tail {
            at,
            axis,
            count,
            value,
        }) = items.tail
        {
            let before = self.checks.len();
            let value = self.fit(value, &element, at)?;
            self.conditional(before, &format!("{count} > 0"));
            let var = ident(&axis);
            let control = format!("genvar {var} = 0; {var} < {count}; {var} = {var} + 1");
            self.body
                .push((at, format!("  for ({control}) begin : xumi$family${base}")));
            self.body.push((
                at,
                format!("    assign {out}[({var} + {n}) * {w} +: {w}] = {value};"),
            ));
            self.body.push((at, "  end".into()));
        }
        self.signals.insert(name.text.clone(), packed);
        Ok(())
    }

    // Conditions on inactive branches (for example a subscript in a zero
    // length loop) must not become additional module-level preconditions.
    fn conditional(&mut self, start: usize, test: &str) {
        for check in &mut self.checks[start..] {
            check.condition = format!("!({test}) || ({})", check.condition);
        }
    }

    fn choice(&mut self, guard: &Expr, yes: &[Binding], no: &[Binding]) -> Result<()> {
        let at = guard.at;
        let ([yes], [no]) = (yes, no) else {
            return Err(unsupported(
                at,
                "static alternatives must each define one value",
            ));
        };
        let (name, idx, a) = item(yes, at)?;
        let (other, idx_b, b) = item(no, at)?;
        if name.text != other.text || idx.map(ToString::to_string) != idx_b.map(ToString::to_string)
        {
            return Err(unsupported(
                at,
                "static alternatives need matching destinations",
            ));
        }
        let test = self.condition(guard)?;
        let start = self.checks.len();
        let left = self.expr(a, None)?;
        self.conditional(start, &test);
        let start = self.checks.len();
        let right = self.expr(b, None)?;
        self.conditional(start, &format!("!({test})"));
        if left.kind != right.kind {
            return Err(unsupported(
                at,
                "static alternatives need the same symbolic type",
            ));
        }
        let value = Wire {
            kind: left.kind,
            sv: format!("({test} ? {} : {})", left.sv, right.sv),
        };
        if let Some(index) = idx {
            self.append(name, index, value)
        } else {
            self.declare(name, value)
        }
    }

    pub(super) fn binding(&mut self, b: &Binding) -> Result<()> {
        match b {
            Binding::Let(name, e) => {
                if let ExprKind::Call(call, args) = &e.kind {
                    if let ("array_collect", [target, family]) = (call.as_str(), args.as_slice()) {
                        return self.collect(name, target, family);
                    }
                }
                let value = self.expr(e, None)?;
                self.declare(name, value)
            }
            #[cfg(feature = "local-types")]
            Binding::TypedLet(name, ty, e) => {
                let kind = self.ty(ty)?;
                let sv = self.operand(e, &kind)?;
                self.declare(name, Wire { kind, sv })
            }
            Binding::Generate(g) => match &**g {
                Generate::For(axis, expr, body) => {
                    let [one] = body.as_slice() else {
                        return Err(unsupported(
                            axis.at,
                            "expected one indexed let per iteration",
                        ));
                    };
                    if !matches!(generated(one), Some(Generate::Indexed(..)))
                        || self.signals.contains_key(&axis.text)
                        || self.constants.contains_key(&axis.text)
                    {
                        return Err(unsupported(
                            axis.at,
                            "expected an indexed let with an unshadowed axis",
                        ));
                    }
                    let n = self.natural(expr)?;
                    self.require(expr.at, "ITERATIONS", format!("{n} <= 65536"));
                    let count = self.named_local(
                        expr.at,
                        "repeat",
                        format!("({n} <= 65536 ? 32'({n}) : 0)"),
                    );
                    self.axis = Some((axis.text.clone(), count.clone()));
                    let start = self.checks.len();
                    self.binding(one)?;
                    self.conditional(start, &format!("{count} > 0"));
                    self.axis = None;
                    Ok(())
                }
                Generate::If(test, yes, no) => self.choice(test, yes, no),
                Generate::Indexed(index, _) => {
                    let (name, _, expr) = item(b, index[0].at)?;
                    let value = self.expr(expr, None)?;
                    self.append(name, &index[0], value)
                }
            },
            Binding::Equations { .. } => Ok(()),
            Binding::Instance(i) => Err(unsupported(
                i.name.at,
                "instance needs hierarchical specialization",
            )),
            Binding::Read(r) => Err(unsupported(r.at, "read port needs memory specialization")),
            #[cfg(feature = "interfaces")]
            Binding::Connect(pair) => Err(unsupported(
                pair.0.port.at,
                "connect needs interface expansion",
            )),
        }
    }
}

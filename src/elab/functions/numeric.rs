//! Width-changing operations in a template form a second, tiny DAG. Operands
//! are indices of type formals or earlier results, not sampled bit widths.
//! Arithmetic never acts on the dummy bit used by a checked opaque body.
use super::*;
use crate::ir::Bin;
use expr::Value;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum Shape {
    Carry(usize),
    Product(usize, usize),
}

#[derive(Default)]
pub(super) struct Results {
    rules: Vec<(Shape, Span)>,
    layouts: BTreeMap<Shape, SharedLayout>,
}

impl Functions {
    pub(super) fn number(&self, l: &Layout) -> Option<(usize, &'static str)> {
        let (slot, bound) = self.scope.get(&l.name)?;
        let kind = match bound.as_ref()?.text.as_str() {
            "int" => "int",
            "uint" => "uint",
            "sint" => "sint",
            _ => return None,
        };
        Some((*slot, kind))
    }

    fn register_shape(&mut self, rule: Shape, kind: &str, at: Span) -> Result<SharedLayout> {
        if let Some(l) = self.results.layouts.get(&rule) {
            return Ok(l.clone());
        }
        let slot = self.scope.len();
        let name = format!("$int{slot}");
        let layout = Arc::new(Layout {
            name: name.clone(),
            width: 1,
            depth: 0,
            size: 0,
            body: LayoutBody::Parameter(Layout::word(Type::Bit, at)?),
        });
        self.scope.insert(
            name,
            (
                slot,
                Some(Name {
                    text: kind.into(),
                    at,
                }),
            ),
        );
        self.results.rules.push((rule, at));
        self.results.layouts.insert(rule, layout.clone());
        Ok(layout)
    }

    pub(super) fn take_rules(&mut self) -> Vec<(Shape, Span)> {
        let results = mem::take(&mut self.results);
        if !results.rules.is_empty() {
            let formals = self.scope.len() - results.rules.len();
            self.scope.retain(|_, (index, _)| *index < formals);
        }
        results.rules
    }

    fn product_shape(&mut self, a: &Layout, b: &Layout, at: Span) -> Result<SharedLayout> {
        let mismatch = || {
            Error::new(
                at,
                "E_TYPE",
                "mul requires two uint or two sint operands; convert explicitly",
            )
        };
        match (&a.body, &b.body) {
            (LayoutBody::Word(Type::Uint(aw)), LayoutBody::Word(Type::Uint(bw))) => {
                Layout::word(Type::Uint(aw + bw), at)
            }
            (LayoutBody::Word(Type::Sint(aw)), LayoutBody::Word(Type::Sint(bw))) => {
                Layout::word(Type::Sint(aw + bw), at)
            }
            _ => {
                let (i, ka) = self.number(a).ok_or_else(mismatch)?;
                let (j, kb) = self.number(b).ok_or_else(mismatch)?;
                let kind = match (ka, kb) {
                    ("int", k) | (k, "int") => k,
                    (x, y) if x == y => x,
                    _ => return Err(mismatch()),
                };
                self.register_shape(Shape::Product(i.min(j), i.max(j)), kind, at)
            }
        }
    }

    pub(super) fn resolve_widths(
        &mut self,
        body: &Template,
        types: &mut Vec<SharedLayout>,
    ) -> Result<()> {
        for &(rule, at) in &body.rules {
            // A module formal has a real, checked scalar binding. Keep
            // its identity on whole-value returns, but derive arithmetic
            // result widths from that binding, never the dummy template.
            let scalar = |i: usize| match &types[i].body {
                LayoutBody::Parameter(actual) if !self.scope.contains_key(&types[i].name) => actual,
                _ => &types[i],
            };
            let layout = match rule {
                Shape::Carry(i) => {
                    let l = scalar(i);
                    match l.body {
                        LayoutBody::Word(Type::Uint(n)) => Layout::word(Type::Uint(n + 1), at)?,
                        LayoutBody::Word(Type::Sint(n)) => Layout::word(Type::Sint(n + 1), at)?,
                        _ => {
                            let (j, kind) = self.number(l).ok_or_else(|| data::need_pack(at, l))?;
                            self.register_shape(Shape::Carry(j), kind, at)?
                        }
                    }
                }
                Shape::Product(i, j) => self.product_shape(scalar(i), scalar(j), at)?,
            };
            types.push(layout);
        }
        Ok(())
    }
}

impl Builder {
    pub(super) fn specialize_numeric(
        &mut self,
        op: Bin,
        a: Id,
        b: Id,
        layout: &Layout,
        at: Span,
    ) -> Result<Option<Id>> {
        let token = match op {
            Bin::AddWide => "+&",
            Bin::UMul => {
                let kind = match layout.carrier() {
                    Type::Sint(_) => Bin::SMul,
                    _ => return Ok(None),
                };
                let width = expr::signed_width(
                    self.design.nodes[a].ty.width(),
                    self.design.nodes[b].ty.width(),
                    at,
                )?;
                return Ok(Some(self.node(at, width, Op::Binary(kind, a, b))));
            }
            Bin::Lt => "<",
            Bin::Le => "<=",
            Bin::Gt => ">",
            Bin::Ge => ">=",
            _ => return Ok(None),
        };
        if !matches!(layout.carrier(), Type::Sint(_)) {
            return Ok(None);
        }
        let first = self.design.nodes.len();
        let id = self
            .binary(at, token, Value::Hardware(a), Value::Hardware(b))?
            .node(at)?;
        self.functions.charge(self.design.nodes.len() - first, at)?;
        Ok(Some(id))
    }

    pub(in crate::elab) fn numeric_binary(
        &mut self,
        at: Span,
        op: &str,
        a: Id,
        b: Id,
        l: SharedLayout,
    ) -> Result<Value> {
        let (slot, kind) = self
            .functions
            .number(&l)
            .ok_or_else(|| data::need_pack(at, &l))?;
        let bin = match op {
            "+%" => Bin::AddWrap,
            "-%" => Bin::SubWrap,
            "+&" => Bin::AddWide,
            "&" => Bin::And,
            "|" => Bin::Or,
            "^" => Bin::Xor,
            "<" => Bin::Lt,
            "<=" => Bin::Le,
            ">" => Bin::Gt,
            ">=" => Bin::Ge,
            _ => return Err(data::need_pack(at, &l)),
        };
        let id = self.node(at, Type::Bit, Op::Binary(bin, a, b));
        match bin {
            Bin::Lt | Bin::Le | Bin::Gt | Bin::Ge => Ok(Value::Hardware(id)),
            Bin::AddWide => {
                let result = self
                    .functions
                    .register_shape(Shape::Carry(slot), kind, at)?;
                Ok(Value::Packed(id, result))
            }
            _ => Ok(Value::Packed(id, l)),
        }
    }

    #[cfg(feature = "full-product")]
    pub(in crate::elab) fn numeric_product(
        &mut self,
        a: &Expr,
        b: &Expr,
        at: Span,
    ) -> Result<Value> {
        let mut input = |e: &Expr| -> Result<_> {
            Ok(match self.expr(e, None)? {
                Value::Packed(id, l) => (id, l),
                Value::Hardware(id) => (id, Layout::word(self.design.nodes[id].ty, e.at)?),
                _ => return Err(Error::new(e.at, "E_TYPE", "mul requires typed inputs")),
            })
        };
        let (a, left) = input(a)?;
        let (b, right) = input(b)?;
        let result = self.functions.product_shape(&left, &right, at)?;
        let kind = if matches!(result.carrier(), Type::Sint(_)) {
            Bin::SMul
        } else {
            Bin::UMul
        };
        let id = self.node(at, result.carrier(), Op::Binary(kind, a, b));
        if matches!(result.body, LayoutBody::Word(_)) {
            Ok(Value::Hardware(id))
        } else {
            Ok(Value::Packed(id, result))
        }
    }
}

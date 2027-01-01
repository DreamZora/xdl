//! Distinguish unsized constants, bits, words and nominal packed arrays.
//! Every implicit SV conversion at a hardware boundary is either checked
//! at elaboration or rejected here, including in non-default branches.
use super::*;

#[derive(Clone)]
pub(super) struct Array {
    pub element: Kind,
    pub count: String,
    pub packed: Kind,
}

#[derive(Clone, PartialEq)]
pub(super) enum Kind {
    Natural,
    Bit,
    Uint(String),
    Array(String, String),
}

impl Kind {
    pub fn width(&self) -> &str {
        match self {
            Self::Natural => unreachable!("only hardware values have widths"),
            Self::Bit => "1",
            Self::Uint(w) | Self::Array(_, w) => w,
        }
    }

    pub fn range(&self) -> String {
        if self == &Self::Bit {
            String::new()
        } else {
            format!("[{}-1:0] ", self.width())
        }
    }
}

pub(super) struct Wire {
    pub kind: Kind,
    pub sv: String,
}

impl Emitter {
    pub(super) fn ty(&mut self, t: &Type) -> Result<Kind> {
        match t {
            Type::Bit => Ok(Kind::Bit),
            Type::Uint(e) => {
                let n = self.natural(e)?;
                Ok(Kind::Uint(self.dimension(e.at, n, i32::MAX as u32)))
            }
            Type::Named(name) => self
                .arrays
                .get(&name.text)
                .map(|array| array.packed.clone())
                .ok_or_else(|| unsupported(name.at, "unknown packed array")),
            Type::Sint(e) => Err(unsupported(
                e.at,
                "signed expressions need explicit signed lowering",
            )),
            Type::Clock | Type::Reset => unreachable!("control ports are separate from data"),
        }
    }

    pub(super) fn array(&mut self, name: &Name, array: &syntax::ArrayDecl) -> Result<()> {
        let [count] = array.shape.as_slice() else {
            return Err(unsupported(
                name.at,
                "only one-dimensional packed arrays are exported",
            ));
        };
        let element = self.ty(&array.element)?;
        if matches!(element, Kind::Array(..)) {
            return Err(unsupported(
                name.at,
                "nested array layouts require specialization",
            ));
        }
        let count = self.natural(count)?;
        let count = self.dimension(name.at, count, 1 << 20);
        // Both dimensions have been checked before forming the full product.
        let bits = self.local(name.at, format!("(64'({count}) * {})", element.width()));
        let width = self.dimension(name.at, bits, 1 << 20);
        self.arrays.insert(
            name.text.clone(),
            Array {
                count,
                element,
                packed: Kind::Array(name.text.clone(), width),
            },
        );
        Ok(())
    }

    pub(super) fn fit(&mut self, value: Wire, target: &Kind, at: Span) -> Result<String> {
        if &value.kind == target {
            return Ok(value.sv);
        }
        match (&value.kind, target) {
            (Kind::Natural, Kind::Bit | Kind::Uint(_)) => {
                let w = target.width();
                let n = value.sv;
                if n == "1'd0" {
                    return Ok("'0".into());
                }
                if n != "1'd1" {
                    self.require(at, "CONSTANT_FIT", format!("({n} >> {w}) == 0"));
                }
                Ok(format!("{w}'({n})"))
            }
            (Kind::Uint(a), Kind::Uint(b)) => {
                self.require(at, "CONNECTION", format!("{a} == {b}"));
                Ok(value.sv)
            }
            _ => Err(unsupported(at, "incompatible symbolic data types")),
        }
    }

    pub(super) fn operand(&mut self, e: &Expr, kind: &Kind) -> Result<String> {
        let value = self.expr(e, Some(kind))?;
        self.fit(value, kind, e.at)
    }

    fn pair(
        &mut self,
        a: &Expr,
        b: &Expr,
        hint: Option<&Kind>,
        at: Span,
    ) -> Result<(String, String, Kind)> {
        let left = self.expr(a, hint)?;
        let right = self.expr(b, hint)?;
        let kind = match (&left.kind, &right.kind) {
            (Kind::Natural, Kind::Natural) => hint
                .cloned()
                .ok_or_else(|| unsupported(at, "expected a hardware operand"))?,
            (Kind::Natural, k) | (k, _) => k.clone(),
        };
        let l = self.fit(left, &kind, a.at)?;
        let r = self.fit(right, &kind, b.at)?;
        Ok((l, r, kind))
    }

    pub(super) fn expr(&mut self, e: &Expr, hint: Option<&Kind>) -> Result<Wire> {
        let at = e.at;
        let (sv, kind) = match &e.kind {
            ExprKind::Ref(name) if self.signals.contains_key(name) => {
                if name
                    .split_once('.')
                    .is_some_and(|(instance, _)| self.pending.contains(instance))
                {
                    return Err(unsupported(at, "cannot prove feedback through static generation; connect each instance before using its outputs"));
                }
                (
                    hierarchy::signal(name).into_owned(),
                    self.signals[name].clone(),
                )
            }
            ExprKind::Ref(name) if name.ends_with(".zero") => {
                let array = self
                    .arrays
                    .get(name.trim_end_matches(".zero"))
                    .ok_or_else(|| unsupported(at, "expected array.zero"))?;
                ("'0".into(), array.packed.clone())
            }
            ExprKind::Mux(test, yes, no) => {
                let c = self.operand(test, &Kind::Bit)?;
                let (a, b, k) = self.pair(yes, no, hint, at)?;
                (format!("({c} ? {a} : {b})"), k)
            }
            ExprKind::Not(x) => (format!("(!{})", self.operand(x, &Kind::Bit)?), Kind::Bit),
            ExprKind::Call(name, args) if name == "cat" && args.len() == 2 => {
                let a = self.expr(&args[0], None)?;
                let b = self.expr(&args[1], None)?;
                if !matches!(a.kind, Kind::Bit | Kind::Uint(_))
                    || !matches!(b.kind, Kind::Bit | Kind::Uint(_))
                {
                    return Err(unsupported(at, "cat requires bit or uint operands"));
                }
                let mut widths = [a.kind.width(), b.kind.width()];
                widths.sort();
                let w = self.local(at, format!("(64'({}) + {})", widths[0], widths[1]));
                (format!("{{{}, {}}}", a.sv, b.sv), Kind::Uint(w))
            }
            ExprKind::Call(name, args) if name == syntax::INDEXED && args.len() == 2 => {
                return self.read(at, &args[0], &args[1])
            }
            ExprKind::Binary(op, left, right) if !matches!(op.as_str(), "+" | "-" | "*" | "/") => {
                let (a, b, k) = self.pair(left, right, None, at)?;
                let (symbol, kind) = match op.as_str() {
                    "==" | "!=" => (op.as_str(), Kind::Bit),
                    "<" | "<=" | ">" | ">=" if !matches!(k, Kind::Array(..)) => {
                        (op.as_str(), Kind::Bit)
                    }
                    "&" | "|" | "^" if !matches!(k, Kind::Array(..)) => (op.as_str(), k),
                    "+%" | "-%" if matches!(k, Kind::Uint(_)) => {
                        let op = if op == "+%" { "+" } else { "-" };
                        // Self-size wrapping subexpressions before a comparison
                        // or a later concatenation can lift their context.
                        return Ok(Wire {
                            sv: format!("{}'({a} {op} {b})", k.width()),
                            kind: k,
                        });
                    }
                    "+&" if matches!(k, Kind::Uint(_)) => {
                        let w = self.local(at, format!("({} + 64'd1)", k.width()));
                        return Ok(Wire {
                            sv: format!("({{1'b0, {a}}} + {{1'b0, {b}}})"),
                            kind: Kind::Uint(w),
                        });
                    }
                    _ => return Err(unsupported(at, "unsupported symbolic binary operation")),
                };
                (format!("({a} {symbol} {b})"), kind)
            }
            _ => (self.natural(e)?, Kind::Natural),
        };
        Ok(Wire { kind, sv })
    }

    fn read(&mut self, at: Span, base: &Expr, index: &Expr) -> Result<Wire> {
        let ExprKind::Ref(name) = &base.kind else {
            return Err(unsupported(at, "expected an array signal"));
        };
        let Some(Kind::Array(layout, _)) = self.signals.get(name) else {
            return Err(unsupported(at, "expected an array signal"));
        };
        let Array { element, count, .. } = self.arrays[layout].clone();
        let offset = if let Some((axis, n)) = self
            .axis
            .clone()
            .filter(|(axis, _)| matches!(&index.kind,ExprKind::Ref(i) if i==axis))
        {
            self.require(index.at, "INDEX", format!("{n} <= {count}"));
            ident(&axis).into_owned()
        } else {
            let i = self.natural(index)?;
            self.require(index.at, "INDEX", format!("{i} < {count}"));
            self.named_local(index.at, "index", format!("({i} < {count} ? 32'({i}) : 0)"))
        };
        let w = element.width();
        Ok(Wire {
            sv: format!("{}[({offset}) * {w} +: {w}]", ident(name)),
            kind: element,
        })
    }
}

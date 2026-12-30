//! Resolve names and types even in unused functions and untaken branches.
use super::*;
use crate::syntax::ConstFunction;
use ConstType::{Bool, Nat};

pub(super) fn comparison(op: &str) -> bool {
    matches!(op, "==" | "!=" | "<" | "<=" | ">" | ">=")
}

pub(super) fn arity(name: &str, want: usize, got: usize, at: Span) -> Result<()> {
    if want != got {
        return Err(Error::new(
            at,
            "E_CALL",
            format!("{name} expects {want} arguments, got {got}"),
        ));
    }
    Ok(())
}

pub(super) fn kind(actual: ConstType, boolean: bool, at: Span) -> Result<()> {
    if (actual == Bool) != boolean {
        let (want, got) = if boolean {
            ("bool", "natural number")
        } else {
            ("natural number", "bool")
        };
        return Err(Error::new(
            at,
            "E_CONST",
            format!("expected a compile-time {want}, got {got}"),
        ));
    }
    Ok(())
}

pub(super) fn compile(m: &Module, names: &BTreeSet<String>) -> Result<Plan> {
    let decls = &m.const_functions;
    let ids = decls
        .iter()
        .enumerate()
        .map(|(i, f)| (f.name.text.clone(), i))
        .collect();
    let mut functions = Vec::with_capacity(decls.len());
    for f in decls {
        if matches!(
            f.name.text.as_str(),
            "shl" | "shr" | "sar" | "repeat" | "umul" | "smul" | "pack" | "enum_valid"
        ) {
            return Err(Error::new(
                f.name.at,
                "E_NAME",
                format!("{} is a hardware builtin", f.name.text),
            ));
        }
        let mut body = Body {
            decls,
            ids: &ids,
            names,
            locals: BTreeMap::new(),
            code: Vec::new(),
        };
        for (name, ty) in &f.inputs {
            body.bind(name, *ty)?;
        }
        for (name, expr) in &f.locals {
            let ty = body.expr(expr)?;
            body.bind(name, ty)?;
        }
        let result = body.expr(&f.result)?;
        kind(result, f.output == Bool, f.result.at)?;
        functions.push(Function {
            name: f.name.clone(),
            inputs: f.inputs.clone(),
            output: f.output,
            code: body.code,
        });
    }
    let edges = |i: usize| {
        functions[i].code.iter().filter_map(|(_, op)| match op {
            Instruction::Call(id) => Some(*id),
            _ => None,
        })
    };
    let order = crate::ir::dependency_order(functions.len(), |i, stack| stack.extend(edges(i)))
        .map_err(|cycle| {
            let path = cycle
                .iter()
                .map(|&i| functions[i].name.text.as_str())
                .collect::<Vec<_>>()
                .join(" -> ");
            Error::new(
                functions[cycle[0]].name.at,
                "E_CONST_CYCLE",
                format!("recursive const fn: {path}"),
            )
        })?;
    // Check the complete call graph before using the native stack for calls.
    let mut depths = vec![0; functions.len()];
    for id in order {
        let depth = 1 + edges(id).map(|child| depths[child]).max().unwrap_or(0);
        if depth > 64 {
            return Err(Error::new(
                functions[id].name.at,
                "E_LIMIT",
                "const fn chain exceeds 64 calls",
            ));
        }
        depths[id] = depth;
    }
    Ok(Plan { ids, functions })
}

struct Body<'a> {
    decls: &'a [ConstFunction],
    ids: &'a BTreeMap<String, usize>,
    names: &'a BTreeSet<String>,
    locals: BTreeMap<&'a str, (usize, ConstType)>,
    code: Vec<(Span, Instruction)>,
}

impl<'a> Body<'a> {
    fn bind(&mut self, n: &'a Name, ty: ConstType) -> Result<()> {
        if self
            .locals
            .insert(&n.text, (self.locals.len(), ty))
            .is_some()
        {
            return Err(Error::new(
                n.at,
                "E_DUP",
                format!("duplicate const fn binding {}", n.text),
            ));
        }
        Ok(())
    }

    fn number(&mut self, e: &Expr) -> Result<()> {
        kind(self.expr(e)?, false, e.at)
    }

    fn expr(&mut self, e: &Expr) -> Result<ConstType> {
        use Instruction::*;
        let at = e.at;
        let invalid = || {
            Error::new(
                at,
                "E_CONST",
                "const fn accepts only its arguments, locals and compile-time operations",
            )
        };
        let (op, ty) = match &e.kind {
            ExprKind::Number(raw) => (Literal(limits::literal(raw, at)?), Nat),
            ExprKind::Ref(name) => {
                if let Some(&(i, ty)) = self.locals.get(name.as_str()) {
                    (Load(i), ty)
                } else if let Ok(v) = name.parse::<bool>() {
                    (Literal(v.into()), Bool)
                } else {
                    let message =
                        format!("unknown const fn local {name}; pass it as an explicit parameter");
                    return Err(Error::new(at, "E_CONST", message));
                }
            }
            #[cfg(feature = "named-data")]
            ExprKind::WordArgument(_) => return Err(invalid()),
            #[cfg(all(feature = "pure-functions", feature = "named-data"))]
            ExprKind::GenericCall(..) => return Err(invalid()),
            ExprKind::PackedWidth(ty) => match ty.as_ref() {
                syntax::Type::Bit => (Literal(1u32.into()), Nat),
                syntax::Type::Uint(w) | syntax::Type::Sint(w) => {
                    self.number(w)?;
                    (
                        Width {
                            signed: matches!(ty.as_ref(), syntax::Type::Sint(_)),
                        },
                        Nat,
                    )
                }
                _ => return Err(invalid()),
            },
            ExprKind::Binary(op, a, b) => {
                let left = self.expr(a)?;
                if left == Bool && matches!(op.as_str(), "==" | "!=") {
                    kind(self.expr(b)?, true, b.at)?;
                } else {
                    kind(left, false, a.at)?;
                    self.number(b)?;
                }
                if comparison(op) {
                    (Compare(op.clone()), Bool)
                } else if expr::natural_operator(op) {
                    (Arithmetic(super::Arithmetic::from_token(op).unwrap()), Nat)
                } else {
                    return Err(invalid());
                }
            }
            ExprKind::Not(v) => {
                kind(self.expr(v)?, true, v.at)?;
                (Not, Bool)
            }
            ExprKind::Mux(c, yes, no) => {
                kind(self.expr(c)?, true, c.at)?;
                let branch = self.code.len();
                self.code.push((at, Branch(0)));
                let yes_ty = self.expr(yes)?;
                let jump = self.code.len();
                self.code.push((at, Jump(0)));
                self.code[branch].1 = Branch(self.code.len());
                let no_ty = self.expr(no)?;
                kind(no_ty, yes_ty == Bool, no.at)?;
                self.code[jump].1 = Jump(self.code.len());
                return Ok(if yes_ty == Bool { Bool } else { Nat });
            }
            ExprKind::Call(name, args) => {
                if let Some(&id) = self.ids.get(name) {
                    let target = &self.decls[id];
                    arity(name, target.inputs.len(), args.len(), at)?;
                    for (arg, (_, want)) in args.iter().zip(&target.inputs) {
                        kind(self.expr(arg)?, *want == Bool, arg.at)?;
                    }
                    (Call(id), target.output)
                } else if syntax::list_builtin(name) {
                    return Err(Error::new(at, "E_CONST", "const fn cannot capture a constant list; pass the projected number instead"));
                } else if self.names.contains(name)
                    || matches!(
                        name.as_str(),
                        "cat"
                            | "bit_at"
                            | "slice"
                            | "shl"
                            | "shr"
                            | "sar"
                            | "repeat"
                            | "umul"
                            | "smul"
                            | "pack"
                            | "unpack"
                            | "enum_valid"
                    )
                {
                    return Err(invalid());
                } else if matches!(name.as_str(), "$uint_bits" | "$bits" | "bits") {
                    arity(name, 1, args.len(), at)?;
                    self.number(&args[0])?;
                    (Bits, Nat)
                } else if let Some(op) = super::Arithmetic::from_token(name) {
                    arity(name, 2, args.len(), at)?;
                    self.number(&args[0])?;
                    self.number(&args[1])?;
                    (Arithmetic(op), Nat)
                } else {
                    return Err(Error::new(
                        at,
                        "E_CALL",
                        format!("expected a const fn, got {name}"),
                    ));
                }
            }
        };
        self.code.push((at, op));
        Ok(ty)
    }
}

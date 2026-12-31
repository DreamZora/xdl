//! A const function has no clock, hardware nodes or implicit environment.
//! Validate every declaration once and flatten nested expressions before use.
mod check;
mod limits;
pub(super) use limits::{display, literal};

use super::*;
use crate::syntax::{ConstType, ExprKind};
use std::{
    cell::RefCell,
    rc::Rc,
    sync::{Arc, OnceLock},
};

pub(crate) use limits::{Cost, Meter};

#[derive(Debug, Clone, Copy)]
pub(super) enum Arithmetic {
    Add,
    Sub,
    Mul,
    Exact,
    Floor,
    Ceil,
}

impl Arithmetic {
    pub(super) fn from_token(token: &str) -> Option<Self> {
        Some(match token {
            "+" => Self::Add,
            "-" => Self::Sub,
            "*" => Self::Mul,
            "/" | "exact_div" => Self::Exact,
            "$floor_div" => Self::Floor,
            "$ceil_div" => Self::Ceil,
            _ => return None,
        })
    }
}

#[derive(Debug)]
enum Instruction {
    Literal(BigUint),
    Load(usize),
    Arithmetic(Arithmetic),
    Compare(String),
    Bits,
    Width { signed: bool },
    Not,
    Branch(usize),
    Jump(usize),
    Call(usize),
}

#[derive(Debug)]
struct Function {
    name: Name,
    inputs: Vec<(Name, ConstType)>,
    output: ConstType,
    code: Vec<(Span, Instruction)>,
}

// The lifetime of this table is one compilation of one source snapshot.
// An entry owns its function IDs and cannot be reused after an overlay edit.
#[derive(Default)]
pub(crate) struct Programs(BTreeMap<String, Rc<Program>>);

// Instructions depend only on the parsed source and its lexical scope.
// The source may share these across replays, but never the result cache.
#[derive(Debug)]
pub(crate) struct Plan {
    ids: BTreeMap<String, usize>,
    functions: Vec<Function>,
}

pub(crate) type Checked = OnceLock<Arc<Plan>>;

pub(super) struct Program {
    plan: Arc<Plan>,
    memo: RefCell<Memo>,
}

#[derive(Default)]
struct Memo {
    entries: BTreeMap<(usize, Vec<BigUint>), (BigUint, Cost)>,
    bytes: u64,
}

impl Programs {
    pub(super) fn for_module(
        &mut self,
        m: &Module,
        builder: &mut Builder,
        checked: &Checked,
    ) -> Result<()> {
        if m.const_functions.is_empty() {
            return Ok(());
        }
        for f in &m.const_functions {
            builder.declare(&f.name)?;
            if !builder.callables.insert(f.name.text.clone()) {
                return Err(Error::new(
                    f.name.at,
                    "E_DUP",
                    format!("duplicate callable {}", f.name.text),
                ));
            }
        }
        let name = &m.name.text;
        if !self.0.contains_key(name) {
            let plan = match checked.get() {
                Some(plan) => Arc::clone(plan),
                None => {
                    let code = check::compile(m, &builder.callables)?;
                    Arc::clone(checked.get_or_init(|| Arc::new(code)))
                }
            };
            self.0.insert(
                name.clone(),
                Rc::new(Program {
                    plan,
                    memo: RefCell::default(),
                }),
            );
        }
        builder.program = Some(Rc::clone(&self.0[name]));
        Ok(())
    }
}

impl Builder {
    pub(super) fn const_id(&self, name: &str) -> Option<usize> {
        self.program.as_ref()?.plan.ids.get(name).copied()
    }

    pub(super) fn const_invoke(
        &self,
        id: usize,
        args: &[Expr],
        at: Span,
        boolean: bool,
    ) -> Result<BigUint> {
        let program = self.program.as_ref().expect("resolved const function");
        let f = &program.plan.functions[id];
        check::arity(&f.name.text, f.inputs.len(), args.len(), at)?;
        check::kind(f.output, boolean, at)?;
        let mut values = Vec::with_capacity(args.len());
        for (arg, (_, kind)) in args.iter().zip(&f.inputs) {
            let n = if *kind == ConstType::Bool {
                self.static_condition(arg)?.into()
            } else {
                self.natural(arg)?
            };
            values.push(n);
        }
        program.run(id, values, &self.meter, at)
    }

    // Resolve a mapper once, then use the same checked program, accounting
    // and memoization as a scalar call. No decimal round trip for wide values.
    pub(super) fn mapper(&self, arg: &Expr) -> Result<impl Fn(BigUint) -> Result<BigUint> + '_> {
        let at = arg.at;
        let missing = || Error::new(at, "E_CONST", "$map expects a unary const fn name");
        let ExprKind::Ref(name) = &arg.kind else {
            return Err(missing());
        };
        let id = self.const_id(name).ok_or_else(missing)?;
        let program = self.program.as_ref().expect("resolved const function");
        let f = &program.plan.functions[id];
        check::arity(name, f.inputs.len(), 1, at)?;
        check::kind(f.inputs[0].1, false, at)?;
        check::kind(f.output, false, at)?;
        Ok(move |n| program.run(id, vec![n], &self.meter, at))
    }

    // Value arguments are evaluated in the caller before entering a child.
    // A numeric constant named true or false must keep its original meaning.
    fn bool_value(&self, name: &str) -> Option<bool> {
        self.design.bool_parameters.get(name).copied().or_else(|| {
            if self.names.contains_key(name) {
                return None;
            }
            name.parse().ok()
        })
    }

    pub(super) fn is_condition(&self, e: &Expr) -> bool {
        match &e.kind {
            ExprKind::Ref(name) => self.bool_value(name).is_some(),
            ExprKind::Not(_) => true,
            ExprKind::Binary(op, _, _) => check::comparison(op),
            ExprKind::Call(name, _) => self.const_id(name).is_some_and(|id| {
                self.program.as_ref().unwrap().plan.functions[id].output == ConstType::Bool
            }),
            _ => false,
        }
    }

    pub(super) fn static_condition(&self, e: &Expr) -> Result<bool> {
        match &e.kind {
            ExprKind::Ref(name) => self.bool_value(name).ok_or_else(|| {
                Error::new(
                    e.at,
                    "E_CONST",
                    format!("expected a compile-time bool, got {name}"),
                )
            }),
            ExprKind::Call(name, args) if self.const_id(name).is_some() => {
                let id = self.const_id(name).unwrap();
                Ok(!self.const_invoke(id, args, e.at, true)?.is_zero())
            }
            ExprKind::Binary(op, a, b) if check::comparison(op) => {
                if self.is_condition(a) || self.is_condition(b) {
                    let equal = self.static_condition(a)? == self.static_condition(b)?;
                    match op.as_str() {
                        "==" => Ok(equal),
                        "!=" => Ok(!equal),
                        _ => Err(Error::new(e.at, "E_CONST", "bool only supports == and !=")),
                    }
                } else {
                    Ok(instances::compare(op, &self.natural(a)?, &self.natural(b)?))
                }
            }
            ExprKind::Not(v) => Ok(!self.static_condition(v)?),
            _ => Err(Error::new(e.at, "E_CONST", "expected a compile-time bool")),
        }
    }
}

impl Program {
    fn run(&self, id: usize, args: Vec<BigUint>, meter: &Meter, site: Span) -> Result<BigUint> {
        let f = &self.plan.functions[id];
        let key = (id, args);
        if let Some((value, cost)) = self.memo.borrow().entries.get(&key) {
            // Replay when close to the limit to recover the same first fault
            // and call chain as a cold evaluation.
            if meter.try_charge(*cost) {
                return Ok(value.clone());
            }
        }
        let before = meter.cost();
        let value = self.execute(f, &key.1, meter).map_err(|mut error| {
            use std::fmt::Write;
            let _ = write!(error.message, " in {}(", f.name.text);
            for (i, ((name, _), n)) in f.inputs.iter().zip(&key.1).take(8).enumerate() {
                if i != 0 {
                    error.message.push_str(", ");
                }
                let _ = write!(error.message, "{}={}", name.text, limits::display(n));
            }
            if key.1.len() > 8 {
                error.message.push_str(", ...");
            }
            let _ = write!(error.message, ") called at {}:{}", site.line, site.column);
            error
        })?;
        let mut memo = self.memo.borrow_mut();
        let bytes = key
            .1
            .iter()
            .chain([&value])
            .map(|n| 32 + n.bits().div_ceil(8))
            .sum::<u64>();
        if memo.entries.len() < 4096 && memo.bytes + bytes <= 1 << 20 {
            memo.bytes += bytes;
            memo.entries
                .insert(key, (value.clone(), meter.cost().since(before)));
        }
        Ok(value)
    }

    // Parameters and immutable locals occupy the bottom of the stack. Every
    // expression pushes exactly one result, including either arm of a branch.
    fn execute(&self, f: &Function, args: &[BigUint], meter: &Meter) -> Result<BigUint> {
        for ((name, ty), n) in f.inputs.iter().zip(args) {
            if *ty == ConstType::Pos && n.is_zero() {
                return Err(Error::new(
                    name.at,
                    "E_PARAM",
                    format!("expected positive {}, got 0", name.text),
                ));
            }
        }
        let mut stack = args.to_vec();
        let mut pc = 0;
        let mut result_at = f.name.at;
        while pc < f.code.len() {
            let (at, op) = &f.code[pc];
            pc += 1;
            meter.step(*at)?;
            let result = match op {
                Instruction::Literal(n) => n.clone(),
                Instruction::Load(slot) => stack[*slot].clone(),
                Instruction::Arithmetic(op) => {
                    let b = stack.pop().unwrap();
                    let a = stack.pop().unwrap();
                    meter.arithmetic(*op, a, b, *at)?
                }
                Instruction::Compare(op) => {
                    let right = stack.pop().unwrap();
                    let left = stack.pop().unwrap();
                    instances::compare(op, &left, &right).into()
                }
                Instruction::Bits => stack.pop().unwrap().bits().max(1).into(),
                Instruction::Width { signed } => {
                    let w = stack.pop().unwrap();
                    let Some(width) = w.to_usize().filter(|&width| width > 0) else {
                        let kind = if *signed { "sint" } else { "uint" };
                        return Err(Error::new(
                            *at,
                            "E_RANGE",
                            format!("invalid {kind} width in $packed_width"),
                        ));
                    };
                    if *signed {
                        expr::signed_width(width, 0, *at)?;
                    }
                    w
                }
                Instruction::Not => stack.pop().unwrap().is_zero().into(),
                Instruction::Branch(otherwise) => {
                    if stack.pop().unwrap().is_zero() {
                        pc = *otherwise;
                    }
                    continue;
                }
                Instruction::Jump(next) => {
                    pc = *next;
                    continue;
                }
                Instruction::Call(callee) => {
                    let n = self.plan.functions[*callee].inputs.len();
                    let values = stack.split_off(stack.len() - n);
                    self.run(*callee, values, meter, *at)?
                }
            };
            result_at = *at;
            meter.value(&result, *at)?;
            stack.push(result);
        }
        let result = stack.pop().unwrap();
        if f.output == ConstType::Pos && result.is_zero() {
            return Err(Error::new(
                result_at,
                "E_RANGE",
                "expected positive return value, got 0",
            ));
        }
        Ok(result)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_instructions_never_share_results_across_builds() {
        let source = "module T[N:pos=7, W:pos=f(N)](out q:uint[W]) {
            const fn f(n:nat)->pos { return $uint_bits(n) }
            drive q=N
        }";
        let m = syntax::parse(source).unwrap();
        let checked = Checked::new();
        let mut programs = Programs::default();
        let instantiate = |ps: &mut Programs, n: u32| {
            Builder::start_in(
                "t.xum",
                &m,
                &BTreeMap::from([("N".into(), n.into())]),
                #[cfg(feature = "named-data")]
                None,
                ps,
                &checked,
            )
            .unwrap()
        };
        let first = instantiate(&mut programs, 7);
        let second = instantiate(&mut programs, 7);
        let program = first.program.as_ref().unwrap();
        assert!(Rc::ptr_eq(program, second.program.as_ref().unwrap()));
        assert_eq!(first.meter.cost(), second.meter.cost());
        assert_eq!(program.memo.borrow().entries.len(), 1);
        let changed = instantiate(&mut Programs::default(), 8);
        let new_program = changed.program.unwrap();
        assert!(Arc::ptr_eq(&program.plan, &new_program.plan));
        assert!(!Rc::ptr_eq(program, &new_program));
        assert_eq!(new_program.memo.borrow().entries.len(), 1);
        assert_eq!(changed.design.parameters["W"], 4u32.into());
        assert_eq!(first.design.parameters["W"], 3u32.into());
    }
}

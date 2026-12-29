//! A const function has no clock, hardware nodes or implicit environment.
//! Validate every declaration once and flatten nested expressions before use.
mod check;
mod limits;
pub(super) use limits::literal;

use super::*;
use crate::syntax::{ConstType, ExprKind};
use std::{cell::RefCell, rc::Rc};

pub(crate) use limits::{Cost, Meter};

#[derive(Clone, Copy)]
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

enum Instruction {
    Literal(BigUint),
    Load(usize),
    Arithmetic(Arithmetic),
    Compare(String),
    Bits,
    Width,
    Not,
    Branch(usize),
    Jump(usize),
    Call(usize),
}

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

pub(super) struct Program {
    ids: BTreeMap<String, usize>,
    functions: Vec<Function>,
    memo: RefCell<Memo>,
}

#[derive(Default)]
struct Memo {
    entries: BTreeMap<(usize, Vec<BigUint>), (BigUint, Cost)>,
    bytes: u64,
}

impl Programs {
    pub(super) fn for_module(&mut self, m: &Module, builder: &mut Builder) -> Result<()> {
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
            let program = check::compile(m, &builder.callables)?;
            self.0.insert(name.clone(), Rc::new(program));
        }
        builder.program = Some(Rc::clone(&self.0[name]));
        Ok(())
    }
}

impl Builder {
    pub(super) fn const_id(&self, name: &str) -> Option<usize> {
        self.program.as_ref()?.ids.get(name).copied()
    }

    pub(super) fn const_invoke(
        &self,
        id: usize,
        args: &[Expr],
        at: Span,
        boolean: bool,
    ) -> Result<BigUint> {
        let program = self.program.as_ref().expect("resolved const function");
        let f = &program.functions[id];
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

    pub(super) fn static_condition(&self, e: &Expr) -> Result<bool> {
        match &e.kind {
            ExprKind::Call(name, args) if self.const_id(name).is_some() => {
                let id = self.const_id(name).unwrap();
                Ok(!self.const_invoke(id, args, e.at, true)?.is_zero())
            }
            ExprKind::Binary(op, a, b) if check::comparison(op) => {
                Ok(instances::compare(op, &self.natural(a)?, &self.natural(b)?))
            }
            ExprKind::Not(v) => Ok(!self.static_condition(v)?),
            _ => Err(Error::new(e.at, "E_CONST", "expected a compile-time bool")),
        }
    }
}

impl Program {
    fn run(&self, id: usize, args: Vec<BigUint>, meter: &Meter, site: Span) -> Result<BigUint> {
        let f = &self.functions[id];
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
                Instruction::Width => {
                    let w = stack.pop().unwrap();
                    if w.is_zero() || w.to_usize().is_none() {
                        return Err(Error::new(
                            *at,
                            "E_RANGE",
                            "invalid uint width in $packed_width",
                        ));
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
                    let n = self.functions[*callee].inputs.len();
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

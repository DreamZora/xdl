//! Declaration-local configuration lists. Elements are natural numbers, not
//! packed hardware words; none of these operations can create hardware nodes.
use super::*;
use std::cell::RefCell;
use syntax::ExprKind;

pub(super) enum List {
    Evaluating(Span),
    Ready {
        values: Vec<BigUint>,
        // Build just the requested prefixes. A single enormous unused suffix
        // must not cause either a sum overflow or a quadratic generate loop.
        offsets: RefCell<Vec<BigUint>>,
    },
}

pub(super) fn need_scalar(name: &str, at: Span) -> Error {
    Error::new(
        at,
        "E_CONST",
        format!("{name} is a constant list; use $at, $len, $sum or $offset"),
    )
}

impl Builder {
    pub(super) fn define_list(&mut self, name: &Name, entries: &[Expr]) -> Result<()> {
        self.lists
            .insert(name.text.clone(), List::Evaluating(name.at));
        let values = entries
            .iter()
            .map(|e| self.natural(e))
            .collect::<Result<Vec<_>>>()?;
        self.lists.insert(
            name.text.clone(),
            List::Ready {
                values,
                offsets: RefCell::new(vec![BigUint::ZERO]),
            },
        );
        Ok(())
    }

    pub(super) fn query_list(&self, op: &str, args: &[Expr], at: Span) -> Result<BigUint> {
        let arity = if matches!(op, "$len" | "$sum") { 1 } else { 2 };
        if args.len() != arity {
            return Err(Error::new(
                at,
                "E_CALL",
                format!("{op} expects {arity} arguments, got {}", args.len()),
            ));
        }
        let arg = &args[0];
        let ExprKind::Ref(name) = &arg.kind else {
            return Err(Error::new(
                arg.at,
                "E_CONST",
                format!("{op} expects a constant list name"),
            ));
        };
        let (values, offsets) = match self.lists.get(name) {
            Some(List::Ready { values, offsets }) => (values, offsets),
            Some(List::Evaluating(decl)) => {
                return Err(Error::new(
                    arg.at,
                    "E_CONST_CYCLE",
                    format!("constant list {name} refers to itself"),
                )
                .related(&self.design.source, *decl));
            }
            None => {
                let code = if self.names.contains_key(name) {
                    "E_CONST"
                } else {
                    "E_NAME"
                };
                return Err(Error::new(
                    arg.at,
                    code,
                    format!("{op} expects a visible constant list, got {name}"),
                ));
            }
        };
        let count = match op {
            "$len" => return Ok(values.len().into()),
            "$sum" => values.len(),
            "$at" | "$offset" => {
                let index = self.natural(&args[1])?;
                let bound = values.len() + usize::from(op == "$offset");
                let Some(i) = index.to_usize().filter(|&i| i < bound) else {
                    return Err(Error::new(
                        args[1].at,
                        "E_RANGE",
                        format!(
                            "{op} index {} outside 0..{} for {name} (length {})",
                            constant::display(&index),
                            bound,
                            values.len()
                        ),
                    ));
                };
                if op == "$at" {
                    return Ok(values[i].clone());
                }
                i
            }
            _ => unreachable!("checked list builtin"),
        };
        let mut offsets = offsets.borrow_mut();
        while offsets.len() <= count {
            let index = offsets.len() - 1;
            self.meter.step(at)?;
            let next = &offsets[index] + &values[index];
            self.meter.value(&next, at)?;
            offsets.push(next);
        }
        Ok(offsets[count].clone())
    }
}

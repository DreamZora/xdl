//! Module-local combinational functions. Keep fn and return contextual.
use super::*;
use crate::syntax::Function;

impl Parser<'_> {
    pub(super) fn functions(&mut self) -> Result<Vec<Function>> {
        let mut functions = vec![];
        while self.eat("fn") {
            let name = self.binding_name(false)?;
            self.need("(")?;
            let mut inputs = vec![];
            loop {
                if self.here().text == ")" {
                    return Err(self.expected("E_SYNTAX", "a typed function parameter"));
                }
                let formal = self.binding_name(false)?;
                self.need(":")?;
                inputs.push((formal, self.ty(false)?));
                if !self.eat(",") {
                    break;
                }
            }
            self.need(")")?;
            let before = self.here().at;
            self.need("-")?;
            let after = self.here().at;
            if before.line != after.line || before.end_column != after.column {
                return Err(Error::new(
                    before,
                    "E_SYNTAX",
                    "expected -> before the function result type",
                ));
            }
            self.need(">")?;
            let output = self.ty(false)?;
            self.need("{")?;
            let mut locals = vec![];
            while self.eat("let") {
                let local = self.binding_name(false)?;
                let ty = if self.eat(":") {
                    Some(self.ty(false)?)
                } else {
                    None
                };
                self.need("=")?;
                locals.push((local, ty, self.expr()?));
            }
            self.need("return")?;
            let result = self.expr()?;
            self.need("}")?;
            functions.push(Function {
                name,
                inputs,
                output,
                locals,
                result,
            });
        }
        Ok(functions)
    }
}

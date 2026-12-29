//! Module-local compile-time and combinational functions.
use super::*;
#[cfg(feature = "pure-functions")]
use crate::syntax::Function;
use crate::syntax::{ConstFunction, ConstType};

impl Parser<'_> {
    fn function_inputs<T>(
        &mut self,
        ty: impl Fn(&mut Self) -> Result<T>,
    ) -> Result<Vec<(Name, T)>> {
        self.need("(")?;
        let mut inputs = vec![];
        loop {
            if self.here().text == ")" {
                return Err(self.expected("E_SYNTAX", "a typed function parameter"));
            }
            let formal = self.binding_name(false)?;
            self.need(":")?;
            inputs.push((formal, ty(self)?));
            if !self.eat(",") {
                break;
            }
        }
        self.need(")")?;
        self.arrow("the function result type")?;
        Ok(inputs)
    }

    pub(super) fn arrow(&mut self, before_what: &str) -> Result<()> {
        let before = self.here().at;
        self.need("-")?;
        let after = self.here().at;
        if before.line != after.line || before.end_column != after.column {
            return Err(Error::new(
                before,
                "E_SYNTAX",
                format!("expected -> before {before_what}"),
            ));
        }
        self.need(">")
    }

    fn const_type(&mut self) -> Result<ConstType> {
        let kind = match self.here().text {
            "nat" => ConstType::Nat,
            "pos" => ConstType::Pos,
            "bool" => ConstType::Bool,
            _ => return Err(self.expected("E_SYNTAX", "nat, pos or bool")),
        };
        self.take();
        Ok(kind)
    }

    // A list is not an ordinary scalar operand. Keep the element expressions
    // intact so layout dependencies and per-specialization errors retain spans.
    pub(super) fn const_initializer(&mut self) -> Result<Expr> {
        let at = self.here().at;
        if !self.eat("[") {
            return self.expr();
        }
        let mut values = Vec::new();
        loop {
            if self.here().text == "]" {
                return Err(self.expected("E_SYNTAX", "a constant list element"));
            }
            if values.len() == 65536 {
                return Err(self.expected("E_LIMIT", "at most 65536 constant list elements"));
            }
            values.push(self.expr()?);
            if !self.eat(",") {
                break;
            }
        }
        self.need("]")?;
        Ok(Expr {
            at,
            kind: ExprKind::Call(crate::syntax::LIST_LITERAL.into(), values),
        })
    }

    pub(super) fn constants(&mut self) -> Result<Vec<(Name, Expr)>> {
        let mut constants = vec![];
        while self.eat("const") {
            // `const fn = ...` still declares a constant named fn.
            if self.here().text == "fn"
                && self.tokens[1].identifier()
                && self.tokens.get(2).is_some_and(|t| t.text == "(")
            {
                self.take();
                let name = self.binding_name(false)?;
                let inputs = self.function_inputs(Self::const_type)?;
                let output = self.const_type()?;
                self.need("{")?;
                let locals = self.equations("let")?;
                self.need("return")?;
                let result = self.expr()?;
                self.need("}")?;
                self.const_functions.push(ConstFunction {
                    name,
                    inputs,
                    output,
                    locals,
                    result,
                });
            } else {
                let name = self.name()?;
                self.need("=")?;
                constants.push((name, self.const_initializer()?));
            }
        }
        Ok(constants)
    }

    #[cfg(feature = "pure-functions")]
    pub(super) fn functions(&mut self) -> Result<()> {
        while self.eat("fn") {
            let name = self.binding_name(false)?;
            let inputs = self.function_inputs(|p| p.ty(false))?;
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
            self.functions.push(Function {
                name,
                inputs,
                output,
                locals,
                result,
            });
        }
        Ok(())
    }
}

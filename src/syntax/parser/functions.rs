//! Module-local compile-time and combinational functions.
use super::*;
#[cfg(feature = "pure-functions")]
use crate::syntax::Function;
use crate::syntax::{ConstFunction, ConstType};

impl<'a> Parser<'a> {
    #[cfg(feature = "named-data")]
    pub(super) fn type_parameter(
        &mut self,
        token: Token<'a>,
        param: &Name,
    ) -> Result<Option<Name>> {
        if !self.type_params.insert(token.text) {
            return Err(Error::new(
                param.at,
                "E_DUP",
                format!("duplicate type parameter {}", param.text),
            ));
        }
        if !self.eat("(") {
            return Ok(None);
        }
        if !matches!(
            self.here().text,
            "word" | "int" | "bit" | "uint" | "sint" | "enum" | "struct" | "array"
        ) {
            return Err(self.expected(
                "E_CONSTRAINT",
                "word, int, bit, uint, sint, enum, struct or array",
            ));
        }
        let kind = self.take().name();
        self.need(")")?;
        Ok(Some(kind))
    }

    #[cfg(all(feature = "pure-functions", feature = "named-data"))]
    pub(super) fn generic_call(
        &mut self,
        function: Token<'a>,
        depth: usize,
    ) -> Result<(Expr, usize)> {
        self.need("[")?;
        let mut types = vec![];
        let mut height = 0;
        loop {
            let formal = self.name()?;
            self.need("=")?;
            let Some((ty, h)) = self.data_type(depth)? else {
                return Err(self.expected("E_TYPE", "a data type for the function parameter"));
            };
            height = height.max(h + 1);
            types.push((formal, ty));
            if !self.eat(",") {
                break;
            }
        }
        self.need("]")?;
        self.need("(")?;
        let mut args = vec![];
        loop {
            let (arg, h) = self.expression(1, depth)?;
            height = height.max(h + 1);
            args.push(arg);
            if !self.eat(",") {
                break;
            }
        }
        self.need(")")?;
        check_depth(function.at, height)?;
        Ok((
            Expr {
                at: function.at,
                kind: ExprKind::GenericCall(Box::new(crate::syntax::FunctionCall {
                    name: function.text.into(),
                    types,
                    args,
                })),
            },
            height,
        ))
    }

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

    pub(super) fn const_type(&mut self) -> Result<ConstType> {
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
        use crate::syntax::{list_transform, LIST_LIMIT, LIST_LITERAL, ROW_LITERAL, TABLE_LITERAL};

        let at = self.here().at;
        if list_transform(self.here().text) {
            let op = self.take();
            self.need("(")?;
            let input = self.expr()?;
            self.need(",")?;
            let transform = self.expr()?;
            self.need(")")?;
            return Ok(Expr {
                at,
                kind: ExprKind::Call(op.text.into(), vec![input, transform]),
            });
        }
        if !self.eat("[") {
            return self.expr();
        }
        let records = self.here().text == "{";
        let mut values = Vec::new();
        let mut cells = 0;
        loop {
            if self.here().text == "]" {
                return Err(self.expected("E_SYNTAX", "a constant list element"));
            }
            if records {
                let row = self.here().at;
                self.need("{")?;
                let mut fields = Vec::new();
                loop {
                    if cells == LIST_LIMIT {
                        return Err(self.expected("E_LIMIT", "at most 65536 constant table cells"));
                    }
                    let label = self.name()?;
                    self.need("=")?;
                    fields.push(Expr {
                        at: label.at,
                        kind: ExprKind::Call(format!("={}", label.text), vec![self.expr()?]),
                    });
                    cells += 1;
                    if !self.eat(",") {
                        break;
                    }
                }
                self.need("}")?;
                values.push(Expr {
                    at: row,
                    kind: ExprKind::Call(ROW_LITERAL.into(), fields),
                });
            } else {
                if values.len() == LIST_LIMIT {
                    return Err(self.expected("E_LIMIT", "at most 65536 constant list elements"));
                }
                values.push(self.expr()?);
            }
            if !self.eat(",") {
                break;
            }
        }
        self.need("]")?;
        let tag = if records { TABLE_LITERAL } else { LIST_LITERAL };
        Ok(Expr {
            at,
            kind: ExprKind::Call(tag.into(), values),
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
            #[cfg(feature = "named-data")]
            let mut parameters = vec![];
            #[cfg(feature = "named-data")]
            if self.eat("[") {
                loop {
                    let token = self.here();
                    let param = self.name()?;
                    self.need(":")?;
                    self.need("type")?;
                    let kind = self.type_parameter(token, &param)?;
                    parameters.push((param, kind));
                    if !self.eat(",") {
                        break;
                    }
                }
                self.need("]")?;
            }
            let inputs = self.function_inputs(|p| p.ty(false))?;
            // Keep a declared type named auto unambiguous. In a numeric
            // function only, an otherwise unbound auto asks the checker to
            // derive the return width and sign from the expression itself.
            #[cfg(feature = "named-data")]
            let output = if self.here().text == "auto"
                && !self.type_params.contains("auto")
                && !self.data.iter().any(|d| d.name.text == "auto")
                && parameters.iter().any(|(_, kind)| {
                    kind.as_ref()
                        .is_some_and(|k| matches!(k.text.as_str(), "int" | "uint" | "sint"))
                }) {
                let mut name = self.take().name();
                name.text = crate::syntax::INFERRED_RESULT.into();
                Type::Named(name)
            } else {
                self.ty(false)?
            };
            #[cfg(not(feature = "named-data"))]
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
            #[cfg(feature = "named-data")]
            for (param, _) in &parameters {
                self.type_params.remove(param.text.as_str());
            }
            self.functions.push(Function {
                name,
                #[cfg(feature = "named-data")]
                parameters,
                inputs,
                output,
                locals,
                result,
            });
        }
        Ok(())
    }
}

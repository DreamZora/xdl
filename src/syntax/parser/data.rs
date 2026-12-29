//! Named packed values. Declarations are scoped to the surrounding module.
use super::*;
use crate::syntax::DataDecl;

impl Parser<'_> {
    pub(super) fn type_name_hint(&self, mut error: Error) -> Error {
        let ty = self.here();
        if !ty.identifier() || ty.reserved() {
            return error;
        }
        match self.tokens[1].text {
            "." => {
                let name = self.tokens[2];
                if name.identifier() && !name.reserved() && self.tokens[3].text != "." {
                    error.message.push_str(&format!(
                        ". Qualified type '{}.{}' is unsupported. Imports expose modules only. \
                         Use the unqualified name '{}' with a matching struct or enum declared in this module",
                        ty.text, name.text, name.text
                    ));
                }
            }
            "," | ")" | "}" | "{" | "=" | "@" | "" => error.message.push_str(&format!(
                ". Struct and enum names are module-local. Check the spelling of '{}' or declare a matching struct or enum in this module",
                ty.text
            )),
            _ => (),
        }
        error
    }

    #[cfg(feature = "pure-functions")]
    pub(super) fn record_field_hint(&self, mut error: Error) -> Error {
        let Some((name, arity)) = self.projected_call else {
            return error;
        };
        let field = self.tokens[1];
        if !field.identifier() || field.reserved() || self.tokens[2].text == "(" {
            return error;
        }
        let Some(function) = self
            .functions
            .iter()
            .find(|f| f.name.text == name && f.inputs.len() == arity)
        else {
            return error;
        };
        let Type::Named(result) = &function.output else {
            return error;
        };
        if self.data.iter().any(|d| {
            d.name.text == result.text
                && d.fields
                    .iter()
                    .any(|(n, ty)| n.text == field.text && ty.is_some())
        }) {
            error.message.push_str(&format!(
                " after '{}(...)'. Bind the result with let, then read '.{}' from the binding",
                name, field.text
            ));
        }
        error
    }

    pub(super) fn data_types(&mut self) -> Result<()> {
        while matches!(self.here().text, "struct" | "enum")
            || (cfg!(feature = "static-generate") && self.here().text == "array")
        {
            if self.eat("array") {
                let name = self.name()?;
                self.need("[")?;
                let mut shape = vec![self.expr()?];
                while self.eat(",") {
                    if shape.len() == 16 {
                        return Err(self.expected("E_LIMIT", "at most 16 array dimensions"));
                    }
                    shape.push(self.expr()?);
                }
                self.need("]")?;
                self.need(":")?;
                let at = self.here().at;
                let element = self.ty(false)?;
                if !matches!(element, Type::Bit | Type::Uint(_) | Type::Sint(_)) {
                    return Err(Error::new(
                        at,
                        "E_TYPE",
                        "array elements must be bit, uint or sint",
                    ));
                }
                self.data.push(DataDecl {
                    name,
                    fields: Vec::new(),
                    array: Some(crate::syntax::ArrayDecl { shape, element }),
                });
                continue;
            }
            let record = self.take().text == "struct";
            let name = self.name()?;
            self.need("{")?;
            let mut fields = vec![];
            loop {
                let field = self.name()?;
                let ty = if record {
                    self.need(":")?;
                    Some(self.ty(false)?)
                } else {
                    None
                };
                fields.push((field, ty));
                if !self.eat(",") || self.here().text == "}" {
                    break;
                }
            }
            self.need("}")?;
            self.data.push(DataDecl {
                name,
                fields,
                array: None,
            });
        }
        Ok(())
    }

    pub(super) fn constructor(&mut self, ty: Token<'_>, depth: usize) -> Result<(Expr, usize)> {
        self.need("(")?;
        let mut args = vec![];
        let mut height = 0;
        loop {
            let field = self.name()?;
            self.need("=")?;
            let (value, h) = self.expression(1, depth)?;
            height = height.max(h + 2);
            // Each named argument has a single child. '=' cannot occur in a
            // source identifier, so argument labels cannot invoke functions.
            args.push(Expr {
                at: field.at,
                kind: ExprKind::Call(format!("={}", field.text), vec![value]),
            });
            if !self.eat(",") || self.here().text == ")" {
                break;
            }
        }
        self.need(")")?;
        check_depth(ty.at, height)?;
        Ok((
            Expr {
                at: ty.at,
                kind: ExprKind::Call(ty.text.into(), args),
            },
            height,
        ))
    }
}

//! Named packed values. Declarations are scoped to the surrounding module.
use super::*;
use crate::syntax::DataDecl;

impl Parser<'_> {
    pub(super) fn data_types(&mut self) -> Result<Vec<DataDecl>> {
        let mut declarations = vec![];
        while matches!(self.here().text, "struct" | "enum") {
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
            declarations.push(DataDecl { name, fields });
        }
        Ok(declarations)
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

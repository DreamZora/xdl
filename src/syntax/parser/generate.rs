use super::{check_depth, Binding, Error, Expr, ExprKind, Parser, Result, Token};
use crate::syntax::{Generate, INDEXED};

const NESTING: usize = 16;

impl Parser<'_> {
    pub(super) fn generate(&mut self, depth: usize) -> Result<Binding> {
        let keyword = self.take();
        if depth >= NESTING {
            return Err(Error::new(
                keyword.at,
                "E_LIMIT",
                "generate exceeds 16 nested levels",
            ));
        }
        let body = |p: &mut Self| -> Result<Vec<Binding>> {
            p.need("{")?;
            let bindings = p.binding_list(false, depth + 1)?;
            p.need("}")?;
            Ok(bindings)
        };
        let item = if keyword.text == "for" {
            let index = self.name()?;
            self.need("in")?;
            let count = self.expr()?;
            Generate::For(index, count, body(self)?)
        } else {
            let guard = self.expr()?;
            if !matches!(&guard.kind,ExprKind::Binary(op,_,_) if matches!(op.as_str(), "=="|"!="|"<"|"<="|">"|">="))
            {
                return Err(Error::new(
                    guard.at,
                    "E_CONST",
                    "static if needs a comparison of natural numbers",
                ));
            }
            let yes = body(self)?;
            let no = if self.eat("else") {
                body(self)?
            } else {
                vec![]
            };
            Generate::If(guard, yes, no)
        };
        Ok(Binding::Generate(Box::new(item)))
    }

    pub(super) fn indices(&mut self, depth: usize) -> Result<(Vec<Expr>, usize)> {
        let mut indices = Vec::new();
        let mut height = 0;
        while self.here().text == "[" {
            if indices.len() == NESTING {
                return Err(Error::new(
                    self.here().at,
                    "E_LIMIT",
                    "static index exceeds 16 dimensions",
                ));
            }
            self.take();
            let (arg, h) = self.expression(1, depth)?;
            height = height.max(h + 1);
            indices.push(arg);
            self.need("]")?;
        }
        Ok((indices, height))
    }

    pub(super) fn indexed_ref(&mut self, token: Token<'_>, depth: usize) -> Result<(Expr, usize)> {
        let (mut args, height) = self.indices(depth)?;
        check_depth(token.at, height)?;
        let mut name = token.text.to_string();
        let mut at = token.at;
        let mut count = 0;
        while self.eat(".") {
            count += 1;
            if count > 17 {
                return Err(self.expected("E_LIMIT", "at most 18 path components"));
            }
            let field = self.name()?;
            at = field.at;
            name.push('.');
            name.push_str(&field.text);
        }
        args.insert(
            0,
            Expr {
                at: token.at,
                kind: ExprKind::Ref(name),
            },
        );
        Ok((
            Expr {
                at,
                kind: ExprKind::Call(INDEXED.into(), args),
            },
            height,
        ))
    }
}

use super::{check_depth, Binding, Error, Expr, ExprKind, Parser, Result, Token};
use crate::syntax::{ConstType, Generate, INDEXED};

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
            if keyword.text == "if" && matches!(p.here().text, "reg" | "next" | "drive") {
                let mut err = p.expected("E_SYNTAX", "}");
                err.message.push_str(
                    "; static branches bind local values. Declare reg at the start of sync; \
                     keep next and drive outside the branch. Use let in each branch and \
                     sel ? a : b for a signal; see xumi explain if",
                );
                return Err(err);
            }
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
            let mut condition = &guard;
            while let ExprKind::Not(inner) = &condition.kind {
                condition = inner;
            }
            let boolean = match &condition.kind {
                ExprKind::Ref(name) => {
                    self.bool_params.contains(name.as_str())
                        || matches!(name.as_str(), "true" | "false")
                }
                ExprKind::Binary(op, _, _) => {
                    matches!(op.as_str(), "==" | "!=" | "<" | "<=" | ">" | ">=")
                }
                ExprKind::Call(name, _) => self
                    .const_functions
                    .iter()
                    .any(|f| f.name.text == *name && f.output == ConstType::Bool),
                _ => false,
            };
            if !boolean {
                return Err(Error::new(
                    guard.at,
                    "E_CONST",
                    "static if needs a comparison, bool parameter or bool const fn call",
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

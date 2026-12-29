//! Contextual words after the hardware body. Existing signal and module
//! names such as "assert", "when" and "verify" remain valid identifiers.
use super::*;
use crate::syntax::{Phase, Property, PropertyKind, Verification};

impl Parser<'_> {
    pub(super) fn verification(&mut self) -> Result<Verification> {
        if !matches!(self.here().text, "rising" | "falling" | "both") {
            return Err(self.expected("E_VERIFY", "rising, falling or both"));
        }
        let edge = self.take().name();
        let clock = self.control()?;
        let phase = if self.eat("before") {
            Phase::Before
        } else if self.eat("after") {
            Phase::After
        } else {
            return Err(self.expected("E_VERIFY", "before or after"));
        };
        self.need("reset")?;
        let reset = if self.eat("none") {
            None
        } else {
            Some((self.polarity()?, self.control()?))
        };
        let enable = self.guard("enable")?;
        let cancel = self.guard("cancel")?;
        let require = self.guard("require")?;
        self.need("{")?;
        let mut rules = vec![];
        loop {
            let kind = if self.eat("assert") {
                PropertyKind::Assert
            } else if self.eat("assume") {
                PropertyKind::Assume
            } else if self.eat("cover") {
                PropertyKind::Cover
            } else {
                return Err(self.expected("E_VERIFY", "assert, assume or cover"));
            };
            let name = self.name()?;
            self.need(":")?;
            let predicate = self.expr()?;
            let when = self.eat("when").then(|| self.expr()).transpose()?;
            let within = self.eat("within").then(|| self.expr()).transpose()?;
            rules.push(Property {
                name,
                kind,
                predicate,
                when,
                within,
            });
            if self.eat("}") {
                break;
            }
        }
        Ok(Verification {
            edge,
            clock,
            phase,
            reset,
            enable,
            cancel,
            require,
            rules,
        })
    }

    fn guard(&mut self, word: &str) -> Result<Option<Expr>> {
        if !self.eat(word) {
            return Ok(None);
        }
        self.need("(")?;
        let condition = self.expr()?;
        self.need(")")?;
        Ok(Some(condition))
    }
}

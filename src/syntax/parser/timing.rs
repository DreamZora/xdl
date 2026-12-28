//! Contextual grammar only. Timing words remain valid hardware identifiers.
mod io;

use super::{decimal, lex, Name, Parser, Token, Type};
use crate::syntax::{ClockSpec, Quantity, Timing};
use crate::{Error, Result};

/// Parse an explicitly selected constraint file for a top or an instance path.
pub fn parse_timing(source: &str) -> Result<(Name, Vec<Timing>)> {
    let tokens = lex(source)?;
    let mut p = Parser::new(&tokens);
    p.timing_need("timing")?;
    p.timing_need("for")?;
    let mut target = p.name()?;
    while p.eat(".") {
        let part = p.name()?;
        target.text.push('.');
        target.text.push_str(&part.text);
        if target.at.line == part.at.line {
            target.at.end_column = part.at.end_column;
        }
    }
    let mut entries = Vec::new();
    p.timing_block(&mut entries)?;
    if !p.here().text.is_empty() {
        return Err(p.expected("E_TIMING_SYNTAX", "end of timing file"));
    }
    Ok((target, entries))
}

impl Parser<'_> {
    fn timing_need(&mut self, text: &str) -> Result<()> {
        if self.eat(text) {
            Ok(())
        } else {
            Err(self.expected("E_TIMING_SYNTAX", text))
        }
    }

    pub(super) fn annotations(
        &mut self,
        port: &Name,
        ty: &Type,
        timing: &mut Vec<Timing>,
    ) -> Result<Option<Name>> {
        let mut domain = None;
        while self.here().text == "@" {
            let at = self.take().at;
            let tag = self.here();
            if self.tokens.get(1).is_some_and(|t| t.text == "(") {
                if !self.eat("period") {
                    return Err(self.expected("E_TIMING_ATTRIBUTE", "period"));
                }
                if !matches!(ty, Type::Clock) {
                    return Err(Error::new(
                        at,
                        "E_TIMING_TARGET",
                        format!("@period requires a clock input, got {}", port.text),
                    ));
                }
                self.take(); // '('
                if self.here().text == ")" {
                    return Err(Error::new(
                        tag.at,
                        "E_TIMING_ATTRIBUTE",
                        "missing period argument",
                    ));
                }
                let value = self.quantity()?;
                self.timing_need(")")?;
                timing.push(Timing::Clock {
                    at,
                    port: port.clone(),
                    spec: ClockSpec::Period {
                        value,
                        waveform: None,
                    },
                    attribute: true,
                });
            } else if domain.is_none() && !matches!(ty, Type::Clock | Type::Reset) {
                domain = Some(if tag.text == "async" {
                    self.take().name()
                } else {
                    self.name()?
                });
            } else {
                return Err(match ty {
                    Type::Clock => self.expected("E_TIMING_ATTRIBUTE", "period(duration)"),
                    Type::Reset => Error::new(
                        tag.at,
                        "E_TIMING_ATTRIBUTE",
                        format!("reset input {} cannot have an annotation", port.text),
                    ),
                    _ => Error::new(
                        tag.at,
                        "E_TIMING_ATTRIBUTE",
                        format!("{} already has a domain annotation", port.text),
                    ),
                });
            }
        }
        Ok(domain)
    }

    pub(super) fn timing_declarations(&mut self, entries: &mut Vec<Timing>) -> Result<()> {
        while self.eat("timing") {
            if self.here().text == "{" {
                self.timing_block(entries)?;
            } else {
                entries.push(self.timing_entry()?);
            }
        }
        Ok(())
    }

    fn timing_block(&mut self, entries: &mut Vec<Timing>) -> Result<()> {
        self.timing_need("{")?;
        if self.here().text == "}" {
            return Err(self.expected("E_TIMING_SYNTAX", "a clock, requirement or I/O declaration"));
        }
        while !self.eat("}") {
            if self.here().text.is_empty() {
                return Err(self.expected("E_TIMING_SYNTAX", "}"));
            }
            entries.push(self.timing_entry()?);
        }
        Ok(())
    }

    fn timing_entry(&mut self) -> Result<Timing> {
        let at = self.here().at;
        if self.eat("clock") {
            let port = self.name()?;
            self.timing_need("=")?;
            Ok(Timing::Clock {
                at,
                port,
                spec: self.clock_spec()?,
                attribute: false,
            })
        } else if self.eat("require") {
            self.timing_need("hz")?;
            let hz = self.hertz_argument()?;
            self.timing_need("==")?;
            self.timing_need("frequency")?;
            self.timing_need("(")?;
            let port = self.name()?;
            self.timing_need(")")?;
            Ok(Timing::Require { at, hz, port })
        } else if matches!(self.here().text, "input" | "output")
            || (cfg!(feature = "reset-budgets") && self.here().text == "reset")
        {
            self.io_spec()
        } else {
            let supported = if cfg!(feature = "reset-budgets") {
                "clock, require, input, reset or output"
            } else {
                "clock, require, input or output"
            };
            Err(self.expected("E_TIMING_UNSUPPORTED", supported))
        }
    }

    fn clock_spec(&mut self) -> Result<ClockSpec> {
        if self.eat("hz") {
            return Ok(ClockSpec::Hertz(self.hertz_argument()?));
        }
        if self.eat("period") {
            self.timing_need("(")?;
            let value = self.quantity()?;
            let waveform = if self.eat(",") {
                self.timing_need("rise")?;
                self.timing_need("=")?;
                let rise = self.quantity()?;
                self.timing_need(",")?;
                self.timing_need("fall")?;
                self.timing_need("=")?;
                Some((rise, self.quantity()?))
            } else {
                None
            };
            self.timing_need(")")?;
            return Ok(ClockSpec::Period { value, waveform });
        }
        let value = self.quantity()?;
        Ok(match value.unit.as_str() {
            "Hz" | "kHz" | "MHz" | "GHz" => ClockSpec::Frequency(value),
            _ => ClockSpec::Period {
                value,
                waveform: None,
            },
        })
    }

    fn hertz_argument(&mut self) -> Result<Name> {
        self.timing_need("(")?;
        let arg = if self.here().identifier() {
            self.name()?
        } else if decimal(self.here().text) {
            let token = self.take();
            Name {
                at: token.at,
                text: token.text.replace('_', ""),
            }
        } else {
            return Err(self.expected("E_TIMING_VALUE", "a natural number or a constant"));
        };
        self.timing_need(")")?;
        Ok(arg)
    }

    fn quantity(&mut self) -> Result<Quantity> {
        let Token { text, at } = self.here();
        let split = text
            .find(|c: char| c.is_ascii_alphabetic())
            .unwrap_or(text.len());
        let (value, unit) = text.split_at(split);
        let valid = match value.split_once('.') {
            Some((whole, fraction)) => decimal(whole) && decimal(fraction),
            None => decimal(value),
        };
        if !valid {
            return Err(self.expected("E_TIMING_VALUE", "a decimal quantity"));
        }
        if unit.is_empty() || !unit.bytes().all(|b| b.is_ascii_alphabetic()) {
            return Err(self.expected("E_TIMING_UNIT", "a unit suffix such as ns or MHz"));
        }
        self.take();
        Ok(Quantity {
            at,
            value: value.replace('_', ""),
            unit: unit.to_owned(),
        })
    }
}

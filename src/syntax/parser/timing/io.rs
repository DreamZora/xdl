//! I/O values may be signed. Clock periods and waveform offsets keep their
//! unsigned grammar. All unit checks and arithmetic are deferred to binding.
use super::{Parser, Quantity, Timing};
use crate::syntax::{IoDelay, IoSpec};
use crate::{Error, Result};

impl Parser<'_> {
    pub(super) fn io_spec(&mut self) -> Result<Timing> {
        let keyword = self.take();
        let input = keyword.text != "output";
        let port = self.name()?;
        #[cfg(feature = "interfaces")]
        let port = self.field_name(port, true)?;
        if !self.eat("relative") {
            return Err(Error::new(
                keyword.at,
                "E_TIMING_UNSUPPORTED",
                format!(
                    "{} {} requires relative rising(clock) or falling(clock)",
                    keyword.text, port.text
                ),
            ));
        }
        let rising = if self.eat("rising") {
            true
        } else if self.eat("falling") {
            false
        } else {
            return Err(self.expected("E_TIMING_UNSUPPORTED", "rising or falling"));
        };
        self.timing_need("(")?;
        let clock = self.name()?;
        self.timing_need(")")?;
        let delay = if !input && self.eat("{") {
            self.timing_need("trace")?;
            let (trace_min, trace_max) = self.delay_pair()?;
            self.timing_need("receiver")?;
            self.timing_need("setup")?;
            let setup = self.signed_quantity()?;
            self.timing_need("hold")?;
            let hold = self.signed_quantity()?;
            self.timing_need("clock_skew")?;
            let (skew_min, skew_max) = self.delay_pair()?;
            self.timing_need("}")?;
            IoDelay::Output {
                trace_min,
                trace_max,
                setup,
                hold,
                skew_min,
                skew_max,
            }
        } else {
            let (min, max) = self.delay_pair()?;
            IoDelay::Direct { min, max }
        };
        Ok(Timing::Io(Box::new(IoSpec {
            at: keyword.at,
            reset: keyword.text == "reset",
            input,
            port,
            clock,
            rising,
            delay,
        })))
    }

    fn delay_pair(&mut self) -> Result<(Quantity, Quantity)> {
        self.timing_need("min")?;
        let min = self.signed_quantity()?;
        self.timing_need("max")?;
        Ok((min, self.signed_quantity()?))
    }

    fn signed_quantity(&mut self) -> Result<Quantity> {
        if !matches!(self.here().text, "+" | "-") {
            return self.quantity();
        }
        let sign = self.take();
        let mut value = self.quantity()?;
        if sign.text == "-" {
            value.value.insert(0, '-');
        }
        if sign.at.line == value.at.line {
            value.at.column = sign.at.column;
        }
        Ok(value)
    }
}

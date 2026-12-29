//! L0 interface budgets. Internal values use exact signed seconds, like
//! waveform offsets. Only the report and diagnostics convert to nanoseconds.
use super::bind::{decimal, ns};
use super::{report::source, seconds, Origin, TimingIr};
use crate::ir::{Design, Role, Type};
use crate::syntax::{IoDelay, IoSpec, Quantity};
use crate::{Error, Result, Span};
use num_rational::BigRational;
use num_traits::Signed;
use serde_json::{json, Value};

#[derive(Debug, PartialEq, Eq)]
struct Terms {
    trace_min: BigRational,
    trace_max: BigRational,
    setup: BigRational,
    hold: BigRational,
    skew_min: BigRational,
    skew_max: BigRational,
}

/// One reference edge and a single budget for every bit of a top-level port.
#[derive(Debug)]
pub struct IoBudget {
    pub port: String,
    pub input: bool,
    pub reset: Option<super::ResetLoad>,
    pub width: usize,
    pub clock: String,
    pub rising: bool,
    pub min: BigRational,
    pub max: BigRational,
    pub sources: Vec<Origin>,
    terms: Option<Terms>,
}

fn time(q: &Quantity) -> Result<BigRational> {
    seconds(decimal(q)?, &q.unit, q.at)
}

fn ordered(label: &str, min: &BigRational, max: &BigRational, at: Span) -> Result<()> {
    if min > max {
        return Err(Error::new(
            at,
            "E_TIMING_VALUE",
            format!("{label}: min {}ns exceeds max {}ns", ns(min), ns(max)),
        ));
    }
    Ok(())
}

impl IoBudget {
    fn resolve(ir: &TimingIr, design: &Design, spec: &IoSpec) -> Result<Self> {
        let port = &spec.port.text;
        let clock = &spec.clock.text;
        let pin = design
            .signals
            .iter()
            .find(|s| design.port_path(&s.name) == port);
        let control = design
            .domains
            .values()
            .find(|d| d.reset.as_ref() == Some(port));
        let reset = if spec.reset {
            Some(super::reset::resolve(design, spec, control)?)
        } else {
            None
        };
        let direction = if spec.input { "input" } else { "output" };
        let pin = pin
            .filter(|s| {
                (reset.is_some()
                    || (control.is_none()
                        && matches!(s.ty, Type::Bit | Type::Uint(_) | Type::Sint(_))))
                    && matches!(
                        (&s.role, spec.input),
                        (Role::Input, true) | (Role::Output { .. }, false)
                    )
            })
            .ok_or_else(|| {
                Error::new(
                    spec.port.at,
                    "E_TIMING_TARGET",
                    format!(
                        "expected a data {direction} port, got {}.{port}",
                        design.module
                    ),
                )
            })?;
        if !ir.clocks.contains_key(clock) {
            return Err(Error::new(
                spec.clock.at,
                "E_TIMING_TARGET",
                format!(
                    "no primary clock declared for {}.{clock} referenced by {port}",
                    design.module
                ),
            ));
        }

        let (min, max, terms, at) = match &spec.delay {
            IoDelay::Direct { min, max } => (time(min)?, time(max)?, None, max.at),
            IoDelay::Output {
                trace_min,
                trace_max,
                setup,
                hold,
                skew_min,
                skew_max,
            } => {
                let t = Terms {
                    trace_min: time(trace_min)?,
                    trace_max: time(trace_max)?,
                    setup: time(setup)?,
                    hold: time(hold)?,
                    skew_min: time(skew_min)?,
                    skew_max: time(skew_max)?,
                };
                ordered("trace", &t.trace_min, &t.trace_max, trace_max.at)?;
                if t.trace_min.is_negative() {
                    return Err(Error::new(
                        trace_min.at,
                        "E_TIMING_VALUE",
                        format!(
                            "expected nonnegative trace delay, got {}ns",
                            ns(&t.trace_min)
                        ),
                    ));
                }
                ordered("clock_skew", &t.skew_min, &t.skew_max, skew_max.at)?;
                // Skew = receiver clock arrival minus FPGA clock arrival.
                // Largest skew limits hold, smallest skew limits setup.
                let min = &t.trace_min - &t.hold - &t.skew_max;
                let max = &t.trace_max + &t.setup - &t.skew_min;
                (min, max, Some(t), spec.at)
            }
        };
        ordered(port, &min, &max, at)?;
        Ok(Self {
            port: pin.name.clone(),
            input: spec.input,
            reset,
            width: pin.ty.width(),
            clock: clock.clone(),
            rising: spec.rising,
            min,
            max,
            terms,
            sources: Vec::new(),
        })
    }

    fn edge(&self) -> &'static str {
        if self.rising {
            "rising"
        } else {
            "falling"
        }
    }

    fn describe(&self) -> String {
        let detail = self.terms.as_ref().map_or_else(
            || "direct".to_owned(),
            |t| {
                format!(
                    "trace {}..{}ns setup {}ns hold {}ns clock_skew {}..{}ns",
                    ns(&t.trace_min),
                    ns(&t.trace_max),
                    ns(&t.setup),
                    ns(&t.hold),
                    ns(&t.skew_min),
                    ns(&t.skew_max)
                )
            },
        );
        format!(
            "{}({}) min {}ns max {}ns ({detail})",
            self.edge(),
            self.clock,
            ns(&self.min),
            ns(&self.max)
        )
    }

    pub(super) fn json(&self) -> Value {
        let mut result = json!({
            "port":self.port, "direction":if self.input {"input"} else {"output"},
            "width":self.width, "clock":self.clock, "edge":self.edge(),
            "min_ns":ns(&self.min).to_string(), "max_ns":ns(&self.max).to_string(),
            "sources":self.sources.iter().map(source).collect::<Vec<_>>(),
        });
        if let Some(load) = &self.reset {
            result["reset"] = json!(true);
            result["active_high"] = json!(load.active_high);
            result["register_bits"] = json!(load.register_bits);
            result["clocked_memories"] = json!(load.clocked_memories);
        }
        if let Some(t) = &self.terms {
            result["terms"] = json!({
                "trace_min_ns":ns(&t.trace_min).to_string(), "trace_max_ns":ns(&t.trace_max).to_string(),
                "setup_ns":ns(&t.setup).to_string(), "hold_ns":ns(&t.hold).to_string(),
                "skew_min_ns":ns(&t.skew_min).to_string(), "skew_max_ns":ns(&t.skew_max).to_string(),
            });
        }
        result
    }
}

pub(super) fn bind(
    ir: &mut TimingIr,
    design: &Design,
    spec: &IoSpec,
    origin: Origin,
) -> Result<()> {
    let located = |mut err: Error| {
        err.source = Some(origin.file.clone());
        err
    };
    let mut budget = IoBudget::resolve(ir, design, spec).map_err(located)?;
    if let Some(old) = ir.io.get_mut(&budget.port) {
        // The endpoint uniquely determines direction and width. Compare source
        // terms too, so coincident totals cannot hide differing board models.
        if old.clock != budget.clock
            || old.rising != budget.rising
            || old.min != budget.min
            || old.max != budget.max
            || old.terms != budget.terms
        {
            return Err(located(
                Error::new(
                    origin.at,
                    "E_TIMING_CONFLICT",
                    format!(
                        "{}.{}: {} at {} conflicts with {} at {}",
                        design.module,
                        budget.port,
                        old.describe(),
                        old.sources[0],
                        budget.describe(),
                        origin
                    ),
                )
                .related(&old.sources[0].file, old.sources[0].at),
            ));
        }
        old.sources.push(origin);
    } else {
        budget.sources.push(origin);
        ir.io.insert(budget.port.clone(), budget);
    }
    Ok(())
}

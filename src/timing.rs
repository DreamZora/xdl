//! Exact clock bindings and I/O budgets. A constraint never changes the
//! circuit's trigger edge or supplies a simulation stimulus.

mod bind;
mod hierarchy;
mod io;
pub(crate) use hierarchy::check_project;
pub use hierarchy::{ClockBinding, ClockCheck};
pub use io::IoBudget;
mod report;
mod reset;
pub(crate) use bind::check;
pub use bind::{ClockConstraint, Origin, Requirement, TimingIr, Waveform};
pub use reset::ResetLoad;

use crate::ir::{Design, Role, Type};
use crate::{Error, Result, Span};
use num_bigint::{BigInt, BigUint};
use num_rational::BigRational;
use num_traits::Signed;
use std::collections::BTreeMap;

/// A strictly positive duration in seconds.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Period(BigRational);

/// A strictly positive frequency in hertz.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Frequency(BigRational);

fn positive(value: &BigRational, unit: &str, at: Span) -> Result<()> {
    if !value.is_positive() {
        return Err(Error::new(
            at,
            "E_TIMING_VALUE",
            format!("expected positive clock quantity, got {value}{unit}"),
        ));
    }
    Ok(())
}

fn seconds(value: BigRational, unit: &str, at: Span) -> Result<BigRational> {
    let per_second: u64 = match unit {
        "fs" => 1_000_000_000_000_000,
        "ps" => 1_000_000_000_000,
        "ns" => 1_000_000_000,
        "us" => 1_000_000,
        "ms" => 1_000,
        _ => {
            return Err(Error::new(
                at,
                "E_TIMING_UNIT",
                format!("expected time unit, got {unit}"),
            ))
        }
    };
    Ok(value / BigInt::from(per_second))
}

impl Period {
    pub fn new(value: BigRational, unit: &str, at: Span) -> Result<Self> {
        let duration = seconds(value.clone(), unit, at)?;
        positive(&value, unit, at)?;
        Ok(Self(duration))
    }

    pub fn seconds(&self) -> &BigRational {
        &self.0
    }

    pub fn frequency(&self) -> Frequency {
        Frequency(self.0.recip())
    }
}

impl Frequency {
    pub fn new(value: BigRational, unit: &str, at: Span) -> Result<Self> {
        let scale = match unit {
            "Hz" => 1,
            "kHz" => 1_000,
            "MHz" => 1_000_000,
            "GHz" => 1_000_000_000,
            _ => {
                return Err(Error::new(
                    at,
                    "E_TIMING_UNIT",
                    format!("expected frequency unit, got {unit}"),
                ))
            }
        };
        positive(&value, unit, at)?;
        Ok(Self(value * BigInt::from(scale)))
    }

    pub fn hertz(&self) -> &BigRational {
        &self.0
    }

    pub fn period(&self) -> Period {
        Period(self.0.recip())
    }
}

/// Logical identity for a scalar clock input in the current single-module IR.
/// Its declaration span can change between builds without changing this key.
#[derive(Debug, PartialEq, Eq)]
pub struct ClockInput<'a> {
    pub module: &'a str,
    pub parameters: &'a BTreeMap<String, BigUint>,
    pub bool_parameters: &'a BTreeMap<String, bool>,
    pub port: &'a str,
}

impl ClockInput<'_> {
    pub const DIRECTION: &'static str = "input";
    pub const BIT: usize = 0;
}

#[derive(Debug)]
pub struct PrimaryClock<'a> {
    pub target: ClockInput<'a>,
    pub period: Period,
    pub at: Span,
    pub source: &'a str,
    pub declared_at: Span,
}

impl<'a> PrimaryClock<'a> {
    pub fn bind(design: &'a Design, port: &str, period: Period, at: Span) -> Result<Self> {
        let signal = design
            .signals
            .iter()
            .find(|s| s.name == port)
            .ok_or_else(|| {
                Error::new(
                    at,
                    "E_TIMING_TARGET",
                    format!("unknown clock input {}.{port}", design.module),
                )
            })?;
        if !matches!(signal.role, Role::Input) || signal.ty != Type::Clock {
            let role = match signal.role {
                Role::Input => "input",
                Role::Output { .. } => "output",
                Role::Let { .. } => "combinational binding",
                Role::Memory { .. } => "memory read port",
                Role::InstanceOutput => "instance output",
                Role::Released => "reset release",
                Role::Reg { .. } => "register",
                Role::SyncLevel { .. } => "synchronizer",
            };
            return Err(Error::new(
                at,
                "E_TIMING_TARGET",
                format!(
                    "expected clock input {}.{port}, got {role} of type {:?} at {}:{}:{}",
                    design.module, signal.ty, design.source, signal.at.line, signal.at.column
                ),
            ));
        }
        Ok(Self {
            target: ClockInput {
                module: &design.module,
                parameters: &design.parameters,
                bool_parameters: &design.bool_parameters,
                port: &signal.name,
            },
            period,
            at,
            source: &design.source,
            declared_at: signal.at,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ir::Signal;

    const AT: Span = Span {
        line: 4,
        column: 7,
        end_column: 10,
    };

    fn number(n: i32) -> BigRational {
        BigRational::from_integer(n.into())
    }

    #[test]
    fn exact_time_and_frequency() {
        let clock = Frequency::new(number(50), "MHz", AT).unwrap();
        let period = Period::new(number(20), "ns", AT).unwrap();
        assert_eq!(clock.period(), period);
        assert_eq!(period.frequency(), clock);
        assert_eq!(clock.hertz(), &number(50_000_000));
        assert_eq!(
            Period::new(number(1) / number(2), "ns", AT).unwrap(),
            Period::new(number(500), "ps", AT).unwrap(),
        );
        let third = Frequency::new(number(3), "Hz", AT).unwrap().period();
        assert_eq!(third.seconds(), &(number(1) / number(3)));
    }

    #[test]
    fn wrong_dimension_and_nonpositive_values() {
        for error in [
            Period::new(number(50), "MHz", AT).unwrap_err(),
            Frequency::new(number(20), "ns", AT).unwrap_err(),
        ] {
            assert_eq!((error.code, error.at), ("E_TIMING_UNIT", AT));
        }
        for n in [0, -1] {
            for error in [
                Period::new(number(n), "ps", AT).unwrap_err(),
                Frequency::new(number(n), "Hz", AT).unwrap_err(),
            ] {
                assert_eq!((error.code, error.at), ("E_TIMING_VALUE", AT));
            }
        }
    }

    fn design() -> Design {
        Design {
            #[cfg(feature = "interfaces")]
            interface_pins: Default::default(),
            source: "top.xum".into(),
            module: "Top".into(),
            at: AT,
            parameters: BTreeMap::from([("W".into(), 8u32.into())]),
            bool_parameters: BTreeMap::new(),
            latch: None,
            domains: BTreeMap::new(),
            signals: vec![Signal {
                name: "clk".into(),
                at: AT,
                ty: Type::Clock,
                domain: None,
                role: Role::Input,
            }],
            nodes: vec![],
            instances: vec![],
            #[cfg(feature = "named-data")]
            layouts: Default::default(),
            memories: vec![],
        }
    }

    #[test]
    fn binding_survives_line_moves_but_distinguishes_specializations() {
        let before = design();
        let mut moved = design();
        moved.signals[0].at.line += 2;
        let mut changed = design();
        changed.parameters.insert("W".into(), 16u32.into());
        let period = Period::new(number(20), "ns", AT).unwrap();
        let first = PrimaryClock::bind(&before, "clk", period.clone(), AT).unwrap();
        let second = PrimaryClock::bind(&moved, "clk", period.clone(), AT).unwrap();
        let wide = PrimaryClock::bind(&changed, "clk", period, AT).unwrap();
        assert_eq!(first.target, second.target);
        assert_eq!(first.declared_at.line + 2, second.declared_at.line);
        assert_ne!(first.target, wide.target);
    }

    #[test]
    fn reject_unknown_port_data_input_and_non_input_clock() {
        let mut graph = design();
        let period = Period::new(number(20), "ns", AT).unwrap();
        let reject = |graph: &Design, port| {
            let error = PrimaryClock::bind(graph, port, period.clone(), AT).unwrap_err();
            assert_eq!((error.code, error.at), ("E_TIMING_TARGET", AT));
        };
        reject(&graph, "other");
        graph.signals[0].ty = Type::Bit;
        reject(&graph, "clk");
        graph.signals[0].ty = Type::Clock;
        graph.signals[0].role = Role::Output { drive: 0 };
        reject(&graph, "clk");
    }
}

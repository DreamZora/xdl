//! L0 primary clocks and top-level pin budgets. Resolve constants after elaboration. Bind declarations
//! before testing requirements so file order never grants precedence.
use super::{seconds, Frequency, Period, PrimaryClock};
use crate::ir::Design;
use crate::syntax::{parse_timing, ClockSpec, Module, Name, Quantity, Timing};
use crate::{Error, Result, Span};
use num_bigint::{BigInt, BigUint};
use num_rational::BigRational;
use num_traits::Zero;
use std::collections::BTreeMap;
use std::fmt;

#[derive(Clone, Debug)]
pub struct Origin {
    pub file: String,
    pub at: Span,
    pub kind: &'static str,
}

impl fmt::Display for Origin {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}:{}:{}", self.file, self.at.line, self.at.column)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Waveform {
    pub period: Period,
    /// Offsets from the start of the cycle in seconds. Zero is a valid rise.
    pub rise: BigRational,
    pub fall: BigRational,
}

pub(super) fn ns(value: &BigRational) -> BigRational {
    value * BigInt::from(1_000_000_000)
}

impl fmt::Display for Waveform {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{}ns ({}Hz, rise {}ns, fall {}ns)",
            ns(self.period.seconds()),
            self.period.frequency().hertz(),
            ns(&self.rise),
            ns(&self.fall)
        )
    }
}

#[derive(Debug)]
pub struct ClockConstraint {
    pub declared_at: Span,
    pub waveform: Waveform,
    pub default_waveform: bool,
    pub sources: Vec<Origin>,
}

#[derive(Debug)]
pub struct Requirement {
    pub origin: Origin,
    pub port: String,
    pub operand: String,
    pub expected: Frequency,
    pub defined_at: Option<Span>,
}

/// Scoped to one specialization in the default scenario. Key by input port,
/// never by frequency, declaration position, edge or consuming domain.
#[derive(Default, Debug)]
pub struct TimingIr {
    pub clocks: BTreeMap<String, ClockConstraint>,
    pub requirements: Vec<Requirement>,
    pub io: BTreeMap<String, super::IoBudget>,
    pub bindings: Vec<super::ClockBinding>,
}

pub(super) fn decimal(q: &Quantity) -> Result<BigRational> {
    let (whole, frac) = q.value.split_once('.').unwrap_or((&q.value, ""));
    let invalid = || Error::new(q.at, "E_TIMING_VALUE", "invalid decimal quantity");
    let scale = u32::try_from(frac.len()).map_err(|_| invalid())?;
    let numerator = format!("{whole}{frac}")
        .parse::<BigInt>()
        .map_err(|_| invalid())?;
    Ok(BigRational::new(numerator, BigInt::from(10).pow(scale)))
}

pub(super) fn hertz(arg: &Name, constants: &BTreeMap<String, BigUint>) -> Result<Frequency> {
    let value: BigInt = if let Some(n) = constants.get(&arg.text) {
        n.clone().into()
    } else {
        arg.text.parse().map_err(|_| {
            Error::new(
                arg.at,
                "E_TIMING_VALUE",
                format!(
                    "expected elaboration constant or natural number in hz(), got {}",
                    arg.text
                ),
            )
        })?
    };
    Frequency::new(BigRational::from_integer(value), "Hz", arg.at)
}

pub(super) fn waveform(
    spec: &ClockSpec,
    constants: &BTreeMap<String, BigUint>,
) -> Result<Waveform> {
    let period = match spec {
        ClockSpec::Period { value, .. } => Period::new(decimal(value)?, &value.unit, value.at)?,
        ClockSpec::Frequency(q) => Frequency::new(decimal(q)?, &q.unit, q.at)?.period(),
        ClockSpec::Hertz(arg) => hertz(arg, constants)?.period(),
    };
    let (rise, fall) = if let ClockSpec::Period {
        waveform: Some((r, f)),
        ..
    } = spec
    {
        let rise = seconds(decimal(r)?, &r.unit, r.at)?;
        let fall = seconds(decimal(f)?, &f.unit, f.at)?;
        if rise >= fall || &fall >= period.seconds() {
            return Err(Error::new(
                f.at,
                "E_TIMING_VALUE",
                format!(
                    "expected 0 <= rise < fall < period, got {}ns, {}ns, {}ns",
                    ns(&rise),
                    ns(&fall),
                    ns(period.seconds())
                ),
            ));
        }
        (rise, fall)
    } else {
        (BigRational::zero(), period.seconds() / BigInt::from(2))
    };
    Ok(Waveform { period, rise, fall })
}

pub(super) fn in_file(mut e: Error, file: &str) -> Error {
    e.source = Some(file.to_owned());
    e
}

pub(super) struct Scope<'a> {
    pub design: &'a Design,
    pub module: &'a Module,
    pub constants: &'a BTreeMap<String, BigUint>,
}

impl Scope<'_> {
    fn bind(
        &self,
        ir: &mut TimingIr,
        entries: &[Timing],
        file: &str,
        external: bool,
    ) -> Result<()> {
        let d = self.design;
        let origin = |at, attribute| Origin {
            file: file.to_owned(),
            at,
            kind: if attribute {
                "attribute"
            } else if external {
                "file"
            } else {
                "module"
            },
        };
        for entry in entries {
            match entry {
                Timing::Io(_) => continue, // needs the complete clock table
                Timing::Clock {
                    at,
                    port,
                    spec,
                    attribute,
                } => {
                    let wave = waveform(spec, self.constants)?;
                    let target = PrimaryClock::bind(
                        d,
                        &port.text,
                        wave.period.clone(),
                        if *attribute { *at } else { port.at },
                    )?;
                    let default_waveform = !matches!(
                        spec,
                        ClockSpec::Period {
                            waveform: Some(_),
                            ..
                        }
                    );
                    let new = origin(*at, *attribute);
                    if let Some(old) = ir.clocks.get_mut(&port.text) {
                        if old.waveform != wave {
                            return Err(Error::new(
                                *at,
                                "E_TIMING_CONFLICT",
                                format!(
                                    "{}.{}: {} at {} conflicts with {} at {} (parameters {:?})",
                                    d.module,
                                    port.text,
                                    old.waveform,
                                    old.sources[0],
                                    wave,
                                    new,
                                    d.parameter_values()
                                ),
                            )
                            .related(&old.sources[0].file, old.sources[0].at));
                        }
                        old.default_waveform &= default_waveform;
                        old.sources.push(new);
                    } else {
                        ir.clocks.insert(
                            target.target.port.to_owned(),
                            ClockConstraint {
                                declared_at: target.declared_at,
                                waveform: wave,
                                default_waveform,
                                sources: vec![new],
                            },
                        );
                    }
                }
                Timing::Require { at, hz, port } => {
                    let expected = hertz(hz, self.constants)?;
                    PrimaryClock::bind(d, &port.text, expected.period(), port.at)?;
                    let defined_at = self
                        .module
                        .params
                        .iter()
                        .chain(&self.module.derived)
                        .chain(&self.module.constants)
                        .find(|(name, _)| name.text == hz.text)
                        .map(|(name, _)| name.at);
                    ir.requirements.push(Requirement {
                        origin: origin(*at, false),
                        port: port.text.clone(),
                        operand: hz.text.clone(),
                        expected,
                        defined_at,
                    });
                }
            }
        }
        Ok(())
    }
}

pub(super) struct File<'a> {
    pub file: &'a str,
    pub target: Name,
    pub entries: Vec<Timing>,
}

pub(super) fn parse_files<'a>(design: &Design, files: &[(&'a str, &str)]) -> Result<Vec<File<'a>>> {
    let mut parsed = vec![];
    let mut files = files.to_vec();
    files.sort_unstable();
    files.dedup();
    for pair in files.windows(2) {
        if pair[0].0 == pair[1].0 {
            return Err(Error::new(
                design.at,
                "E_TIMING_FILE",
                format!("different contents supplied for {}", pair[0].0),
            ));
        }
    }
    for (file, text) in files {
        let (target, entries) = parse_timing(text).map_err(|e| in_file(e, file))?;
        parsed.push(File {
            file,
            target,
            entries,
        });
    }
    Ok(parsed)
}

pub(crate) fn check(
    design: &Design,
    module: &Module,
    constants: &BTreeMap<String, BigUint>,
    files: &[(&str, &str)],
) -> Result<TimingIr> {
    let files = parse_files(design, files)?;
    for f in &files {
        if f.target.text != design.module {
            return Err(unknown_target(design, f));
        }
    }
    let mut ir = bind_root(
        Scope {
            design,
            module,
            constants,
        },
        &files,
    )?;
    super::reset::check_loads(&mut ir, design, None)?;
    Ok(ir)
}

pub(super) fn unknown_target(d: &Design, f: &File<'_>) -> Error {
    in_file(
        Error::new(
            f.target.at,
            "E_TIMING_TARGET",
            format!(
                "expected timing for {} or a reachable instance, got {}",
                d.module, f.target.text
            ),
        ),
        f.file,
    )
}

/// Normalize all clocks first, irrespective of file and declaration order.
pub(super) fn bind_root(scope: Scope<'_>, files: &[File<'_>]) -> Result<TimingIr> {
    let design = scope.design;
    let mut ir = TimingIr::default();
    let top_files = files.iter().filter(|f| f.target.text == design.module);
    let sets = std::iter::once((
        design.source.as_str(),
        scope.module.timing.as_slice(),
        false,
    ))
    .chain(top_files.map(|f| (f.file, f.entries.as_slice(), true)));
    for (file, entries, external) in sets.clone() {
        scope.bind(&mut ir, entries, file, external).map_err(|e| {
            if external {
                in_file(e, file)
            } else {
                e
            }
        })?;
    }
    for req in &ir.requirements {
        let fail =
            |code, message| in_file(Error::new(req.origin.at, code, message), &req.origin.file);
        let clock = ir.clocks.get(&req.port).ok_or_else(|| {
            fail(
                "E_TIMING_TARGET",
                format!(
                    "no primary clock declared for {}.{}",
                    design.module, req.port
                ),
            )
        })?;
        let actual = &clock.waveform.period;
        if req.expected != actual.frequency() {
            let defined = req
                .defined_at
                .map(|at| format!(" at {}:{}:{}", design.source, at.line, at.column))
                .unwrap_or_default();
            return Err(fail(
                "E_TIMING_CONFLICT",
                format!(
                    "{}.{}: hz({}) = {}Hz ({}ns){} conflicts with {} at {} (clock/required = {}, parameters {:?})",
                    design.module,
                    req.port,
                    req.operand,
                    req.expected.hertz(),
                    ns(req.expected.period().seconds()),
                    defined,
                    clock.waveform,
                    clock.sources[0],
                    actual.frequency().hertz() / req.expected.hertz(),
                    design.parameter_values()
                ),
            ).related(&clock.sources[0].file, clock.sources[0].at));
        }
    }
    for (file, entries, external) in sets {
        for entry in entries {
            if let Timing::Io(spec) = entry {
                let origin = Origin {
                    file: file.to_owned(),
                    at: spec.at,
                    kind: if external { "file" } else { "module" },
                };
                super::io::bind(&mut ir, design, spec, origin)?;
            }
        }
    }
    Ok(ir)
}

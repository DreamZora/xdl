//! Resolve constraints on a concrete instance tree, without flattening the
//! hardware. Only the top-level input creates a primary clock.
use super::bind::{self, hertz, in_file, ns, waveform, File, Scope};
use super::report::source;
use super::{Origin, Period, TimingIr, Waveform};
use crate::ir::{Design, Instance};
use crate::project::Build;
use crate::syntax::{ClockSpec, Timing};
use crate::{Error, Result, Span};
use serde_json::{json, Value};
use std::collections::BTreeSet;

#[derive(Debug)]
pub struct ClockCheck {
    pub origin: Origin,
    pub period: Period,
    /// Only an explicit waveform constrains duty cycle and phase at a sink.
    pub waveform: Option<Waveform>,
    pub operand: Option<String>,
    pub defined_at: Option<Span>,
}

#[derive(Debug)]
pub struct ClockBinding {
    pub instance: String,
    pub definition: String,
    pub port: String,
    pub root_port: String,
    pub call: Origin,
    pub declared_at: Span,
    pub file: String,
    pub checks: Vec<ClockCheck>,
}

impl ClockBinding {
    pub(super) fn json(&self) -> Value {
        let sources: Vec<_> = self
            .checks
            .iter()
            .map(|check| {
                let mut entry = source(&check.origin);
                entry["period_ns"] = json!(ns(check.period.seconds()).to_string());
                entry["explicit_waveform"] = json!(check.waveform.is_some());
                if let Some(w) = &check.waveform {
                    entry["rise_ns"] = json!(ns(&w.rise).to_string());
                    entry["fall_ns"] = json!(ns(&w.fall).to_string());
                }
                if let Some(arg) = &check.operand {
                    entry["operand"] = json!(arg);
                    entry["expected_hz"] = json!(check.period.frequency().hertz().to_string());
                    entry["defined_at"] = json!(check.defined_at.map(crate::dump::location));
                }
                entry
            })
            .collect();
        json!({"instance": self.instance,"definition":self.definition, "port":self.port,
            "root_port":self.root_port,"call":source(&self.call),"file":self.file,
            "declared_at":crate::dump::location(self.declared_at),"sources":sources})
    }
}

struct Site<'a> {
    path: String,
    call: &'a Instance,
    parent: &'a Design,
    /// Propagated via the actual clock pin connection, never its spelling.
    root: Option<&'a str>,
}

impl<'a> Site<'a> {
    fn check(
        &self,
        build: &Build,
        entries: &[Timing],
        file: &str,
        external: bool,
        binding: &mut Option<ClockBinding>,
        ir: &TimingIr,
    ) -> Result<()> {
        let unit = &build.definitions[&self.call.definition];
        let d = &unit.design;
        let module = build.module(&self.call.definition);
        let target = |at, message: String| Error::new(at, "E_TIMING_TARGET", message);
        for entry in entries {
            let (at, port, attribute) = match entry {
                Timing::Io(spec) => {
                    return Err(Error::new(
                        spec.at,
                        "E_TIMING_UNSUPPORTED",
                        "I/O budgets apply to top-level ports only",
                    ))
                }
                Timing::Require { at, port, .. } => (*at, port, false),
                Timing::Clock {
                    at,
                    port,
                    attribute,
                    ..
                } => (*at, port, *attribute),
            };
            let root = self
                .root
                .filter(|_| d.domains.values().any(|domain| domain.clock == port.text))
                .ok_or_else(|| {
                    target(
                        port.at,
                        format!("expected a connected clock input, got {}", port.text),
                    )
                })?;
            let master = ir.clocks.get(root).ok_or_else(|| {
                target(
                    at,
                    format!(
                        "no primary clock declared for {}.{root} supplying {}.{}",
                        build.top, self.path, port.text
                    ),
                )
            })?;
            let origin = Origin {
                file: file.into(),
                at,
                kind: if attribute {
                    "attribute"
                } else if external {
                    "file"
                } else {
                    "module"
                },
            };
            let check = match entry {
                Timing::Require { hz, .. }
                | Timing::Clock {
                    spec: ClockSpec::Hertz(hz),
                    ..
                } => {
                    let freq = hertz(hz, &unit.constants)?;
                    let defined_at = module
                        .params
                        .iter()
                        .chain(&module.constants)
                        .find(|(n, _)| n.text == hz.text)
                        .map(|(n, _)| n.at);
                    ClockCheck {
                        origin,
                        period: freq.period(),
                        waveform: None,
                        operand: Some(hz.text.clone()),
                        defined_at,
                    }
                }
                Timing::Clock { spec, .. } => {
                    let wave = waveform(spec, &unit.constants)?;
                    let explicit = matches!(
                        spec,
                        ClockSpec::Period {
                            waveform: Some(_),
                            ..
                        }
                    );
                    ClockCheck {
                        origin,
                        period: wave.period.clone(),
                        waveform: explicit.then_some(wave),
                        operand: None,
                        defined_at: None,
                    }
                }
                Timing::Io(_) => unreachable!(),
            };
            let actual = &master.waveform;
            if check.period != actual.period || check.waveform.as_ref().is_some_and(|w| w != actual)
            {
                let expected = if let Some(w) = &check.waveform {
                    w.to_string()
                } else {
                    format!(
                        "{}ns ({}Hz)",
                        ns(check.period.seconds()),
                        check.period.frequency().hertz()
                    )
                };
                let operand = check
                    .operand
                    .as_ref()
                    .map(|v| format!("hz({v}) = "))
                    .unwrap_or_default();
                let defined = check
                    .defined_at
                    .map(|a| format!(" defined at {}:{}:{}", d.source, a.line, a.column))
                    .unwrap_or_default();
                let primary = &master.sources[0];
                return Err(Error::new(
                    at,
                    "E_TIMING_CONFLICT",
                    format!(
                        "{}.{} requires {operand}{expected}{defined} at {}, but {}.{root} is {actual} at {primary}",
                        self.path, port.text, check.origin, build.top
                    ),
                ).related(&primary.file, primary.at));
            }
            binding
                .as_mut()
                .expect("master has a sink")
                .checks
                .push(check);
        }
        Ok(())
    }

    fn resolve(
        &self,
        build: &Build,
        ir: &mut TimingIr,
        files: &[File<'_>],
        matched: &mut BTreeSet<usize>,
        remaining_checks: &mut usize,
    ) -> Result<()> {
        let symbol = &self.call.definition;
        let d = &build.definitions[symbol].design;
        let module = build.module(symbol);
        let mut binding = self
            .root
            .filter(|name| ir.clocks.contains_key(*name))
            .map(|root| {
                let clock = &d.domains.values().next().expect("clock connection").clock;
                let port = d
                    .signals
                    .iter()
                    .find(|s| s.name == *clock)
                    .expect("checked input");
                ClockBinding {
                    instance: self.path.clone(),
                    definition: symbol.clone(),
                    port: clock.clone(),
                    root_port: root.to_owned(),
                    call: Origin {
                        file: self.parent.source.clone(),
                        at: self.call.at,
                        kind: "instance",
                    },
                    declared_at: port.at,
                    file: d.source.clone(),
                    checks: Vec::new(),
                }
            });
        let mut local = |entries: &[Timing], file: &str, external: bool| {
            // Module-scoped constraints are replicated at every matching instance.
            if let Some(entry) = entries.get(*remaining_checks) {
                let at = match entry {
                    Timing::Clock { at, .. } | Timing::Require { at, .. } => *at,
                    Timing::Io(spec) => spec.at,
                };
                return Err(in_file(
                    Error::new(
                        at,
                        "E_LIMIT",
                        format!(
                            "timing expansion exceeds 65536 child constraints at {}",
                            self.path
                        ),
                    ),
                    file,
                ));
            }
            *remaining_checks -= entries.len();
            self.check(build, entries, file, external, &mut binding, ir)
                .map_err(|mut e| {
                    e.message.push_str(&format!(
                        " in {} ({symbol} {:?}) called at {}:{}:{}",
                        self.path,
                        d.parameters,
                        self.parent.source,
                        self.call.at.line,
                        self.call.at.column
                    ));
                    in_file(e, file)
                })
        };
        local(&module.timing, &d.source, false)?;
        for (index, f) in files.iter().enumerate() {
            if f.target.text == self.path || f.target.text == d.module {
                matched.insert(index);
                local(&f.entries, f.file, true)?;
            }
        }
        if let Some(b) = binding {
            ir.bindings.push(b);
        }
        Ok(())
    }
}

pub(crate) fn check_project(build: &Build, files: &[(&str, &str)]) -> Result<TimingIr> {
    let top = build.root();
    let d = &top.design;
    let files = bind::parse_files(d, files)?;
    let scope = Scope {
        design: d,
        module: build.module(&build.top),
        constants: &top.constants,
    };
    let mut ir = bind::bind_root(scope, &files)?;
    let mut matched: BTreeSet<_> = files
        .iter()
        .enumerate()
        .filter_map(|(i, f)| (f.target.text == build.top).then_some(i))
        .collect();
    // A DAG can describe exponentially many instances. Do not expand it
    // for ordinary unconstrained designs or use the simulator to bind timing.
    if ir.clocks.is_empty()
        && matched.len() == files.len()
        && build
            .order
            .iter()
            .all(|symbol| symbol == &build.top || build.module(symbol).timing.is_empty())
    {
        return Ok(ir);
    }
    // Traverse in declaration order so the first failing path is stable
    // even when the same definition is used by several siblings.
    let mut pending = vec![(d, build.top.clone(), None, d.instances.iter())];
    let mut sites = 0usize;
    let mut name_bytes = 0usize;
    let mut remaining_checks = 65536;
    while let Some((parent, path, upstream, mut children)) = pending.pop() {
        if let Some(call) = children.next() {
            sites += 1;
            name_bytes = name_bytes.saturating_add(path.len() + 1 + call.name.len());
            if sites > 65536 || name_bytes > 16 << 20 {
                return Err(in_file(
                    Error::new(
                        call.at,
                        "E_LIMIT",
                        "timing expansion exceeds 65536 instance paths or 16 MiB of path names",
                    ),
                    &parent.source,
                ));
            }
            let child = &build.definitions[&call.definition].design;
            let root = child.domains.values().next().map(|domain| {
                let pin = call.controls[&domain.clock].as_str();
                upstream.unwrap_or(pin)
            });
            let site = Site {
                path: format!("{path}.{}", call.name),
                call,
                parent,
                root,
            };
            site.resolve(build, &mut ir, &files, &mut matched, &mut remaining_checks)
                .map_err(|e| {
                    e.in_instance(&site.path, &child.parameters)
                        .related(&parent.source, call.at)
                })?;
            pending.push((parent, path, upstream, children));
            if !child.instances.is_empty() {
                pending.push((child, site.path, root, child.instances.iter()));
            }
        }
    }
    for (i, f) in files.iter().enumerate() {
        if !matched.contains(&i) {
            return Err(bind::unknown_target(d, f));
        }
    }
    Ok(ir)
}

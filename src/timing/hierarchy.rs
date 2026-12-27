//! Resolve constraints on a concrete instance tree, without flattening the
//! hardware. Only the top-level input creates a primary clock.
use super::bind::{self, hertz, in_file, ns, waveform, File, Scope};
use super::report::source;
use super::{Origin, Period, TimingIr, Waveform};
use crate::ir::{Design, Instance};
use crate::project::{Build, Definition};
use crate::syntax::{ClockSpec, Module, Timing};
use crate::{Error, Result, Span};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug)]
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
        let mut binding = json!({"instance": self.instance,"definition":self.definition, "port":self.port,
            "root_port":self.root_port,"call":source(&self.call),"file":self.file,
            "declared_at":crate::dump::location(self.declared_at)});
        binding["sources"] = Value::Array(sources);
        binding
    }
}

const LIMIT: usize = 65536;
const NAME_BYTES: usize = 16 << 20;

/// Per-specialization data lives only for this invocation. The actual roots
/// and the order of errors are properties of a site, never of a definition.
struct Layout<'a> {
    unit: &'a Definition,
    module: &'a Module,
    pins: BTreeMap<&'a str, Span>,
    // (optional file index, clause) -> first successful (binding, check).
    // Indices remain valid as the IR grows, without duplicating its values.
    normalized: BTreeMap<(Option<usize>, usize), (usize, usize)>,
}

impl<'a> Layout<'a> {
    fn new(build: &'a Build, symbol: &str) -> Self {
        let unit = &build.definitions[symbol];
        let d = &unit.design;
        let clocks: BTreeSet<_> = d
            .domains
            .values()
            .map(|domain| domain.clock.as_str())
            .collect();
        let pins = d
            .signals
            .iter()
            .filter(|port| clocks.contains(port.name.as_str()))
            .map(|port| (port.name.as_str(), port.at))
            .collect();
        Self {
            unit,
            module: build.module(symbol),
            pins,
            normalized: BTreeMap::new(),
        }
    }

    fn normalize(&self, entry: &Timing, origin: Origin) -> Result<ClockCheck> {
        Ok(match entry {
            Timing::Require { hz, .. }
            | Timing::Clock {
                spec: ClockSpec::Hertz(hz),
                ..
            } => {
                let freq = hertz(hz, &self.unit.constants)?;
                let defined_at = self
                    .module
                    .params
                    .iter()
                    .chain(&self.module.constants)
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
                let wave = waveform(spec, &self.unit.constants)?;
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
        })
    }
}

struct Site<'a> {
    path: String,
    call: &'a Instance,
    parent: &'a Design,
    /// Propagated via the actual clock pin connection, never its spelling.
    roots: BTreeMap<&'a str, &'a str>,
}

struct Group<'a> {
    entries: &'a [Timing],
    file: &'a str,
    index: Option<usize>,
    shared: bool,
}

impl Site<'_> {
    fn check(
        &self,
        top: &str,
        layout: &mut Layout<'_>,
        group: Group<'_>,
        start: usize,
        ir: &mut TimingIr,
    ) -> Result<()> {
        let d = &layout.unit.design;
        let Group {
            entries,
            file,
            index,
            shared,
        } = group;
        let target = |at, message: String| Error::new(at, "E_TIMING_TARGET", message);
        for (position, entry) in entries.iter().enumerate() {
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
            let root = self.roots.get(port.text.as_str()).copied().ok_or_else(|| {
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
                        top, self.path, port.text
                    ),
                )
            })?;
            let key = (index, position);
            let check = if let Some(&(pin, check)) = layout.normalized.get(&key) {
                ir.bindings[pin].checks[check].clone()
            } else {
                let origin = Origin {
                    file: file.into(),
                    at,
                    kind: if attribute {
                        "attribute"
                    } else if index.is_some() {
                        "file"
                    } else {
                        "module"
                    },
                };
                layout.normalize(entry, origin)?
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
                        self.path, port.text, check.origin, top
                    ),
                ).related(&primary.file, primary.at));
            }
            let pin = start
                + ir.bindings[start..]
                    .binary_search_by(|pin| pin.port.cmp(&port.text))
                    .expect("master has a sink");
            let checks = &mut ir.bindings[pin].checks;
            if shared {
                layout.normalized.entry(key).or_insert((pin, checks.len()));
            }
            checks.push(check);
        }
        Ok(())
    }

    fn resolve(
        &self,
        top: &str,
        layout: &mut Layout<'_>,
        ir: &mut TimingIr,
        files: &mut Targets<'_>,
        remaining_checks: &mut usize,
    ) -> Result<()> {
        let symbol = &self.call.definition;
        let d = &layout.unit.design;
        let module = layout.module;
        // Multiple domains (e.g. opposite phases) may share one physical
        // pin. Emit exactly one constraint binding per connected pin.
        let start = ir.bindings.len();
        for (&name, &at) in &layout.pins {
            let root = self.roots[name];
            if !ir.clocks.contains_key(root) {
                continue;
            }
            if ir.bindings.len() >= LIMIT {
                return Err(in_file(
                    Error::new(
                        self.call.at,
                        "E_LIMIT",
                        format!(
                            "timing expansion exceeds {LIMIT} connected clock pins at {}.{name} (pin {})",
                            self.path, ir.bindings.len() + 1
                        ),
                    ),
                    &self.parent.source,
                ));
            }
            ir.bindings.push(ClockBinding {
                instance: self.path.clone(),
                definition: symbol.clone(),
                port: name.to_owned(),
                root_port: root.to_owned(),
                call: Origin {
                    file: self.parent.source.clone(),
                    at: self.call.at,
                    kind: "instance",
                },
                declared_at: at,
                file: d.source.clone(),
                checks: Vec::new(),
            });
        }
        if module.timing.is_empty() && files.index.is_empty() {
            return Ok(());
        }
        let mut local = |group: Group<'_>| {
            let file = group.file;
            let entries = group.entries;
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
                            "timing expansion exceeds {LIMIT} child constraints at {} ({} already checked, {} requested)",
                            self.path, LIMIT - *remaining_checks, entries.len()
                        ),
                    ),
                    file,
                ));
            }
            *remaining_checks -= entries.len();
            self.check(top, layout, group, start, ir).map_err(|mut e| {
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
        if !module.timing.is_empty() {
            local(Group {
                entries: &module.timing,
                file: &d.source,
                index: None,
                shared: true,
            })?;
        }
        // The union retains the parse order even when path and module
        // files alternate. One lookup per target avoids scanning all files.
        let empty = BTreeSet::new();
        let module = files.index.get(d.module.as_str()).unwrap_or(&empty);
        let path = files.index.get(self.path.as_str()).unwrap_or(&empty);
        for &index in module.union(path) {
            let f = &files.parsed[index];
            files.matched[index] = true;
            local(Group {
                entries: &f.entries,
                file: f.file,
                index: Some(index),
                shared: f.target.text == d.module,
            })?;
        }
        Ok(())
    }
}

struct Targets<'a> {
    parsed: &'a [File<'a>],
    index: BTreeMap<&'a str, BTreeSet<usize>>,
    matched: Vec<bool>,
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
    let mut targets = Targets {
        parsed: &files,
        index: BTreeMap::new(),
        matched: vec![false; files.len()],
    };
    for (i, f) in files.iter().enumerate() {
        if f.target.text == build.top {
            targets.matched[i] = true;
        } else {
            targets.index.entry(&f.target.text).or_default().insert(i);
        }
    }
    // A DAG can describe exponentially many instances. Do not expand it
    // for ordinary unconstrained designs or use the simulator to bind timing.
    if ir.clocks.is_empty()
        && targets.index.is_empty()
        && build
            .order
            .iter()
            .all(|symbol| symbol == &build.top || build.module(symbol).timing.is_empty())
    {
        return Ok(ir);
    }
    // Traverse in declaration order so the first failing path is stable
    // even when the same definition is used by several siblings.
    let roots: BTreeMap<_, _> = d
        .domains
        .values()
        .map(|domain| (domain.clock.as_str(), domain.clock.as_str()))
        .collect();
    let mut pending = vec![(d, build.top.clone(), roots, d.instances.iter())];
    let mut sites = 0usize;
    let mut name_bytes = 0usize;
    let mut remaining_checks = LIMIT;
    let mut layouts = BTreeMap::new();
    while let Some((parent, path, upstream, mut children)) = pending.pop() {
        if let Some(call) = children.next() {
            sites += 1;
            name_bytes = name_bytes.saturating_add(path.len() + 1 + call.name.len());
            if sites > LIMIT || name_bytes > NAME_BYTES {
                let child = &build.definitions[&call.definition].design;
                let child_path = format!("{path}.{}", call.name);
                return Err(in_file(
                    Error::new(
                        call.at,
                        "E_LIMIT",
                        format!("timing expansion exceeds {LIMIT} instance paths or 16 MiB of path names at {child_path} ({sites} paths, {name_bytes} bytes)"),
                    ).in_instance(&child_path, &child.parameters),
                    &parent.source,
                ));
            }
            let layout = layouts
                .entry(call.definition.as_str())
                .or_insert_with(|| Layout::new(build, &call.definition));
            let child = &layout.unit.design;
            let roots = child
                .domains
                .values()
                .map(|domain| {
                    let pin = call.controls[&domain.clock].as_str();
                    (domain.clock.as_str(), upstream[pin])
                })
                .collect();
            let site = Site {
                path: format!("{path}.{}", call.name),
                call,
                parent,
                roots,
            };
            site.resolve(
                &build.top,
                layout,
                &mut ir,
                &mut targets,
                &mut remaining_checks,
            )
            .map_err(|e| {
                e.in_instance(&site.path, &child.parameters)
                    .related(&parent.source, call.at)
            })?;
            pending.push((parent, path, upstream, children));
            if !child.instances.is_empty() {
                pending.push((child, site.path, site.roots, child.instances.iter()));
            }
        }
    }
    for (i, f) in files.iter().enumerate() {
        if !targets.matched[i] {
            return Err(bind::unknown_target(d, f));
        }
    }
    Ok(ir)
}
